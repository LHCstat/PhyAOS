"""Run a provider CLI in a Git worktree and persist a local attempt."""

from contextlib import contextmanager
from dataclasses import asdict, dataclass, replace
from datetime import UTC, datetime
import json
import math
import os
from pathlib import Path
import re
import shutil
import signal
import subprocess
import sys
from tempfile import TemporaryDirectory
from threading import Event, Lock, Thread
from time import monotonic, sleep
from typing import Any
from uuid import uuid4

from .backends import ADAPTERS


SCHEMA_VERSION = 1
PERMISSIONS = ("read-only", "workspace-write")
MAX_TIMEOUT_SECONDS = 86400
GIT_LOCAL_VARIABLES = {
    "GIT_ALTERNATE_OBJECT_DIRECTORIES", "GIT_COMMON_DIR", "GIT_CONFIG", "GIT_CONFIG_COUNT",
    "GIT_CONFIG_PARAMETERS", "GIT_DIR", "GIT_GRAFT_FILE", "GIT_IMPLICIT_WORK_TREE",
    "GIT_INDEX_FILE", "GIT_INTERNAL_SUPER_PREFIX", "GIT_NAMESPACE", "GIT_OBJECT_DIRECTORY",
    "GIT_PREFIX", "GIT_REPLACE_REF_BASE", "GIT_SHALLOW_FILE", "GIT_WORK_TREE",
}


def now() -> str:
    return datetime.now(UTC).isoformat()


@dataclass(frozen=True)
class Task:
    prompt: str
    backend: str
    repo: Path
    permission: str = "read-only"
    timeout_seconds: float = 120

    def __post_init__(self):
        if not self.prompt.strip():
            raise ValueError("Task must contain a nonempty prompt")
        if self.backend not in ADAPTERS:
            raise ValueError("Unknown backend")
        if self.permission not in PERMISSIONS:
            raise ValueError("Unknown permission mode")
        if not math.isfinite(self.timeout_seconds) or not 0 < self.timeout_seconds <= MAX_TIMEOUT_SECONDS:
            raise ValueError(f"Timeout must be between 0 and {MAX_TIMEOUT_SECONDS} seconds (exclusive of 0)")


@dataclass(frozen=True)
class Result:
    schema_version: int
    run_id: str
    backend: str
    status: str
    started_at: str
    finished_at: str | None = None
    base_commit: str | None = None
    worktree: str | None = None
    previous_run_id: str | None = None
    response: str | None = None
    session_id: str | None = None
    usage: dict[str, Any] | None = None
    exit_code: int | None = None
    error: str | None = None


def write_json(path: Path, payload: dict, *, max_bytes: int | None = None) -> None:
    temporary = path.with_name(f".{path.name}.{uuid4().hex}.tmp")
    try:
        content = json.dumps(payload, ensure_ascii=True, allow_nan=False, indent=2) + "\n"
        if max_bytes is None:
            temporary.write_text(content, encoding="utf-8")
        else:
            raw = content.encode("utf-8")
            if len(raw) > max_bytes:
                raise ValueError("JSON record exceeds its write byte limit")
            temporary.write_bytes(raw)
        # Windows readers can briefly hold a handle that blocks atomic replacement.
        for delay in (0.01, 0.02, 0.04, 0.08, 0.16):
            try:
                temporary.replace(path)
                return
            except PermissionError as error:
                if getattr(error, "winerror", None) not in (5, 32, 33):
                    raise
                sleep(delay)
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)


def clean_git_environment() -> dict[str, str]:
    env = {key: value for key, value in os.environ.items() if key.upper() not in GIT_LOCAL_VARIABLES}
    env["GIT_NO_REPLACE_OBJECTS"] = "1"
    return env


def remaining_time(limit: float, deadline: float | None) -> float:
    if deadline is None:
        return limit
    remaining = min(limit, deadline - monotonic())
    if remaining <= 0:
        raise TimeoutError("Wall-clock budget exhausted")
    return remaining


def git_bytes(repo: Path, *arguments: str, deadline: float | None = None) -> bytes:
    executable = find_on_path("git")
    if executable is None:
        raise ValueError("git was not found on PATH")
    options = ["-c", "core.longpaths=true"] if os.name == "nt" else []
    result = subprocess.run(
        [executable, *options, "-C", str(repo), *arguments],
        capture_output=True, timeout=remaining_time(30, deadline), env=clean_git_environment(),
    )
    if result.returncode:
        raise ValueError(result.stderr.decode("utf-8", errors="replace").strip() or "Git command failed")
    return result.stdout


def git(repo: Path, *arguments: str, deadline: float | None = None) -> str:
    return git_bytes(repo, *arguments, deadline=deadline).decode("utf-8", errors="replace").rstrip("\r\n")


