"""Execute a frozen research dependency graph and keep its local evidence."""

from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from hashlib import file_digest, sha256
import json
from pathlib import Path
import platform
import subprocess
import sys
from threading import Event
from time import time

from . import __version__
from .experiment_runner import load_json
from .runtime import execute, git, now, write_json
from .skill_evolution import publish_lock


ACTIONS = {
    "assert-equal": {"actual", "expected"},
    "reproduce": {"study"},
    "verify-reproduction": {"directory"},
    "discover": {"dataset"},
    "arena": {"specification"},
}
FINISHED = {"succeeded", "skipped", "blocked", "failed", "interrupted"}


def canonical(value):
    return json.dumps(value, ensure_ascii=True, sort_keys=True, separators=(",", ":"), allow_nan=False)


def digest(value):
    return sha256(canonical(value).encode("ascii")).hexdigest()


def path_digest(path):
    with path.open("rb") as stream:
        return file_digest(stream, "sha256").hexdigest()


def evidence_environment():
    source = Path(__file__).resolve()
    checkout = source.parent.parent
    revision = None
    if (checkout / ".git").exists():
        try:
            revision = git(checkout, "rev-parse", "--verify", "HEAD")
        except (OSError, ValueError, subprocess.TimeoutExpired):
            pass
    return {"python": platform.python_version(), "platform": platform.platform(),
            "source_commit": revision, "orchestrator_sha256": path_digest(source)}


def resolve_inputs(value, records):
    if isinstance(value, dict):
        if "$step" in value:
            step, field = value["$step"], value["field"]
            try:
                record = records[step]
                output = record["output"]
                expected = record["attempts"][-1]["output_sha256"]
                if digest(output) != expected:
                    raise ValueError(f"Stored output for {step!r} has changed")
                return output[field]
            except KeyError as error:
                raise ValueError(f"Missing output {field!r} from {step!r}") from error
        return {key: resolve_inputs(item, records) for key, item in value.items()}
    if isinstance(value, list):
        return [resolve_inputs(item, records) for item in value]
    return value


def time_left(action, deadline):
    remaining = deadline - time()
    if remaining <= 0:
        raise subprocess.TimeoutExpired(action, 0)
    return remaining


def run_action(action, inputs, attempt_dir, run_dir, deadline, cancel):
    attempt_dir.mkdir(parents=True)
    write_json(attempt_dir / "inputs.json", inputs)
    time_left(action, deadline)
    if cancel.is_set():
        raise KeyboardInterrupt
    if action == "assert-equal":
        if canonical(inputs["actual"]) != canonical(inputs["expected"]):
            raise ValueError("The observed value differs from the frozen expectation")
        time_left(action, deadline)
        return {"passed": True}
    if action == "reproduce":
        if inputs["study"] != "fhs-2005":
            raise ValueError("Unknown registered study")
        argument = inputs["study"]
    elif action == "verify-reproduction":
        directory = inputs["directory"]
        if not isinstance(directory, str) or not Path(directory).is_absolute():
            raise ValueError("Expected a directory produced by a completed workflow step")
        artifact = Path(directory).resolve(strict=True)
        if not artifact.is_relative_to(run_dir) or artifact == run_dir:
            raise ValueError("Reproduction archive lies outside this workflow")
        argument = str(artifact)
    else:
        payload = next(iter(inputs.values()))
        if not isinstance(payload, dict):
            raise ValueError(f"{action} requires an inline JSON object or an upstream object")
        source = attempt_dir / "action-input.json"
        write_json(source, payload)
        argument = str(source)
    command = [sys.executable, "-m", "phyaos", "--state-dir", str(attempt_dir / "module"), action, argument]
    code = execute(command, "", Path.cwd(), attempt_dir, time_left(action, deadline),
                   cancel=cancel, output_limit=5 * 1024 * 1024)
    time_left(action, deadline)
    if code != 0:
        raise ValueError(f"{action} exited with code {code}. Inspect the recorded logs")
    output = load_json((attempt_dir / "stdout.log").read_text(encoding="utf-8"), unique_keys=True)
    if not isinstance(output, dict):
        raise ValueError("A research action must return a JSON object")
    time_left(action, deadline)
    return output


