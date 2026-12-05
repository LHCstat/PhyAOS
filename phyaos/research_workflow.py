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
from types import MappingProxyType

from . import __version__
from .autoresearch import evaluate_candidate, validate_labeled_cases
from .backend_capabilities import backend_candidates
from .backends import ADAPTERS
from .experiment_runner import DockerRunner, load_json
from .memory import nonempty
from .memory_service import CANDIDATE_FIELDS, MAX_CANDIDATES, MemoryService, prepare_run_candidates
from .research_agent import run_research_agent
from .research_local_actions import LOCAL_ACTION_INPUTS, prepare_local_action
from .research_plan import MAX_PLAN_BYTES, validate_execution_plan
from .runtime import Runtime, execute, git, now, write_json
from .science_reproduction import verify_archive
from .science_plugins import slurm_observations
from .skill_evolution import file_lock


ACTIONS = {
    "agent-run": {"prompt", "backend", "required"},
    "assert-equal": {"actual", "expected"},
    "backend-route": {"allowed", "required", "permission"},
    "reproduce": {"study"},
    "verify-reproduction": {"directory"},
    "discover": {"dataset"},
    "arena": {"specification"},
    "materials-check": {"checker", "input"},
    "autoresearch-score": {"source", "scorer", "cases", "split", "image_id"},
    "tool-discover": {"task", "input", "allowed"},
    "tool-invoke": {"task", "input", "allowed", "selected"},
    "memory-capture": {"candidates"},
    **LOCAL_ACTION_INPUTS,
}
ACTION_APPROVAL_ERRORS = MappingProxyType({
    "agent-run": "Agent step {step!r} requires explicit approval",
    "autoresearch-score": "Step {step!r} requires approval before evaluating candidate software",
    "tool-invoke": "Step {step!r} requires approval before invoking a discovered tool",
    "memory-capture": "Step {step!r} requires approval before recording project memory",
})
FINISHED = {"succeeded", "skipped", "blocked", "failed", "interrupted"}
AGENT_PERMIT_FIELDS = {"repo", "base_commit", "backends", "max_invocations", "include_memory", "allow_conditional"}
MAX_AGENT_INVOCATIONS = 128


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


def normalize_agent_permit(permit):
    if not isinstance(permit, dict) or permit.keys() != AGENT_PERMIT_FIELDS:
        raise ValueError("Agent steps require an explicit operator permit")
    repo, commit = permit["repo"], permit["base_commit"]
    if not isinstance(repo, str) or not repo or "\0" in repo:
        raise ValueError("The Agent operator permit needs a repository directory")
    repo = Path(repo).resolve(strict=True)
    if not repo.is_dir():
        raise ValueError("The Agent operator permit needs a repository directory")
    if not isinstance(commit, str) or not re.fullmatch(r"(?:[0-9a-f]{40}|[0-9a-f]{64})", commit):
        raise ValueError("The Agent operator permit needs a full Git commit ID")
    backends = permit["backends"]
    if (not isinstance(backends, list) or not backends
            or any(not isinstance(name, str) or name not in ADAPTERS for name in backends)
            or len(set(backends)) != len(backends)):
        raise ValueError("The Agent operator permit needs an ordered list of distinct registered backends")
    limit = permit["max_invocations"]
    if type(limit) is not int or not 1 <= limit <= MAX_AGENT_INVOCATIONS:
        raise ValueError(f"Agent invocations must be an integer between 1 and {MAX_AGENT_INVOCATIONS}")
    if any(type(permit[name]) is not bool for name in ("include_memory", "allow_conditional")):
        raise ValueError("Agent permit switches must be Boolean")
    return {**permit, "repo": str(repo), "backends": list(backends)}


def agent_request_file(identifier):
    return Path("agent-approvals") / f"step-{identifier}.json"


def memory_request_file(identifier):
    return Path("memory-approvals") / f"step-{identifier}.json"


def archived_agent_memory_output(run_dir, step, attempt):
    archived_sha256 = attempt["artifacts"].get("agent-result.json")
    artifact = Path(attempt["directory"]) / "agent-result.json"
    path = run_dir / artifact
    message = f"Archived Agent output for memory source step {step!r} is missing or changed"
    if (archived_sha256 is None or not path.is_relative_to(run_dir)
            or path.resolve() != path or not path.is_file()):
        raise ValueError(message)
    try:
        payload = path.read_bytes()
        if sha256(payload).hexdigest() != archived_sha256:
            raise ValueError("Archived bytes do not match their digest")
        output = load_json(payload.decode("utf-8"), unique_keys=True)
        if not isinstance(output, dict) or digest(output) != attempt["output_sha256"]:
            raise ValueError("Archived output does not match the committed step output")
    except (OSError, ValueError, RecursionError) as error:
        raise ValueError(message) from error
    return output, artifact, archived_sha256


