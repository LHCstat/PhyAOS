"""Loopback research console backed by the same workflow records as the CLI."""

from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from importlib.resources import files
import json
from math import isfinite
from pathlib import Path
import re
from secrets import compare_digest, token_urlsafe
import sqlite3
from subprocess import TimeoutExpired
from threading import Event, RLock
from time import monotonic, time
from urllib.parse import parse_qs, urlsplit

from . import __version__
from .experiment_runner import load_json
from .research_plan import parse_task, validate_execution_plan
from .research_workflow import (
    ResearchWorkflow, agent_request_file, digest, memory_request_file,
    normalize_agent_permit, path_digest, resolve_inputs, validate_workflow_actions,
)
from .runtime import git
from .science_reproduction import verify_archive
from .skill_evolution import file_lock


_ID = re.compile(r"[a-f0-9]{20}")
_TEXT_LIMIT = 512 * 1024
_STATE_LIMIT = 32 * 1024 * 1024
_BODY_LIMIT = 4 * 1024 * 1024
_STATIC = {
    "/": ("index.html", "text/html"),
    "/app.css": ("app.css", "text/css"),
    "/app.js": ("app.js", "text/javascript"),
}
_ARTIFACTS = {
    "stdout.log": "标准输出", "stderr.log": "标准错误",
    "tool/stdout.log": "工具标准输出", "tool/stderr.log": "工具标准错误",
    "tool/docker-cleanup.log": "容器清理日志", "trial/experiment/stdout.log": "实验输出",
    "trial/experiment/stderr.log": "实验错误", "trial/evaluator/stdout.log": "评价输出",
    "trial/evaluator/stderr.log": "评价错误", "agent-result.json": "Agent 结果",
}


def _file(base, relative):
    candidate = base.joinpath(relative)
    if candidate.resolve() != candidate or not candidate.is_relative_to(base) or not candidate.is_file():
        raise FileNotFoundError("归档文件不可用")
    return candidate


def _object(path, limit=_STATE_LIMIT):
    with path.open("rb") as stream:
        raw = stream.read(limit + 1)
    if len(raw) > limit:
        raise ValueError("归档超过控制台读取上限")
    value = load_json(raw.decode("utf-8"), unique_keys=True)
    if not isinstance(value, dict):
        raise ValueError("归档必须是 JSON 对象")
    return value


def _text(path):
    with path.open("rb") as stream:
        truncated = stream.seek(0, 2) > _TEXT_LIMIT
        stream.seek(-_TEXT_LIMIT, 2) if truncated else stream.seek(0)
        value = stream.read(_TEXT_LIMIT).decode("utf-8", errors="replace")
    return ("[仅显示文件尾部]\n" if truncated else "") + value


@dataclass
class _Job:
    plan: dict
    agent_permit: dict | None
    pause: Event = field(default_factory=Event)
    cancel: Event = field(default_factory=Event)


