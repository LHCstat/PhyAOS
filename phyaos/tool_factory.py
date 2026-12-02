"""Draft, independently test, and invoke versioned JSON tools."""

from functools import partial
from pathlib import Path
import stat
from threading import Event
from uuid import uuid4

from .autoresearch import json_digest
from .experiment_runner import DockerRunner, ExperimentError, run_program
from .runtime import Runtime, Task, git, git_commit_file, remaining_time, write_json
from .skill_evolution import end_time
from .tool_contract import json_equal, parse_cases, parse_manifest, validate_value
from .tool_registry import ToolRegistry


TOOL_FILE = "tool.py"
STUB = b'raise SystemExit("Implement this JSON tool")\n'
MAX_SOURCE_BYTES = 256 * 1024


def validate_source(source: bytes) -> None:
    if not isinstance(source, bytes) or not source or len(source) > MAX_SOURCE_BYTES:
        raise ValueError("Tool source must be nonempty and at most 256 KiB")
    try:
        compile(source.decode("utf-8-sig"), TOOL_FILE, "exec", dont_inherit=True)
    except (SyntaxError, UnicodeError, RecursionError) as error:
        raise ValueError(f"Tool source must be valid UTF-8 Python: {error}") from error


def read_candidate(path: Path) -> bytes:
    metadata = path.lstat()
    if not stat.S_ISREG(metadata.st_mode) or metadata.st_nlink != 1:
        raise ValueError("Candidate tool.py must be a regular nonlinked file")
    if metadata.st_size > MAX_SOURCE_BYTES:
        raise ValueError("Candidate tool.py exceeds 256 KiB")
    return path.read_bytes()


class ToolFactory:
    def __init__(self, state_dir: Path):
        self.state_dir = state_dir.resolve()
        self.directory = self.state_dir / "tool-factory"
        self.registry = ToolRegistry(self.directory)

    def stage(self, manifest, source: bytes):
        normalized = parse_manifest(manifest)
        validate_source(source)
        return self.registry.stage(normalized, source)

    def propose(self, manifest, need: str, backend: str, *, timeout=120):
        normalized = parse_manifest(manifest)
        if not isinstance(need, str) or not need.strip():
            raise ValueError("Tool need must be nonempty text")
        work = self.directory / "proposals" / uuid4().hex
        task = Task(
            f"{need.strip()}\n\nRead manifest.json. Implement only tool.py as a standalone Python script. "
            "Read one JSON value from stdin. Return one JSON value on stdout according to the frozen schemas. "
            "Use the Python standard library for local computation. Default execution supplies no host paths "
            "or network access. Keep stdout reserved for the result. The operator independently evaluates and "
            "approves releases after generation.\n",
            backend, work, "workspace-write", timeout,
        )
        work.mkdir(parents=True)
        git(work, "init", "-q", "--template=")
        write_json(work / "manifest.json", normalized)
        parent = git_commit_file(work, "manifest.json", (work / "manifest.json").read_bytes(),
                                 "Freeze tool JSON contract", parent=None)
        base = git_commit_file(work, TOOL_FILE, STUB, "Add empty tool candidate", parent=parent)
        result = Runtime(self.state_dir).run(task, base_commit=base)
        receipt = {"status": result.status, "agent_run_id": result.run_id, "error": result.error}
        if result.status != "succeeded":
            return receipt
        if not result.worktree:
            return {**receipt, "status": "invalid", "error": "The Agent did not return a candidate worktree"}
        try:
            source = read_candidate(Path(result.worktree) / TOOL_FILE)
            if source == STUB:
                return {**receipt, "status": "unchanged"}
            validate_source(source)
        except (OSError, ValueError) as error:
            return {**receipt, "status": "invalid", "error": str(error)}
        return self.registry.stage(normalized, source, origin="agent", agent_run_id=result.run_id)

    def evaluate(self, draft_id, cases, image, *, timeout=120):
        draft, source = self.registry.get_draft(draft_id)
        if draft["status"] == "published":
            raise ValueError("A published draft has frozen evaluation evidence")
        manifest = draft["manifest"]
        cases = parse_cases(cases, manifest)
        remaining = partial(remaining_time, timeout, end_time(timeout))
        runner = DockerRunner.resolve(image, remaining)
        logs = self.directory / "test-runs" / uuid4().hex
        logs.mkdir(parents=True)
        cancel = Event()
        checks = []
        for split in ("train", "holdout"):
            for index, case in enumerate(cases[split], 1):
                check = {"id": case["id"], "split": split, "passed": False, "error": None}
                try:
                    output, elapsed = run_program(
                        source, TOOL_FILE, case["input"], logs / f"{split}-{index}",
                        remaining, cancel, runner, unique_keys=True,
                    )
                    validate_value(manifest["output_schema"], output, "Tool output")
                    check.update(elapsed_seconds=elapsed, output_sha256=json_digest(output))
                    if not json_equal(output, case["expected"]):
                        raise ExperimentError("Output differs from the independent expected JSON value")
                    check["passed"] = True
                except (OSError, ValueError) as error:
                    check["error"] = str(error)
                checks.append(check)
        report = {
            "status": "qualified" if all(check["passed"] for check in checks) else "rejected",
            "source_sha256": draft["source_sha256"], "contract_sha256": draft["contract_sha256"],
            "image_id": runner.image_id, "cases_sha256": json_digest(cases),
            "checks": checks, "logs_directory": str(logs),
        }
        return self.registry.add_evaluation(draft_id, report)

    def publish(self, draft_id, evaluation_id, reviewer, permission):
        return self.registry.publish(draft_id, evaluation_id, reviewer, permission)

    def call(self, name, input, *, version=None, timeout=30, deadline=None, cancel=None, logs=None):
        return self._call(name, input, version=version, timeout=timeout, deadline=deadline, cancel=cancel, logs=logs)

    def _call(self, name, input, *, version, timeout, deadline, cancel, logs, verify_release=None):
        end = end_time(timeout)
        deadline = end if deadline is None else min(end, deadline)
        cancel = Event() if cancel is None else cancel

        def remaining():
            if cancel.is_set():
                raise KeyboardInterrupt
            return remaining_time(timeout, deadline)

        release, source = self.registry.get_tool(name, version)
        if verify_release is not None:
            verify_release(release)
        manifest = release["manifest"]
        validate_value(manifest["input_schema"], input, "Tool input")
        image_id = release["evaluation"]["image_id"]
        remaining()
        runner = DockerRunner.resolve(image_id, remaining)
        if runner.image_id != image_id:
            raise ExperimentError("The approved evaluation image is unavailable")
        if logs is None:
            logs = self.directory / "calls" / uuid4().hex
        output, elapsed = run_program(source, TOOL_FILE, input, logs, remaining, cancel, runner, unique_keys=True)
        validate_value(manifest["output_schema"], output, "Tool output")
        return {"status": "completed", "name": name, "version": release["version"],
                "image_id": image_id, "output": output, "elapsed_seconds": elapsed,
                "logs_directory": str(logs)}

    def list_tools(self, query=None):
        return self.registry.list_tools(query)