def prepare_memory_request(spec, specs, project, state, run_dir):
    identifier = spec["id"]
    run_id = run_dir.name
    candidates = spec["inputs"]["candidates"]
    origin = {"artifact": f"research/{run_id}/plan.json", "plan_sha256": state["plan_sha256"]}
    records = state["steps"]
    if isinstance(candidates, dict) and "$step" in candidates:
        step, field = candidates["$step"], candidates["field"]
        candidates = resolve_inputs(candidates, records)
        attempt = records[step]["attempts"][-1]
        origin = {"artifact": f"research/{run_id}/state.json", "step_id": step, "field": field,
                  "output_sha256": attempt["output_sha256"]}
        if specs[step]["action"] == "agent-run":
            archived_output, artifact, archived_sha256 = archived_agent_memory_output(run_dir, step, attempt)
            candidates = archived_output[field]
            origin.update(artifact=f"research/{run_id}/{artifact.as_posix()}", artifact_sha256=archived_sha256)
    if isinstance(candidates, str):
        if len(candidates.encode("utf-8")) > MAX_PLAN_BYTES:
            raise ValueError(f"Memory candidate JSON exceeds {MAX_PLAN_BYTES} bytes")
        try:
            candidates = load_json(candidates, unique_keys=True, preserve_decimal=True)
        except RecursionError as error:
            raise ValueError("Memory candidate JSON is nested too deeply") from error
    if isinstance(candidates, dict):
        candidates = [candidates]
    if not isinstance(candidates, list) or len(candidates) > MAX_CANDIDATES:
        raise ValueError(f"Memory candidates must be a JSON object or an array of at most {MAX_CANDIDATES} items")
    for candidate in candidates:
        if not isinstance(candidate, dict) or candidate.keys() - (CANDIDATE_FIELDS - {"source"}):
            raise ValueError("Memory candidates may only contain kind, key, content and expires_at fields")
    relative = memory_request_file(identifier)
    source = f"research/{run_id}/{relative.as_posix()}"
    prepare_run_candidates(run_id, [{**item, "source": source} for item in candidates])
    request = {"project": project, "run_id": run_id, "step_id": identifier,
               "origin": origin, "source": source, "candidates": candidates}
    if len(canonical(request)) > MAX_PLAN_BYTES:
        raise ValueError(f"Memory approval request exceeds {MAX_PLAN_BYTES} bytes")
    request_sha256 = digest(request)
    record = records[identifier]
    path = run_dir / relative
    if path.resolve() != path:
        raise ValueError("Memory approval request path must stay inside its workflow directory")
    if "memory_request_sha256" in record:
        if request_sha256 != record["memory_request_sha256"]:
            raise ValueError("Memory candidates changed since the approval request was recorded")
    else:
        path.parent.mkdir(exist_ok=True)
        write_json(path, request)
        record["memory_request_sha256"] = request_sha256
    return request


def run_memory_capture(request, attempt_dir, state_dir, deadline, cancel):
    attempt_dir.mkdir(parents=True)
    write_json(attempt_dir / "inputs.json", request)

    def check_active():
        if cancel.is_set():
            raise KeyboardInterrupt
        time_left("memory-capture", deadline)

    check_active()
    candidates = [{**item, "source": request["source"]} for item in request["candidates"]]
    result = MemoryService(state_dir).ingest_run(request["project"], request["run_id"], candidates,
                                                 before_commit=check_active)
    return {"entry_ids": [entry["id"] for entry in result["entries"]], "recorded": result["recorded"],
            "duplicates": result["duplicates"], "request_sha256": digest(request)}