class Console:
    """Track server-owned execution while leaving run evidence in the workflow directory."""

    def __init__(self, state_dir):
        self.state_dir = state_dir.resolve()
        self.engine = ResearchWorkflow(self.state_dir)
        self.root = self.engine.root
        self._lock = RLock()
        self._jobs = {}
        self._errors = {}
        self._pool = ThreadPoolExecutor(max_workers=4, thread_name_prefix="phyaos-console")

    def close(self):
        with self._lock:
            for job in self._jobs.values():
                job.cancel.set()
        self._pool.shutdown(wait=True)

    def _directory(self, identifier):
        if not _ID.fullmatch(identifier):
            raise FileNotFoundError("任务不存在")
        directory = self.root / identifier
        if directory.resolve() != directory:
            raise FileNotFoundError("任务目录不可用")
        return directory

    def _saved(self, identifier):
        directory = self._directory(identifier)
        plan = _object(_file(directory, "plan.json"))
        state = _object(_file(directory, "state.json"))
        plan_digest = digest(plan)
        if (plan_digest[:20] != identifier or state.get("plan_sha256") != plan_digest
                or state.get("run_id") != identifier or state.get("project") != plan.get("project")
                or not isinstance(state.get("steps"), dict)):
            raise ValueError("归档状态与冻结计划不匹配")
        return directory, plan, state

    @staticmethod
    def _abandoned(directory, state):
        if not any(row["status"] == "running" for row in state["steps"].values()):
            return False
        try:
            with file_lock(_file(directory, "state.lock"), record="Research workflow"):
                return True
        except OSError:
            return False

    def launch(self, body):
        plan = parse_task(body.get("task"))
        if body.get("project"):
            plan = validate_execution_plan({**plan, "project": body["project"]})
        permit = body.get("agent_permit")
        if validate_workflow_actions(plan["steps"]):
            permit = normalize_agent_permit(permit)
        elif permit is not None:
            raise ValueError("只有包含 Agent 步骤的任务才能指定执行许可")
        identifier = digest(plan)[:20]
        with self._lock:
            job = self._jobs.get(identifier)
            if job is not None:
                previous_permit = job.agent_permit
            elif (self._directory(identifier) / "state.json").exists():
                _, _, state = self._saved(identifier)
                previous_permit = state.get("agent_permit")
            else:
                self._schedule(identifier, plan, agent_permit=permit)
                return {"id": identifier}
            if previous_permit != permit:
                raise ValueError("相同计划已冻结另一份 Agent 许可。请修改项目标识或任务内容后创建新运行。")
        return {"id": identifier}

    @staticmethod
    def read_checkout(body):
        source = body.get("repo", "")
        if not isinstance(source, str) or "\0" in source:
            raise ValueError("请输入 Git 仓库的本机绝对路径")
        source = source.strip()
        directory = Path(source) if source else Path.cwd()
        if not directory.is_absolute() or directory.as_posix().startswith("//"):
            raise ValueError("请输入 Git 仓库的本机绝对路径")
        if not directory.is_dir():
            raise ValueError("找不到这个目录，请检查 Git 仓库路径")
        deadline = monotonic() + 25
        try:
            try:
                root = Path(git(directory, "rev-parse", "--show-toplevel", deadline=deadline)).resolve()
            except ValueError as error:
                raise ValueError("无法读取 Git 工作树，请检查 Git 是否已安装、目录是否属于仓库") from error
            try:
                commit = git(root, "rev-parse", "--verify", "HEAD^{commit}", deadline=deadline)
            except ValueError as error:
                raise ValueError("仓库没有可读取的当前提交，请先完成一次 Git 提交") from error
        except (TimeoutError, TimeoutExpired) as error:
            raise ValueError("读取 Git 提交超时，请检查仓库路径后重试") from error
        if not re.fullmatch(r"(?:[0-9a-f]{40}|[0-9a-f]{64})", commit):
            raise ValueError("Git 返回的提交哈希不完整")
        return {"repo": str(root), "base_commit": commit}

    def _schedule(self, identifier, plan, **options):
        if len(self._jobs) >= 4:
            raise ValueError("控制台当前已有四个活动工作流")
        job = _Job(plan, options.get("agent_permit"))
        self._jobs[identifier] = job
        self._errors.pop(identifier, None)
        self._pool.submit(self._run, identifier, job, options)

    def _run(self, identifier, job, options):
        try:
            self.engine.run(job.plan, pause=job.pause, cancel=job.cancel, **options)
        except (Exception, KeyboardInterrupt) as error:
            with self._lock:
                if len(self._errors) >= 128:
                    self._errors.pop(next(iter(self._errors)))
                self._errors[identifier] = (job.plan, str(error) or type(error).__name__)
        finally:
            with self._lock:
                self._jobs.pop(identifier)

    def control(self, identifier, body):
        action = body.get("action")
        with self._lock:
            job = self._jobs.get(identifier)
            if action in ("pause", "cancel"):
                if job is None:
                    raise ValueError("当前控制台没有可暂停或取消的活动任务")
                (job.pause if action == "pause" else job.cancel).set()
            elif action in ("resume", "approve", "retry"):
                if job is not None:
                    raise ValueError("请等待当前操作完成")
                directory, plan, state = self._saved(identifier)
                options = {"agent_permit": state.get("agent_permit")}
                steps = state["steps"]
                step = body.get("step")
                record = steps.get(step, {}) if isinstance(step, str) else {}
                if action == "approve":
                    reviewer = body.get("reviewer")
                    if record.get("status") != "waiting_approval" or not isinstance(reviewer, str) or not reviewer.strip():
                        raise ValueError("请选择待审批步骤并填写审核人")
                    options["approve"] = (step, reviewer)
                elif action == "retry":
                    spec = next((item for item in plan["steps"] if item["id"] == step), None)
                    if (record.get("status") != "interrupted" or spec is None
                            or len(record["attempts"]) >= spec["attempts"]):
                        raise ValueError("请选择仍有剩余尝试次数的中断步骤")
                    options["retry_interrupted"] = step
                elif state.get("status") not in ("paused", "interrupted") and not self._abandoned(directory, state):
                    raise ValueError("请选择已暂停或中断的工作流")
                self._schedule(identifier, plan, **options)
            else:
                raise ValueError("无法识别的任务操作")
        return {"id": identifier}

    def list_runs(self):
        with self._lock:
            identifiers = set(self._jobs) | self._errors.keys()
        if self.root.is_dir():
            identifiers.update(entry.name for entry in self.root.iterdir() if _ID.fullmatch(entry.name))
        rows = []
        for identifier in identifiers:
            try:
                run = self.read_run(identifier, details=False)
            except (KeyError, OSError, RecursionError, TypeError, ValueError):
                continue
            rows.append(run)
        return {"runs": sorted(rows, key=lambda row: (row["active"], row["updated"], row["id"]), reverse=True)}

    def read_run(self, identifier, *, details=True):
        directory = self._directory(identifier)
        with self._lock:
            job, failure = self._jobs.get(identifier), self._errors.get(identifier)
        try:
            _, plan, state = self._saved(identifier)
        except FileNotFoundError:
            if job is None and failure is None:
                raise
            plan = job.plan if job is not None else failure[0]
            state = {"status": "queued" if job is not None else "failed", "steps": {}}
        records = state["steps"]
        recoverable = job is None and self._abandoned(directory, state)
        outcome = {
            "id": identifier, "project": plan["project"], "description": plan["description"],
            "status": "interrupted" if recoverable else state["status"], "steps": len(plan["steps"]),
            "completed": sum(row["status"] == "succeeded" for row in records.values()),
            "active": job is not None or (not recoverable and any(row["status"] == "running" for row in records.values())),
            "managed": job is not None,
            "recoverable": recoverable,
            "updated": max((attempt.get("ended_at") or attempt.get("started_at", "")
                            for row in records.values() for attempt in row.get("attempts", [])), default=""),
        }
        if not details:
            return outcome
        current = state.get("deadline_unix")
        measured_at = time()
        if outcome["status"] in ("succeeded", "failed") and outcome["updated"]:
            measured_at = datetime.fromisoformat(outcome["updated"]).timestamp()
        metrics = self._verified_metrics(directory, plan, records)
        outcome.update(
            max_seconds=plan["max_seconds"],
            remaining_seconds=max(0, current - measured_at) if current is not None else plan["max_seconds"],
            agent_limit=(state.get("agent_permit") or {}).get("max_invocations"),
            agent_reservations=state.get("agent_reservations"),
            report=(directory / "report.md").is_file(), metrics=metrics,
            steps=[self._step(directory, spec, records.get(spec["id"], {})) for spec in plan["steps"]],
        )
        if failure:
            outcome["error"] = failure[1]
        if job is not None:
            outcome["operation"] = "cancel" if job.cancel.is_set() else "pause" if job.pause.is_set() else None
        return outcome

    def _verified_metrics(self, directory, plan, records):
        metrics = []
        observations = {
            "paper_coarse": "粗网格", "paper_fine": "细网格", "pointwise_gauge": "规范变换",
            "reversed_boundary": "边界反转", "atomic_control": "原子对照",
        }
        elapsed = 0
        measured = False
        for spec in plan["steps"]:
            record = records.get(spec["id"], {})
            for attempt in record.get("attempts", []):
                if attempt.get("started_at") and attempt.get("ended_at"):
                    elapsed += max(0, (datetime.fromisoformat(attempt["ended_at"])
                                       - datetime.fromisoformat(attempt["started_at"])).total_seconds())
                    measured = True
            output = record.get("output", {})
            if spec["action"] != "verify-reproduction" or output.get("status") != "verified":
                continue
            archive = Path(output["directory"])
            if not archive.is_relative_to(directory / "steps") or archive.resolve() != archive:
                continue
            try:
                manifest = verify_archive(archive)
                if manifest["evidence_sha256"] != output["evidence_sha256"]:
                    continue
                evaluation = _object(_file(archive, "evaluation.json"))
                cases = evaluation["metrics"]["cases"]
                metrics.append({"label": "复验文件", "value": output["file_count"], "unit": "个"})
                for key, label in observations.items():
                    if key not in cases:
                        continue
                    row = cases[key]
                    for field, unit in (("reference_chern", "陈数"), ("reference_max_abs_phase_rad", "rad")):
                        value = row[field][1]
                        if type(value) in (int, float) and isfinite(value):
                            metrics.append({"label": label, "value": value, "unit": unit})
            except (IndexError, KeyError, OSError, TypeError, ValueError):
                continue
        if measured:
            metrics.append({"label": "步骤累计用时", "value": round(elapsed, 2), "unit": "秒"})
        return metrics

    def _step(self, directory, spec, record):
        attempts = record.get("attempts", [])
        return {
            "id": spec["id"], "action": spec["action"], "after": spec["after"],
            "approval": spec["approval"], "approved_by": record.get("approved_by"),
            "status": record.get("status", "pending"),
            "retry_eligible": record.get("status") == "interrupted" and len(attempts) < spec["attempts"],
            "error": record.get("error") or (attempts[-1].get("error") if attempts else None),
            "attempts": [{key: attempt.get(key) for key in ("status", "started_at", "ended_at", "backend")}
                         for attempt in attempts],
            "artifacts": [{"name": name, "label": label}
                          for name, (label, _) in self._artifacts(directory, record).items()],
        }

    def _artifacts(self, directory, record):
        result = {}
        for index, attempt in enumerate(record.get("attempts", []), 1):
            relative = attempt["directory"]
            if not re.fullmatch(r"steps/[1-9][0-9]*/[1-9][0-9]*", relative):
                continue
            for filename, label in _ARTIFACTS.items():
                try:
                    path = _file(directory, f"{relative}/{filename}")
                except FileNotFoundError:
                    continue
                result[f"{index}/{filename}"] = (f"第 {index} 次 · {label}", path)
            agent_directory = directory / relative / "agent"
            if not attempt.get("backend") or agent_directory.resolve() != agent_directory or not agent_directory.is_dir():
                continue
            for entry in agent_directory.iterdir():
                if not re.fullmatch(r"[a-f0-9]{32}", entry.name):
                    continue
                for filename in ("stdout.log", "stderr.log"):
                    try:
                        path = _file(directory, entry / filename)
                    except FileNotFoundError:
                        continue
                    result[f"{index}/agent/{filename}"] = (f"第 {index} 次 · Agent {_ARTIFACTS[filename]}", path)
        output = record.get("output")
        if isinstance(output, dict) and (output.get("study") == "fhs-2005" or output.get("status") == "verified"):
            archive = Path(str(output.get("directory", "")))
            if archive.is_relative_to(directory / "steps"):
                try:
                    result["science-report"] = ("科研复现报告", _file(directory, archive / "report.md"))
                except FileNotFoundError:
                    pass
        return result

    def read_report(self, identifier):
        return _text(_file(self._directory(identifier), "report.md"))

    def read_artifact(self, identifier, step, name):
        directory, _, state = self._saved(identifier)
        entry = self._artifacts(directory, state["steps"].get(step, {})).get(name)
        if entry is None:
            raise FileNotFoundError("找不到该步骤的产物")
        return _text(entry[1])

    def read_approval(self, identifier, step):
        directory, plan, state = self._saved(identifier)
        record = state["steps"].get(step)
        if record is None or record["status"] != "waiting_approval":
            raise FileNotFoundError("未找到待审批步骤")
        spec = next(spec for spec in plan["steps"] if spec["id"] == step)
        if spec["action"] == "agent-run":
            preview = _object(_file(directory, agent_request_file(step)), _BODY_LIMIT)
            if preview.get("memory_context_sha256"):
                context = _file(directory, "memory-context.json")
                if path_digest(context) != preview["memory_context_sha256"]:
                    raise ValueError("冻结记忆与已存审批不匹配")
                preview["shared_memory"] = _object(context, _BODY_LIMIT)["markdown"]
        elif spec["action"] == "memory-capture":
            preview = _object(_file(directory, memory_request_file(step)), _BODY_LIMIT)
        else:
            preview = {"step": step, "action": spec["action"], "inputs": resolve_inputs(spec["inputs"], state["steps"])}
        return json.dumps(preview, ensure_ascii=False, indent=2)