def git_commit_file(repo: Path, filename: str, source: bytes, label: str, *, parent: str | None,
                    deadline: float | None = None) -> str:
    (repo / filename).write_bytes(source)
    blob_id = git(repo, "hash-object", "-w", "--no-filters", "--", filename, deadline=deadline)
    git(repo, "update-index", "--add", "--cacheinfo", f"100644,{blob_id},{filename}", deadline=deadline)
    tree = git(repo, "write-tree", deadline=deadline)
    parents = [] if parent is None else ["-p", parent]
    commit = git(repo, "-c", "user.name=PhyAOS", "-c", "user.email=phyaos@example.invalid",
                 "-c", "commit.gpgsign=false", "commit-tree", tree, *parents, "-m", label,
                 deadline=deadline)
    try:
        git(repo, "-c", f"core.hooksPath={repo / 'disabled-hooks'}", "update-ref", "-m", label,
            "HEAD", commit, parent or "0" * len(commit), deadline=deadline)
    except subprocess.TimeoutExpired:
        if git(repo, "rev-parse", "--verify", "HEAD", deadline=monotonic() + 5) != commit:
            raise
    return commit


def find_on_path(executable: str) -> str | None:
    extensions = os.environ.get("PATHEXT", ".COM;.EXE;.BAT;.CMD").split(";") if os.name == "nt" else ()
    for directory in os.get_exec_path():
        if os.path.isabs(directory):
            path = os.path.join(directory, executable)
            candidate = shutil.which(path)
            if candidate:
                return candidate
            # Python 3.11 skips PATHEXT for paths with a directory component.
            for extension in extensions:
                if extension and (candidate := shutil.which(path + extension)):
                    return candidate
    return None


def resolve_command(executable: str, arguments: list[str]) -> list[str] | None:
    path = find_on_path(executable)
    if not path:
        return None
    # npm .cmd shims on Windows receive fixed adapter flags only. Prompts use stdin.
    return [str(Path(path).absolute()), *arguments]


@contextmanager
def child_process(command, run_dir, **options):
    if os.name == "nt":
        from ._windows_job import WindowsJob

        with TemporaryDirectory(dir=run_dir) as directory, WindowsJob() as job:
            gate = Path(directory) / "start"
            launcher = [sys.executable, str(Path(__file__).with_name("_windows_job.py")), str(gate)]
            process = subprocess.Popen(
                [*launcher, *command], creationflags=subprocess.CREATE_NEW_PROCESS_GROUP, **options
            )
            try:
                job.assign(process.pid)
                gate.touch(exist_ok=False)
                yield process
            finally:
                job.close()
                if process.poll() is None:
                    process.kill()
                process.wait(timeout=5)
        return

    process = subprocess.Popen(command, start_new_session=True, **options)
    try:
        yield process
    finally:
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        process.wait(timeout=5)


def send_prompt(fd: int, data: bytes) -> None:
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(data)
    except BrokenPipeError:
        # Some CLI errors exit before consuming the prompt. Read the exit status.
        pass


class OutputLimitExceeded(OSError):
    """A process exceeded its captured output limit."""


def drain_output(fd: int, sink, limit: int, exceeded: Event) -> None:
    with os.fdopen(fd, "rb") as stream:
        while chunk := stream.read1(65536):
            sink.write(chunk[:limit])
            if len(chunk) > limit:
                exceeded.set()
                return
            limit -= len(chunk)


@contextmanager
def capture_output(sink, limit: int | None, exceeded: Event | None):
    if limit is None:
        yield sink
        return
    read_fd, write_fd = os.pipe()
    reader = Thread(target=drain_output, args=(read_fd, sink, limit, exceeded), daemon=True)
    try:
        with os.fdopen(write_fd, "wb") as pipe:
            reader.start()
            yield pipe
    finally:
        if reader.ident is not None:
            reader.join()
        else:
            os.close(read_fd)


def wait_for_process(process, timeout: float, cancel: Event | None, exceeded: Event | None) -> int:
    if cancel is None and exceeded is None:
        return process.wait(timeout=timeout)
    deadline = monotonic() + timeout
    while True:
        if cancel is not None and cancel.is_set():
            raise KeyboardInterrupt
        if exceeded is not None and exceeded.is_set():
            raise OutputLimitExceeded("Process exceeded its output limit")
        remaining = deadline - monotonic()
        if remaining <= 0:
            raise subprocess.TimeoutExpired(process.args, timeout)
        try:
            return process.wait(timeout=min(0.2, remaining))
        except subprocess.TimeoutExpired:
            continue


def execute(command: list[str], prompt: str, cwd: Path, run_dir: Path, timeout: float,
            *, cancel: Event | None = None, output_limit: int | None = None) -> int:
    if cancel is not None and cancel.is_set():
        raise KeyboardInterrupt
    env = clean_git_environment()
    for key in ("CLAUDECODE", "CLAUDE_CODE_ENTRYPOINT"):
        env.pop(key, None)
    data = prompt.encode("utf-8")
    exceeded = Event() if output_limit is not None else None
    with (run_dir / "stdout.log").open("wb") as out, (run_dir / "stderr.log").open("wb") as err:
        with capture_output(out, output_limit, exceeded) as output, capture_output(
            err, output_limit, exceeded
        ) as errors:
            read_fd, write_fd = os.pipe()
            writer = None
            try:
                with os.fdopen(read_fd, "rb") as incoming:
                    with child_process(command, run_dir, cwd=cwd, env=env, stdin=incoming,
                                       stdout=output, stderr=errors) as process:
                        # Codex requires a pipe. A full pipe must not extend the deadline.
                        writer = Thread(target=send_prompt, args=(write_fd, data), daemon=True)
                        writer.start()
                        status = wait_for_process(process, timeout, cancel, exceeded)
            finally:
                if writer is not None and writer.ident is not None:
                    writer.join(timeout=0.5)
                else:
                    os.close(write_fd)
        if exceeded is not None and exceeded.is_set():
            raise OutputLimitExceeded("Process exceeded its output limit")
        return status