def prepare_agent_request(inputs, permit, state, identifier, run_dir):
    nonempty(inputs["prompt"], "Agent prompt")
    required = inputs["required"]
    if not isinstance(required, list) or any(not isinstance(name, str) for name in required):
        raise ValueError("Agent required capabilities must be an array of names")
    candidates = backend_candidates(required, allowed=permit["backends"],
                                    allow_conditional=permit["allow_conditional"])
    selected = inputs["backend"]
    if selected is None and candidates:
        selected = candidates[0]
    if selected not in candidates:
        raise ValueError("No permitted backend meets the Agent step's capability requirements")
    memory_sha256 = state["memory_context_sha256"] if permit["include_memory"] else None
    request = {"backend": selected, "inputs": inputs, "permission": "read-only",
               "memory_context_sha256": memory_sha256}
    original_fingerprint = digest(request)
    request["backend_order"] = list(candidates) if inputs["backend"] is None else [selected]
    record = state["steps"][identifier]
    request_path = run_dir / agent_request_file(identifier)
    if request_path.resolve() != request_path:
        raise ValueError("Agent approval request path must stay inside its workflow directory")
    if "agent_request_sha256" in record:
        if digest(request) != record["agent_request_sha256"]:
            if original_fingerprint != record["agent_request_sha256"]:
                raise ValueError("Agent arguments have changed since the approval request was recorded")
            # Older approval requests only authorized their single named backend.
            request["backend_order"] = [selected]
    else:
        request_path.parent.mkdir(exist_ok=True)
        write_json(request_path, request)
        record["agent_request_sha256"] = digest(request)
    return request


class AgentAttemptError(RuntimeError):
    def __init__(self, status, message):
        super().__init__(message)
        self.status = status