def complete_attempt(future, attempt_dir, record, max_attempts):
    attempt = record["attempts"][-1]
    try:
        output = future.result()
    except (Exception, KeyboardInterrupt) as error:
        attempt["error"] = str(error) or type(error).__name__
        attempt["status"] = ("interrupted" if isinstance(error, KeyboardInterrupt) else
                             "timed_out" if isinstance(error, subprocess.TimeoutExpired) else "failed")
        retry = attempt["status"] != "interrupted" and len(record["attempts"]) < max_attempts
        record["status"] = "pending" if retry else ("interrupted" if attempt["status"] == "interrupted" else "failed")
    else:
        record["output"] = output
        attempt["output_sha256"] = digest(output)
        record["status"] = attempt["status"] = "succeeded"
    attempt["ended_at"] = now()
    attempt["artifacts"] = {}
    for name in ("inputs.json", "action-input.json", "stdout.log", "stderr.log"):
        path = attempt_dir / name
        if path.is_file():
            attempt["artifacts"][name] = path_digest(path)


def check_resume_evidence(state, run_dir):
    frozen = load_json((run_dir / "plan.json").read_text(encoding="utf-8"), unique_keys=True)
    if digest(frozen) != state["plan_sha256"]:
        raise ValueError("Frozen plan does not match the workflow fingerprint")
    for identifier, row in state["steps"].items():
        for attempt in row["attempts"]:
            for name, expected in attempt.get("artifacts", {}).items():
                path = run_dir / attempt["directory"] / name
                if not path.resolve().is_relative_to(run_dir) or not path.is_file() or path_digest(path) != expected:
                    raise ValueError(f"Stored evidence for step {identifier!r} is missing or changed")
        if row["status"] == "succeeded" and digest(row["output"]) != row["attempts"][-1]["output_sha256"]:
            raise ValueError(f"Stored output for step {identifier!r} has changed")


def expire_pending(state):
    deadline = state["deadline_unix"]
    expired = deadline is not None and deadline <= time()
    if expired:
        for row in state["steps"].values():
            if row["status"] in {"pending", "waiting_approval"}:
                row.update(status="failed", error="Workflow wall-clock budget exhausted")
    return expired


def render_report(state):
    lines = [f"# Research workflow {state['project']}", "", f"Status **{state['status']}**",
             f"Plan SHA-256 `{state['plan_sha256']}`", f"PhyAOS `{state['engine_version']}`", "",
             "| Step | Status | Attempts |", "| --- | --- | --- |"]
    for identifier, row in state["steps"].items():
        links = [f"[{number}]({attempt['directory']}/inputs.json)" if "inputs.json" in attempt.get("artifacts", {})
                 else str(number) for number, attempt in enumerate(row["attempts"], 1)]
        lines.append(f"| `{identifier}` | {row['status']} | {', '.join(links)} |")
    lines.extend(("", "[Frozen plan](plan.json) · [State and evidence](state.json)", ""))
    return "\n".join(lines)


