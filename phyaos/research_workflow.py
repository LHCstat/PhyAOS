"""Execute a frozen research dependency graph and keep its local evidence."""

from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from collections import Counter
from hashlib import file_digest, sha256
import json
from pathlib import Path
import platform
import re
import subprocess
import sys
from threading import Event
from time import monotonic, time

from . import __version__
from .autoresearch import evaluate_candidate, validate_labeled_cases
from .backend_capabilities import backend_candidates
from .experiment_runner import DockerRunner, load_json
from .memory_service import MemoryService
from .research_local_actions import LOCAL_ACTION_INPUTS, prepare_local_action
from .runtime import execute, git, now, write_json
from .science_reproduction import verify_archive
from .science_plugins import slurm_observations
from .skill_evolution import publish_lock


ACTIONS = {
    "assert-equal": {"actual", "expected"},
    "backend-route": {"allowed", "required", "permission"},
    "reproduce": {"study"},
    "verify-reproduction": {"directory"},
    "discover": {"dataset"},
    "arena": {"specification"},
    "materials-check": {"checker", "input"},
    "autoresearch-score": {"source", "scorer", "cases", "split", "image_id"},
    **LOCAL_ACTION_INPUTS,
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


def run_action(action, inputs, attempt_dir, run_dir, deadline, cancel, state_dir):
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
    if action == "backend-route":
        allowed, required = inputs["allowed"], inputs["required"]
        if not all(isinstance(values, list) and all(isinstance(item, str) for item in values)
                   for values in (allowed, required)):
            raise ValueError("Backend route allowlist and capabilities must be arrays of names")
        candidates = backend_candidates(required, allowed=allowed, permission=inputs["permission"])
        time_left(action, deadline)
        return {"candidates": list(candidates)}
    if action == "materials-check":
        checker = inputs["checker"]
        payload = inputs["input"]
        if checker == "slurm-observations":
            result = slurm_observations(payload)
        elif checker == "wannier90-hr" and isinstance(payload, str):
            from .materials_import import _check_wannier

            result = _check_wannier(payload)
        else:
            raise ValueError("Use slurm-observations with copied accounting records or wannier90-hr with text")
        time_left(action, deadline)
        return result
    if action == "autoresearch-score":
        source, scorer = inputs["source"], inputs["scorer"]
        cases, split, image_id = inputs["cases"], inputs["split"], inputs["image_id"]
        if not all(isinstance(script, str) and script.strip() for script in (source, scorer)):
            raise ValueError("AutoResearch candidate and scorer must be nonempty Python text")
        if split not in ("train", "holdout"):
            raise ValueError("AutoResearch split must be train or holdout")
        if not isinstance(image_id, str) or not re.fullmatch(r"sha256:[a-f0-9]{64}", image_id):
            raise ValueError("AutoResearch requires the immutable ID of a local Docker image")
        validate_labeled_cases(cases, split)

        def remaining():
            if cancel.is_set():
                raise KeyboardInterrupt
            return time_left(action, deadline)

        runner = DockerRunner.resolve(image_id, remaining)
        if runner.image_id != image_id:
            raise ValueError("Docker resolved a different image ID")
        result = evaluate_candidate(source.encode("utf-8"), scorer.encode("utf-8"), cases, split,
                                    attempt_dir / "trial", runner, remaining=remaining, cancel=cancel,
                                    case_inputs_only=True)
        remaining()
        return {**result, "split": split, "image_id": image_id}
    module_state = attempt_dir / "module"
    if action in LOCAL_ACTION_INPUTS:
        module_state, arguments = prepare_local_action(action, inputs, attempt_dir, state_dir)
        if action == "tool-call":
            from .tool_factory import ToolFactory

            # Keep Docker cleanup in the workflow process even during cancellation.
            remaining = time_left(action, deadline)
            result = ToolFactory(module_state).call(inputs["name"], inputs["input"], version=inputs["version"],
                                                    timeout=remaining, deadline=monotonic() + remaining,
                                                    cancel=cancel, logs=attempt_dir / "tool")
            time_left(action, deadline)
            return result
    elif action == "reproduce":
        if inputs["study"] != "fhs-2005":
            raise ValueError("Unknown registered study")
        argument = inputs["study"]
        arguments = [action, argument]
    elif action == "verify-reproduction":
        directory = inputs["directory"]
        if not isinstance(directory, str) or not Path(directory).is_absolute():
            raise ValueError("Expected a directory produced by a completed workflow step")
        artifact = Path(directory).resolve(strict=True)
        if not artifact.is_relative_to(run_dir) or artifact == run_dir:
            raise ValueError("Reproduction archive lies outside this workflow")
        arguments = [action, str(artifact)]
    else:
        payload = next(iter(inputs.values()))
        if not isinstance(payload, dict):
            raise ValueError(f"{action} requires an inline JSON object or an upstream object")
        source = attempt_dir / "action-input.json"
        write_json(source, payload)
        arguments = [action, str(source)]
    command = [sys.executable, "-m", "phyaos", "--state-dir", str(module_state), *arguments]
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
        timeout_errors = (TimeoutError, subprocess.TimeoutExpired)
        timed_out = isinstance(error, timeout_errors) or isinstance(error.__cause__, timeout_errors)
        attempt["status"] = ("interrupted" if isinstance(error, KeyboardInterrupt) else
                             "timed_out" if timed_out else "failed")
        retry = attempt["status"] != "interrupted" and len(record["attempts"]) < max_attempts
        record["status"] = "pending" if retry else ("interrupted" if attempt["status"] == "interrupted" else "failed")
    else:
        record["output"] = output
        attempt["output_sha256"] = digest(output)
        record["status"] = attempt["status"] = "succeeded"
    attempt["ended_at"] = now()
    attempt["artifacts"] = {}
    for name in ("inputs.json", "action-input.json", "action-input.txt", "stdout.log", "stderr.log",
                 "tool/stdout.log", "tool/stderr.log", "trial/experiment/stdout.log", "trial/experiment/stderr.log",
                 "trial/evaluator/stdout.log", "trial/evaluator/stderr.log"):
        path = attempt_dir / name
        if path.is_file():
            attempt["artifacts"][name] = path_digest(path)


def check_resume_evidence(state, run_dir, specs):
    frozen = load_json((run_dir / "plan.json").read_text(encoding="utf-8"), unique_keys=True)
    if digest(frozen) != state["plan_sha256"]:
        raise ValueError("Frozen plan does not match the workflow fingerprint")
    memory = run_dir / "memory-context.json"
    expected_context = state.get("memory_context_sha256")
    if expected_context is None:
        raise ValueError("Workflow checkpoint predates the project-memory evidence format")
    if not memory.is_file() or not memory.resolve().is_relative_to(run_dir) or path_digest(memory) != expected_context:
        raise ValueError("Recalled project context is missing or changed")
    checked_archives = set()
    for identifier, row in state["steps"].items():
        for attempt in row["attempts"]:
            for name, expected in attempt.get("artifacts", {}).items():
                path = run_dir / attempt["directory"] / name
                if not path.resolve().is_relative_to(run_dir) or not path.is_file() or path_digest(path) != expected:
                    raise ValueError(f"Stored evidence for step {identifier!r} is missing or changed")
        if row["status"] != "succeeded":
            continue
        output = row["output"]
        if digest(output) != row["attempts"][-1]["output_sha256"]:
            raise ValueError(f"Stored output for step {identifier!r} has changed")
        if specs[identifier]["action"] in {"reproduce", "verify-reproduction"}:
            archive = Path(output["directory"]).resolve()
            evidence_sha256 = output["evidence_sha256"]
            archive_run_id = output["run_id"]
            if not archive.is_relative_to(run_dir) or archive == run_dir:
                raise ValueError("Reproduction evidence lies outside this workflow")
            identity = (archive, evidence_sha256, archive_run_id)
            if identity not in checked_archives:
                manifest = verify_archive(archive)
                if manifest["evidence_sha256"] != evidence_sha256 or manifest["run_id"] != archive_run_id:
                    raise ValueError(f"Reproduction manifest for step {identifier!r} has changed")
                checked_archives.add(identity)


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
    lines.extend(("", "[Frozen plan](plan.json) · [State and evidence](state.json) · [Recalled project context](memory-context.json)", ""))
    return "\n".join(lines)


class ResearchWorkflow:
    def __init__(self, state_dir: Path):
        self.state_dir = state_dir.resolve()
        self.root = self.state_dir / "research"

    def run(self, plan, *, approve=None, retry_interrupted=None):
        for step in plan["steps"]:
            if ACTIONS.get(step["action"]) != step["inputs"].keys():
                raise ValueError(f"Step {step['id']!r} has an unregistered action or unexpected inputs")
            if step["action"] == "autoresearch-score" and not step["approval"]:
                raise ValueError(f"Step {step['id']!r} requires approval before evaluating candidate software")
        plan_sha256 = digest(plan)
        # Keep nested science archives below the Windows CreateProcess path limit.
        run_id = plan_sha256[:20]
        run_dir = self.root / run_id
        run_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
        checkpoint = run_dir / "state.json"
        specs = {step["id"]: step for step in plan["steps"]}
        with publish_lock(checkpoint):
            if checkpoint.exists():
                state = load_json(checkpoint.read_text(encoding="utf-8"), unique_keys=True)
                if state["engine_version"] != __version__ or state["plan_sha256"] != plan_sha256:
                    raise ValueError("Workflow state belongs to a different plan or installed PhyAOS version")
                check_resume_evidence(state, run_dir, specs)
            else:
                write_json(run_dir / "plan.json", plan)
                query = plan["description"].replace("\0", "")[:1024].strip() or None
                memory = MemoryService(self.state_dir).context(plan["project"], query)
                context = run_dir / "memory-context.json"
                write_json(context, memory)
                state = {"schema_version": 1, "run_id": run_id, "plan_sha256": plan_sha256, "engine_version": __version__,
                         "environment": evidence_environment(),
                         "memory_context_sha256": path_digest(context),
                         "project": plan["project"], "directory": str(run_dir), "status": "pending",
                         "deadline_unix": None, "steps": {step["id"]: {"status": "pending", "attempts": []}
                                                        for step in plan["steps"]}}
                write_json(checkpoint, state)
            records = state["steps"]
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
            if state["status"] in {"succeeded", "failed"} and "memory_entries" not in state:
                statuses = Counter(row["status"] for row in records.values())
                summary = ", ".join(f"{number} {status}" for status, number in sorted(statuses.items()))
                memory = MemoryService(self.state_dir).ingest_run(plan["project"], run_id, [{
                    "kind": "task" if state["status"] == "succeeded" else "failure", "key": f"workflow-{run_id}",
                    "content": f"Research workflow {run_id} finished as {state['status']}. Steps: {summary}.",
                    "source": f"research/{run_id}/state.json",
                }])
                state["memory_entries"] = [entry["id"] for entry in memory["entries"]]
                write_json(checkpoint, state)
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
                            if spec["action"] == "memory-recall" and inputs["project"] != plan["project"]:
                                raise ValueError("Workflow memory recall is limited to its own project")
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
                                          min(state["deadline_unix"], current + spec["timeout"]), cancel, self.state_dir)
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