class Runtime:
    def __init__(self, state_dir: Path):
        self.state_dir = state_dir.resolve()
        self._worktree_lock = Lock()

    def _directory(self, run_id: str) -> Path:
        if not re.fullmatch("[0-9a-f]{32}", run_id):
            raise ValueError("Invalid run ID")
        return self.state_dir / run_id

    def result(self, run_id: str) -> Result:
        path = self._directory(run_id) / "result.json"
        data = json.loads(path.read_text(encoding="utf-8"))
        if data.get("schema_version") != SCHEMA_VERSION:
            raise ValueError("Unsupported result schema version")
        if data.get("run_id") != run_id:
            raise ValueError("Run ID in result does not match its directory")
        return Result(**data)

    def retry(self, run_id: str, timeout_seconds: float | None = None, *, allow_incomplete=False) -> Result:
        previous = self.result(run_id)
        if previous.status == "succeeded":
            raise ValueError("A successful attempt cannot be retried")
        if previous.status == "running" and not allow_incomplete:
            raise ValueError("Attempt may still be active; confirm it has stopped before retrying")
        if previous.base_commit is None:
            raise ValueError("Attempt has no recorded Git baseline; start a new run")
        path = self._directory(run_id) / "task.json"
        data = json.loads(path.read_text(encoding="utf-8"))
        if data.pop("schema_version", None) != SCHEMA_VERSION:
            raise ValueError("Unsupported task schema version")
        data["repo"] = Path(data["repo"])
        if timeout_seconds is not None:
            data["timeout_seconds"] = timeout_seconds
        return self.run(Task(**data), base_commit=previous.base_commit, previous_run_id=run_id)

    def run(self, task: Task, *, base_commit: str | None = None,
            previous_run_id: str | None = None, deadline: float | None = None,
            cancel: Event | None = None) -> Result:
        task = replace(task, repo=task.repo.resolve(strict=True))
        repo = Path(git(task.repo, "rev-parse", "--show-toplevel", deadline=deadline))
        commit = git(repo, "rev-parse", "--verify", "--end-of-options",
                     f"{base_commit or 'HEAD'}^{{commit}}", deadline=deadline)
        run_id = uuid4().hex
        run_dir = self._directory(run_id)
        run_dir.mkdir(mode=0o700, parents=True)
        task = replace(task, repo=repo)
        write_json(run_dir / "task.json", dict(asdict(task), repo=str(repo), schema_version=SCHEMA_VERSION))
        result_path = run_dir / "result.json"
        result = Result(SCHEMA_VERSION, run_id, task.backend, "running", now(),
                        base_commit=commit, previous_run_id=previous_run_id)
        write_json(result_path, asdict(result))

        adapter = ADAPTERS[task.backend]
        try:
            command = resolve_command(adapter.executable, adapter.arguments(task.permission))
            if command is None:
                result = replace(result, status="unavailable", error=f"{adapter.executable} was not found on PATH")
            else:
                worktree = run_dir / "worktree"
                with self._worktree_lock:
                    if cancel is not None and cancel.is_set():
                        raise KeyboardInterrupt
                    git(repo, "-c", f"core.hooksPath={run_dir / 'disabled-hooks'}",
                        "worktree", "add", "--detach", str(worktree), commit, deadline=deadline)
                result = replace(result, worktree=str(worktree))
                write_json(result_path, asdict(result))
                timeout = remaining_time(task.timeout_seconds, deadline)
                exit_code = execute(command, adapter.input(task.prompt), worktree, run_dir, timeout,
                                    cancel=cancel)
                result = replace(result, exit_code=exit_code)
                if exit_code:
                    result = replace(result, status="failed", error=f"Backend exited with code {exit_code}")
                else:
                    with (run_dir / "stdout.log").open(encoding="utf-8-sig") as output:
                        agent_reply = adapter.parse(output)
                    result = replace(result, status="succeeded", **asdict(agent_reply))
        except subprocess.TimeoutExpired:
            error = f"Backend exceeded {timeout:g} seconds" if result.worktree else "Git setup timed out"
            result = replace(result, status="timed_out", error=error)
        except TimeoutError as error:
            result = replace(result, status="timed_out", error=str(error))
        except KeyboardInterrupt:
            result = replace(result, status="interrupted", error="Interrupted by the operator")
        except (OSError, ValueError) as error:
            result = replace(result, status="failed", error=str(error))
        result = replace(result, finished_at=now())
        write_json(result_path, asdict(result))
        return result