def run_agent_action(request, permit, attempt_dir, run_dir, deadline, cancel):
    attempt_dir.mkdir(parents=True)
    inputs = request["inputs"]
    write_json(attempt_dir / "inputs.json", inputs)
    memory = None
    if permit["include_memory"]:
        data = (run_dir / "memory-context.json").read_bytes()
        if sha256(data).hexdigest() != request["memory_context_sha256"]:
            raise ValueError("Agent memory context changed after approval")
        memory = load_json(data.decode("utf-8"), unique_keys=True)["markdown"]
    remaining = time_left("agent-run", deadline)
    if cancel.is_set():
        raise KeyboardInterrupt
    try:
        result = run_research_agent(
            Runtime(attempt_dir / "agent"), prompt=inputs["prompt"], repo=Path(permit["repo"]),
            base_commit=permit["base_commit"], allowed_backends=permit["backends"],
            required_capabilities=inputs["required"], backend=request["backend"], permission="read-only",
            timeout_seconds=remaining, deadline=monotonic() + remaining, cancel=cancel,
            allow_conditional=permit["allow_conditional"], include_memory=permit["include_memory"],
            memory_snapshot=memory,
        )
        write_json(attempt_dir / "agent-result.json", result)
        status = result["status"]
    except Exception as error:
        raise AgentAttemptError("interrupted", "Agent attempt did not reach an archived outcome") from error
    if status != "succeeded":
        status = status if status in {"failed", "unavailable", "interrupted", "timed_out"} else "interrupted"
        raise AgentAttemptError(status, result.get("error") or f"Agent attempt returned {status}")
    if deadline <= time():
        raise AgentAttemptError("timed_out", "Agent result arrived after the workflow deadline")
    return result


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
    if action in {"tool-discover", "tool-invoke"}:
        from .tool_discovery import discover_tools, invoke_discovered_tool, require_current_tool_selection
        from .tool_factory import ToolFactory

        factory = ToolFactory(state_dir)
        task, value, allowed = inputs["task"], inputs["input"], inputs["allowed"]
        if action == "tool-discover":
            result = discover_tools(factory.registry, task, value, allowed=allowed)
        else:
            selected = require_current_tool_selection(factory.registry, task, value, inputs["selected"], allowed=allowed)
            if cancel.is_set():
                raise KeyboardInterrupt
            remaining = time_left(action, deadline)
            result = invoke_discovered_tool(factory, selected, value, allowed=allowed, timeout=remaining,
                                            deadline=monotonic() + remaining, cancel=cancel, logs=attempt_dir / "tool")
        if cancel.is_set():
            raise KeyboardInterrupt
        time_left(action, deadline)
        return result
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
        if isinstance(error, AgentAttemptError):
            attempt["status"] = error.status
            uncertain = error.status in {"interrupted", "timed_out"}
        else:
            timeout_errors = (TimeoutError, subprocess.TimeoutExpired)
            timed_out = isinstance(error, timeout_errors) or isinstance(error.__cause__, timeout_errors)
            uncertain = isinstance(error, KeyboardInterrupt)
            attempt["status"] = "interrupted" if uncertain else "timed_out" if timed_out else "failed"
        retry = not uncertain and len(record["attempts"]) < max_attempts
        record["status"] = "pending" if retry else "interrupted" if uncertain else "failed"
    else:
        record["output"] = output
        attempt["output_sha256"] = digest(output)
        record["status"] = attempt["status"] = "succeeded"
    attempt["ended_at"] = now()
    attempt["artifacts"] = {}
    for name in ("inputs.json", "agent-result.json", "action-input.json", "action-input.txt", "stdout.log", "stderr.log",
                 "tool/stdout.log", "tool/stderr.log", "tool/docker-cleanup.log",
                 "trial/experiment/stdout.log", "trial/experiment/stderr.log",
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
    if "agent_permit" in state:
        reserved = [attempt.get("agent_reservation")
                    for identifier, row in state["steps"].items() if specs[identifier]["action"] == "agent-run"
                    for attempt in row["attempts"]]
        count = state.get("agent_reservations")
        if (type(count) is not int or not 0 <= count <= state["agent_permit"]["max_invocations"]
                or any(type(number) is not int for number in reserved)
                or sorted(reserved) != list(range(1, count + 1))):
            raise ValueError("Stored Agent reservation ledger is inconsistent")
    checked_archives = set()
    for identifier, row in state["steps"].items():
        if (specs[identifier]["action"] == "memory-capture" and "memory_request_sha256" not in row
                and (row["status"] == "waiting_approval" or "approved_by" in row)):
            raise ValueError(f"Stored memory approval request for step {identifier!r} is missing")
        if "memory_request_sha256" in row:
            request = run_dir / memory_request_file(identifier)
            try:
                if (request.resolve() != request or not request.is_file()
                        or digest(load_json(request.read_text(encoding="utf-8"), unique_keys=True))
                        != row["memory_request_sha256"]):
                    raise ValueError("Approval request does not match its digest")
            except (OSError, ValueError, RecursionError) as error:
                raise ValueError(f"Stored memory approval request for step {identifier!r} is missing or changed") from error
        if "agent_request_sha256" in row:
            request = run_dir / agent_request_file(identifier)
            if (not request.resolve().is_relative_to(run_dir) or not request.is_file()
                    or digest(load_json(request.read_text(encoding="utf-8"), unique_keys=True)) != row["agent_request_sha256"]):
                raise ValueError(f"Stored approval request for step {identifier!r} is missing or changed")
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
        status = row["status"]
        if status == "waiting_approval" and "agent_request_sha256" in row:
            status = f"[waiting_approval]({agent_request_file(identifier).as_posix()})"
        if status == "waiting_approval" and "memory_request_sha256" in row:
            status = f"[waiting_approval]({memory_request_file(identifier).as_posix()})"
        lines.append(f"| `{identifier}` | {status} | {', '.join(links)} |")
    if "agent_permit" in state:
        lines.extend(("", f"Agent invocation reservations **{state['agent_reservations']}** / "
                          f"**{state['agent_permit']['max_invocations']}**"))
    lines.extend(("", "[Frozen plan](plan.json) · [State and evidence](state.json) · [Recalled project context](memory-context.json)", ""))
    return "\n".join(lines)


def validate_workflow_actions(steps) -> bool:
    """Check registered input fields and required approval, then report whether an Agent permit is needed."""
    for step in steps:
        action = step["action"]
        if ACTIONS.get(action) != step["inputs"].keys():
            raise ValueError(f"Step {step['id']!r} has an unregistered action or unexpected inputs")
        if action in ACTION_APPROVAL_ERRORS and not step["approval"]:
            raise ValueError(ACTION_APPROVAL_ERRORS[action].format(step=step["id"]))
    return any(step["action"] == "agent-run" for step in steps)


class ResearchWorkflow:
    def __init__(self, state_dir: Path):
        self.state_dir = state_dir.resolve()
        self.root = self.state_dir / "research"

    def run(self, plan, *, approve=None, retry_interrupted=None, agent_permit=None, pause=None, cancel=None):
        plan = validate_execution_plan(plan)
        has_agent = validate_workflow_actions(plan["steps"])
        if has_agent:
            agent_permit = normalize_agent_permit(agent_permit)
        elif agent_permit is not None:
            raise ValueError("The Agent operator permit requires at least one agent-run step")
        plan_sha256 = digest(plan)
        # Keep nested science archives below the Windows CreateProcess path limit.
        run_id = plan_sha256[:20]
        run_dir = self.root / run_id
        if run_dir.resolve() != run_dir:
            raise ValueError("Workflow run directory cannot resolve through a link")
        run_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
        checkpoint = run_dir / "state.json"
        lock = run_dir / "state.lock"
        if any(path.resolve() != path for path in (checkpoint, lock)):
            raise ValueError("Workflow state and lock paths must stay inside their run directory")
        specs = {step["id"]: step for step in plan["steps"]}
        with file_lock(lock, record="Research workflow"):
            if checkpoint.exists():
                state = load_json(checkpoint.read_text(encoding="utf-8"), unique_keys=True)
                if state["engine_version"] != __version__ or state["plan_sha256"] != plan_sha256:
                    raise ValueError("Workflow state belongs to a different plan or installed PhyAOS version")
                if state.get("agent_permit") != agent_permit:
                    raise ValueError("Agent operator permit differs from the frozen workflow permit")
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
                if has_agent:
                    state.update(agent_permit=agent_permit, agent_reservations=0)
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
                if specs[identifier]["action"] == "memory-capture":
                    prepare_memory_request(specs[identifier], specs, plan["project"], state, run_dir)
                record["approved_by"] = reviewer.strip()
                record["approved_at"] = now()
                record["status"] = "pending"
            write_json(checkpoint, state)
            self._drive(state, specs, plan, run_dir, checkpoint, pause, cancel)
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

    def _drive(self, state, specs, plan, run_dir, checkpoint, pause, cancel):
        records = state["steps"]
        permit = state.get("agent_permit")
        active = {}
        interactive = cancel is not None or pause is not None
        cancel = cancel if cancel is not None else Event()
        with ThreadPoolExecutor(max_workers=plan["parallelism"]) as pool:
            try:
                while True:
                    changed = False
                    for step_number, (identifier, spec) in enumerate(specs.items(), 1):
                        if cancel.is_set() or (pause is not None and pause.is_set()) or len(active) >= plan["parallelism"]:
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
                        agent_request = None
                        memory_request = None
                        try:
                            condition = spec.get("when")
                            if condition:
                                observed = resolve_inputs({"$step": condition["step"], "field": condition["field"]}, records)
                                if canonical(observed) != canonical(condition["equals"]):
                                    record["status"] = "skipped"
                                    continue
                            if spec["action"] == "memory-capture":
                                memory_request = prepare_memory_request(spec, specs, plan["project"], state, run_dir)
                                inputs = memory_request
                            else:
                                inputs = resolve_inputs(spec["inputs"], records)
                            if spec["action"] == "memory-recall" and inputs["project"] != plan["project"]:
                                raise ValueError("Workflow memory recall is limited to its own project")
                            if spec["action"] == "agent-run":
                                agent_request = prepare_agent_request(inputs, permit, state, identifier, run_dir)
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
                        if agent_request is not None and state["agent_reservations"] >= permit["max_invocations"]:
                            record.update(status="failed", error="Workflow Agent invocation budget exhausted")
                            continue
                        relative = Path("steps") / str(step_number) / str(len(record["attempts"]) + 1)
                        attempt_dir = run_dir / relative
                        if attempt_dir.resolve() != attempt_dir:
                            record.update(status="failed", error="Workflow attempt path must stay inside its run directory")
                            continue
                        attempt = {"status": "running", "started_at": now(), "input_sha256": digest(inputs),
                                   "directory": relative.as_posix()}
                        if agent_request is not None:
                            state["agent_reservations"] += 1
                            order = agent_request["backend_order"]
                            backend = order[min(len(record["attempts"]), len(order) - 1)]
                            agent_request = {**agent_request, "backend": backend}
                            attempt.update(agent_reservation=state["agent_reservations"], backend=agent_request["backend"])
                        record["attempts"].append(attempt)
                        record["status"] = "running"
                        if interactive:
                            state["status"] = "running"
                        write_json(checkpoint, state)
                        deadline = min(state["deadline_unix"], current + spec["timeout"])
                        if memory_request is not None:
                            job = pool.submit(run_memory_capture, memory_request, attempt_dir, self.state_dir,
                                              deadline, cancel)
                        elif agent_request is None:
                            job = pool.submit(run_action, spec["action"], inputs, attempt_dir, run_dir,
                                              deadline, cancel, self.state_dir)
                        else:
                            job = pool.submit(run_agent_action, agent_request, permit, attempt_dir, run_dir, deadline, cancel)
                        active[job] = identifier, attempt_dir
                    if not active:
                        if changed:
                            continue
                        break
                    for future in wait(active, timeout=0.15 if interactive else None, return_when=FIRST_COMPLETED).done:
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
        if cancel.is_set() and statuses & {"pending", "waiting_approval", "interrupted"}:
            state["status"] = "interrupted"
        elif pause is not None and pause.is_set() and "pending" in statuses and "interrupted" not in statuses:
            state["status"] = "paused"
        else:
            state["status"] = next((status for status in ("interrupted", "waiting_approval", "failed") if status in statuses),
                                   "failed" if "blocked" in statuses else "succeeded")
        write_json(checkpoint, state)