def _query(query, name):
    return query.get(name, [""])[0]


class _Handler(BaseHTTPRequestHandler):
    def _send(self, code, content, media):
        self.send_response(code)
        self.send_header("Content-Type", f"{media}; charset=utf-8")
        self.send_header("Content-Length", str(len(content)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Security-Policy", "default-src 'self'; object-src 'none'; frame-ancestors 'none'; base-uri 'none'")
        self.end_headers()
        self.wfile.write(content)

    def _json(self, code, data):
        self._send(code, json.dumps(data, ensure_ascii=True, allow_nan=False).encode(), "application/json")

    def _dispatch(self, method):
        try:
            port = self.server.server_port
            hosts = {f"127.0.0.1:{port}", f"localhost:{port}"}
            supplied = self.headers.get("Host")
            if supplied not in hosts or self.headers.get("Sec-Fetch-Site") == "cross-site":
                self._json(403, {"error": "控制台仅接受本机请求"})
                return
            if method == "POST":
                origin = self.headers.get("Origin")
                token = self.headers.get("X-PhyAOS-Token", "")
                if ((origin is not None and origin != f"http://{supplied}")
                        or not token.isascii() or not compare_digest(token, self.server.token)):
                    self._json(403, {"error": "操作授权无效，请刷新控制台"})
                    return
            parts = urlsplit(self.path)
            query = parse_qs(parts.query, max_num_fields=24)
            if method == "GET":
                data = self._get(parts.path, query)
            else:
                if self.headers.get_content_type() != "application/json":
                    raise ValueError("请求须使用 JSON")
                size = int(self.headers.get("Content-Length", 0))
                if not 0 < size <= _BODY_LIMIT or self.headers.get("Transfer-Encoding"):
                    self._json(413, {"error": "请求大小超出限制"})
                    return
                body = load_json(self.rfile.read(size).decode("utf-8"), unique_keys=True)
                if not isinstance(body, dict):
                    raise ValueError("请求必须是 JSON 对象")
                data = self._post(parts.path, body)
            if isinstance(data, dict):
                self._json(200, data)
            else:
                content, media = data
                self._send(200, content, media)
        except FileNotFoundError as error:
            self._json(404, {"error": str(error)})
        except (BrokenPipeError, ConnectionResetError):
            pass
        except (ImportError, KeyError, OSError, RecursionError, sqlite3.Error, TypeError, ValueError) as error:
            self._json(400, {"error": str(error) or type(error).__name__})

    def _get(self, path, query):
        from .console_catalogs import catalog_get

        console = self.server.console
        if path in _STATIC:
            asset, media = _STATIC[path]
            return files("phyaos").joinpath("console_assets", asset).read_bytes(), media
        if path == "/api/session":
            return {"token": self.server.token, "version": __version__}
        if path == "/api/runs":
            return console.list_runs()
        match = re.fullmatch(r"/api/runs/([a-f0-9]{20})(?:/(report|artifact|approval))?", path)
        if match:
            identifier, view = match.groups()
            if view == "report":
                return console.read_report(identifier).encode(), "text/plain"
            if view == "artifact":
                return console.read_artifact(identifier, _query(query, "step"), _query(query, "name")).encode(), "text/plain"
            if view == "approval":
                return console.read_approval(identifier, _query(query, "step")).encode(), "text/plain"
            return console.read_run(identifier)
        data = catalog_get(console.state_dir, path, query)
        if data is None:
            raise FileNotFoundError("页面或接口不存在")
        return data

    def _post(self, path, body):
        from .console_catalogs import catalog_post

        console = self.server.console
        if path == "/api/runs":
            return console.launch(body)
        if path == "/api/runs/checkout":
            return console.read_checkout(body)
        match = re.fullmatch(r"/api/runs/([a-f0-9]{20})/control", path)
        if match:
            return console.control(match[1], body)
        data = catalog_post(console.state_dir, path, body)
        if data is None:
            raise FileNotFoundError("接口不存在")
        return data

    def do_GET(self):
        self._dispatch("GET")

    def do_POST(self):
        self._dispatch("POST")

    def log_message(self, _format, *_args):
        pass


def serve_console(state_dir, port):
    console = Console(state_dir)
    try:
        with ThreadingHTTPServer(("127.0.0.1", port), _Handler) as server:
            server.console = console
            server.token = token_urlsafe(32)
            print(f"PhyAOS console: http://127.0.0.1:{server.server_port}", flush=True)
            try:
                server.serve_forever()
            except KeyboardInterrupt:
                pass
    finally:
        console.close()