class ResearchWorkflow:
    def __init__(self, state_dir: Path):
        self.root = state_dir.resolve() / "research"

    def run(self, plan, *, approve=None, retry_interrupted=None):
        for step in plan["steps"]:
            if ACTIONS.get(step["action"]) != step["inputs"].keys():
                raise ValueError(f"Step {step['id']!r} has an unregistered action or unexpected inputs")
        plan_sha256 = digest(plan)
        # Keep nested science archives below the Windows CreateProcess path limit.
        run_id = plan_sha256[:20]
        run_dir = self.root / run_id
        run_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
        checkpoint = run_dir / "state.json"
        with publish_lock(checkpoint):
            if checkpoint.exists():
                state = load_json(checkpoint.read_text(encoding="utf-8"), unique_keys=True)
                if state["engine_version"] != __version__ or state["plan_sha256"] != plan_sha256:
                    raise ValueError("Workflow state belongs to a different plan or installed PhyAOS version")
                check_resume_evidence(state, run_dir)
            else:
                write_json(run_dir / "plan.json", plan)
                state = {"schema_version": 1, "run_id": run_id, "plan_sha256": plan_sha256, "engine_version": __version__,
                         "environment": evidence_environment(),
                         "project": plan["project"], "directory": str(run_dir), "status": "pending",
                         "deadline_unix": None, "steps": {step["id"]: {"status": "pending", "attempts": []}
                                                        for step in plan["steps"]}}
                write_json(checkpoint, state)
            records = state["steps"]
            specs = {step["id"]: step for step in plan["steps"]}
            for record in records.values():
                if record["status"] == "running":
                    record["status"] = record["attempts"][-1]["status"] = "interrupted"
                    record["attempts"][-1]["error"] = "Previous execution did not reach a persisted outcome"
            expired = expire_pending(state)
            if retry_interrupted is not None and not expired:
                record = records.get(retry_interrupted)
                if not record or record["status"] != "interrupted" or len(record["attempts"]) >= specs[retry_interrupted]["attempts"]:
                    raise ValueError("Step has no interrupted attempt eligible for retry")
                record["status"] = "pending"
            if approve is not None and not expired:
                identifier, reviewer = approve
                record = records.get(identifier)
                if not record or record["status"] != "waiting_approval" or not reviewer.strip():
                    raise ValueError("Choose a step awaiting approval and provide a reviewer")
                record["approved_by"] = reviewer.strip()
                record["approved_at"] = now()
                record["status"] = "pending"
            write_json(checkpoint, state)
            self._drive(state, specs, plan, run_dir, checkpoint)
            (run_dir / "report.md").write_text(render_report(state), encoding="utf-8", newline="\n")
            return state

    def _drive(self, state, specs, plan, run_dir, checkpoint):
        records = state["steps"]
        active = {}
        cancel = Event()
        with ThreadPoolExecutor(max_workers=plan["parallelism"]) as pool:
            try:
                while True:
                    changed = False
                    for step_number, (identifier, spec) in enumerate(specs.items(), 1):
                        if len(active) >= plan["parallelism"]:
                            break
                        record = records[identifier]
                        if record["status"] != "pending":
                            continue
                        statuses = [records[parent]["status"] for parent in spec["after"]]
                        if any(status in FINISHED - {"succeeded", "interrupted"} for status in statuses):
                            record["status"] = "blocked"
                            changed = True
                            continue
                        if any(status != "succeeded" for status in statuses):
                            continue
                        changed = True
                        try:
                            condition = spec.get("when")
                            if condition:
                                observed = resolve_inputs({"$step": condition["step"], "field": condition["field"]}, records)
                                if canonical(observed) != canonical(condition["equals"]):
                                    record["status"] = "skipped"
                                    continue
                            inputs = resolve_inputs(spec["inputs"], records)
                        except ValueError as error:
                            record.update(status="failed", error=str(error))
                            continue
                        if spec["approval"] and "approved_by" not in record:
                            record["status"] = "waiting_approval"
                            continue
                        if state["deadline_unix"] is None:
                            state["deadline_unix"] = time() + plan["max_seconds"]
                        current = time()
                        if state["deadline_unix"] <= current:
                            record.update(status="failed", error="Workflow wall-clock budget exhausted")
                            continue
                        relative = Path("steps") / str(step_number) / str(len(record["attempts"]) + 1)
                        record["attempts"].append({"status": "running", "started_at": now(),
                                                   "input_sha256": digest(inputs), "directory": relative.as_posix()})
                        record["status"] = "running"
                        write_json(checkpoint, state)
                        attempt_dir = run_dir / relative
                        job = pool.submit(run_action, spec["action"], inputs, attempt_dir, run_dir,
                                          min(state["deadline_unix"], current + spec["timeout"]), cancel)
                        active[job] = identifier, attempt_dir
                    if not active:
                        if changed:
                            continue
                        break
                    for future in wait(active, return_when=FIRST_COMPLETED).done:
                        identifier, attempt_dir = active.pop(future)
                        complete_attempt(future, attempt_dir, records[identifier], specs[identifier]["attempts"])
                        write_json(checkpoint, state)
            except KeyboardInterrupt:
                cancel.set()
                for future, (identifier, attempt_dir) in active.items():
                    complete_attempt(future, attempt_dir, records[identifier], specs[identifier]["attempts"])
                state["status"] = "interrupted"
                write_json(checkpoint, state)
                return
        expire_pending(state)
        statuses = {row["status"] for row in records.values()}
        state["status"] = next((status for status in ("interrupted", "waiting_approval", "failed") if status in statuses),
                               "failed" if "blocked" in statuses else "succeeded")
        write_json(checkpoint, state)
