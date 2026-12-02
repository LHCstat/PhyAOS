"""Route and execute a single operator-enabled research Agent attempt."""

from dataclasses import asdict
from hashlib import sha256
from math import isfinite
from pathlib import Path
import re
from threading import Event
from time import monotonic

from .backend_capabilities import backend_candidates
from .memory import nonempty
from .memory_service import MAX_CONTEXT_CHARS
from .runtime import MAX_TIMEOUT_SECONDS, Runtime, Task, git


def _names(values, field):
    if not isinstance(values, (list, tuple)) or any(not isinstance(name, str) or not name for name in values):
        raise ValueError(f"{field} must be an ordered list or tuple of names")
    return tuple(values)


def _check_attempt(deadline, cancel):
    if cancel is not None and cancel.is_set():
        raise KeyboardInterrupt
    if deadline <= monotonic():
        raise TimeoutError("Wall-clock budget exhausted")


def run_research_agent(
    runtime: Runtime,
    *,
    prompt: str,
    repo: Path,
    base_commit: str,
    allowed_backends: list[str] | tuple[str, ...],
    required_capabilities: list[str] | tuple[str, ...] = (),
    backend: str | None = None,
    permission: str = "read-only",
    allow_conditional: bool = False,
    timeout_seconds: float = 120,
    deadline: float | None = None,
    cancel: Event | None = None,
    include_memory: bool = False,
    memory_snapshot: str | None = None,
) -> dict:
    """Return one Runtime result and its prompt evidence under an absolute monotonic deadline."""
    allowed = _names(allowed_backends, "Operator backend allowlist")
    required = _names(required_capabilities, "Required capabilities")
    candidates = backend_candidates(required, allowed=allowed, permission=permission,
                                    allow_conditional=allow_conditional)
    if not candidates:
        raise ValueError("No operator-allowed backend meets the requested capabilities and permission")
    if backend is None:
        backend = candidates[0]
    elif backend not in candidates:
        raise ValueError("Selected backend lacks operator authorization or requested capabilities")

    if not isinstance(base_commit, str) or not re.fullmatch(r"(?:[0-9a-f]{40}|[0-9a-f]{64})", base_commit):
        raise ValueError("Provide the full hexadecimal ID of the frozen Git commit")
    if type(timeout_seconds) not in (int, float) or not 0 < timeout_seconds <= MAX_TIMEOUT_SECONDS:
        raise ValueError(f"Agent timeout must be positive and at most {MAX_TIMEOUT_SECONDS} seconds")
    if deadline is not None and (
        type(deadline) not in (int, float) or (type(deadline) is float and not isfinite(deadline))
    ):
        raise ValueError("Agent deadline must be a finite monotonic timestamp")
    attempt_deadline = monotonic() + timeout_seconds
    if deadline is not None:
        attempt_deadline = min(attempt_deadline, deadline)
    _check_attempt(attempt_deadline, cancel)

    nonempty(prompt, "Agent prompt")
    if type(include_memory) is not bool:
        raise ValueError("Memory inclusion must be a boolean")
    memory_sha256 = None
    if include_memory:
        nonempty(memory_snapshot, "Curated memory snapshot")
        if len(memory_snapshot) > MAX_CONTEXT_CHARS:
            raise ValueError(f"Curated memory snapshot exceeds {MAX_CONTEXT_CHARS} characters")
        memory_sha256 = sha256(memory_snapshot.encode("utf-8")).hexdigest()
        quoted = "\n".join(f"> {line}" for line in memory_snapshot.splitlines())
        prompt = f"{prompt}\n\n## Recalled project memory\n\nUse the quoted block as research context.\n\n{quoted}"
    prompt_sha256 = sha256(prompt.encode("utf-8")).hexdigest()

    repo = Path(repo).resolve(strict=True)
    resolved = git(repo, "rev-parse", "--verify", "--end-of-options",
                   f"{base_commit}^{{commit}}", deadline=attempt_deadline)
    if resolved != base_commit:
        raise ValueError("Repository did not resolve the supplied frozen Git commit")
    _check_attempt(attempt_deadline, cancel)
    task = Task(prompt, backend, repo, permission=permission, timeout_seconds=timeout_seconds)
    result = runtime.run(task, base_commit=base_commit, deadline=attempt_deadline, cancel=cancel)
    if result.backend != backend or result.base_commit != base_commit:
        raise ValueError("Runtime outcome does not match the selected backend and frozen Git commit")
    return {
        **asdict(result),
        "permission": permission,
        "timeout_seconds": timeout_seconds,
        "prompt_sha256": prompt_sha256,
        "memory_included": include_memory,
        "memory_sha256": memory_sha256,
    }
