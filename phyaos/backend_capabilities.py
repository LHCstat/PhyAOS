"""Describe PhyAOS adapter support and filter operator-approved backends."""

from collections.abc import Iterable
from dataclasses import asdict, dataclass, replace
from typing import Literal

from .backends import ADAPTERS
from .runtime import PERMISSIONS


@dataclass(frozen=True)
class Evidence:
    kind: Literal["historical_live", "offline_fixture"]
    result: Literal["passed", "partial", "timed_out", "authentication_blocked"]
    source: str
    detail: str
    version: str | None = None
    platform: str | None = None


@dataclass(frozen=True)
class Capability:
    support: Literal["supported", "conditional", "unsupported"]
    permissions: tuple[str, ...]
    note: str
    evidence: tuple[Evidence, ...] = ()


_RUNTIME_HISTORY = "PROJECT_STATE.md, Runtime verification (2026-11-30)"
_MEMORY_HISTORY = "PROJECT_STATE.md, 04 Persistent Memory"
_SMOKE = {
    backend: Evidence("historical_live", "passed", _RUNTIME_HISTORY,
                      "Read-only examples/smoke.md in a committed worktree exited 0 with PHY-AOS-OK.",
                      version, "Windows")
    for backend, version in {"codex": "0.166.0", "claude": "2.1.314", "antigravity": "1.5.20"}.items()
}
_DOCUMENTATION = {
    "codex": ("https://learn.chatgpt.com/docs/developer-commands?surface=cli",),
    "claude": ("https://code.claude.com/docs/en/cli-reference",),
    "antigravity": ("https://antigravity.google/docs/cli/reference/", "https://antigravity.google/docs/cli/headless/"),
}
_READ_ONLY = ("read-only",)
_WRITABLE = ("workspace-write",)
_MODE_CAPABILITIES = {"read-only": "read_only", "workspace-write": "workspace_write"}
_COMMON = {
    "read_only": Capability("supported", _READ_ONLY, "A non-interactive task runs in the requested read-only mode."),
    "workspace_write": Capability("supported", _WRITABLE, "The adapter requests edits in a committed worktree."),
    "structured_output": Capability("supported", PERMISSIONS,
                                    "The adapter parses the provider's JSON event envelope into AgentReply."),
    "permission_control": Capability("supported", PERMISSIONS,
                                      "The adapter translates PhyAOS modes into explicit provider flags."),
    "timeout_cleanup": Capability("supported", PERMISSIONS,
                                  "Runtime bounds wall time and cleans up its Windows job or POSIX process group.", (
                                      Evidence("offline_fixture", "passed", "tests/test_runtime.py",
                                               "Local processes exercise timeouts and descendant cleanup in the shared Runtime."),
                                  )),
    "autoresearch": Capability("conditional", _WRITABLE,
                               "The backend drafts code. PhyAOS runs the independent evaluator in its configured executor."),
    "automatic_memory_handoff": Capability("unsupported", (),
                                            "The adapter accepts prompts. The memory CLI can export a manual handoff."),
    "tool_generation": Capability("conditional", _WRITABLE,
                                  "The backend drafts source. PhyAOS evaluates it in Docker and requires approval to publish.", (
                                      Evidence("offline_fixture", "passed", "tests/test_tool_factory.py",
                                               "A shared factory test replaces Runtime.run and produces an unpublished draft."),
                                  )),
    "tool_call": Capability("unsupported", (),
                            "Direct invocation uses PhyAOS Tool Factory and its Docker executor."),
    "scientific_workflow": Capability("conditional", _READ_ONLY,
                                      "A configured workflow can request a read-only proposal or review from the adapter."),
    "failure_resume": Capability("unsupported", (),
                                 "Runtime retry creates a fresh attempt at the original commit with the same backend."),
}

_OVERRIDES = {
    "codex": {
        "code_execution": Capability("conditional", PERMISSIONS,
                                     "Codex can run commands subject to its selected sandbox and host policy."),
        "permission_control": replace(_COMMON["permission_control"], note=(
            "Codex requests the selected sandbox and disables approval prompts. Host policy controls enforcement."
        )),
        "automatic_memory_handoff": replace(_COMMON["automatic_memory_handoff"], evidence=(
            Evidence("historical_live", "timed_out", _MEMORY_HISTORY, "The receiving Codex CLI timed out."),
            Evidence("historical_live", "partial", _MEMORY_HISTORY,
                     "A hosted Codex subagent read the handoff successfully through a separate entry point."),
        )),
    },
    "claude": {
        "code_execution": Capability("unsupported", (),
                                     "The adapter allows Read, Glob and Grep, with Edit and Write in writable mode."),
        "permission_control": replace(_COMMON["permission_control"], note=(
            "Claude uses plan or acceptEdits with an explicit built-in tool list. Restricted mode requires 2.1.248+."
        )),
        "workspace_write": replace(_COMMON["workspace_write"], evidence=(
            Evidence("historical_live", "passed", _RUNTIME_HISTORY,
                     "A later Claude run edited files in an isolated worktree."),
        )),
        "autoresearch": replace(_COMMON["autoresearch"], evidence=(
            Evidence("historical_live", "partial", "PROJECT_STATE.md, 02 AutoResearch",
                     "Claude drafted three candidates that were inspected and replayed in the local evaluator."),
        )),
        "automatic_memory_handoff": replace(_COMMON["automatic_memory_handoff"], evidence=(
            Evidence("historical_live", "partial", _MEMORY_HISTORY,
                     "Claude produced the source observations for a manually exported handoff."),
        )),
        "scientific_workflow": replace(_COMMON["scientific_workflow"], evidence=(
            Evidence("historical_live", "timed_out", "PROJECT_STATE.md, 09 Paper Reproduction",
                     "The local FHS computation finished. The optional native Claude review timed out."),
        )),
    },
    "antigravity": {
        "read_only": Capability("conditional", _READ_ONLY,
                                "The adapter selects plan mode and requests the terminal sandbox. Check host policy."),
        "workspace_write": Capability("conditional", _WRITABLE,
                                      "The adapter selects accept-edits and requests the terminal sandbox. Check host policy."),
        "code_execution": Capability("conditional", _WRITABLE,
                                     "The host must provide the terminal sandbox and allow the command in headless mode."),
        "permission_control": Capability("conditional", PERMISSIONS,
                                          "The CLI's sandbox flag depends on host sandbox support."),
        "automatic_memory_handoff": replace(_COMMON["automatic_memory_handoff"], evidence=(
            Evidence("historical_live", "authentication_blocked", _MEMORY_HISTORY,
                     "A later Antigravity handoff attempt required authentication."),
        )),
    },
}


CAPABILITY_NAMES = (*_COMMON.keys(), "code_execution")


def _profile(backend: str) -> dict[str, Capability]:
    if backend not in ADAPTERS:
        raise ValueError(f"Unknown backend: {backend!r}")
    profile = _COMMON | _OVERRIDES[backend]
    smoke = _SMOKE[backend]
    profile["read_only"] = replace(profile["read_only"], evidence=(smoke,))
    profile["structured_output"] = replace(profile["structured_output"], evidence=(
        replace(smoke, detail="Runtime successfully parsed the native JSON result of the read-only smoke task."),
    ))
    return profile


def backend_report(backend: str | None = None) -> dict:
    """Return versioned adapter declarations and scoped evidence as plain data."""
    profiles = []
    for name in ADAPTERS if backend is None else (backend,):
        profile = _profile(name)
        profiles.append({
            "id": name,
            "executable": ADAPTERS[name].executable,
            "documentation": list(_DOCUMENTATION[name]),
            "capabilities": {
                key: {
                    "support": capability.support,
                    "permissions": list(capability.permissions),
                    "note": capability.note,
                    "evidence": [asdict(item) for item in capability.evidence],
                }
                for key, capability in profile.items()
            },
        })
    return {"schema_version": 1, "backends": profiles}


def backend_candidates(required: Iterable[str] = (), *, allowed: Iterable[str] | None = None,
                       permission: str = "read-only", allow_conditional: bool = False) -> tuple[str, ...]:
    """Filter the caller's ordered backend choices by adapter support and permission mode."""
    if type(allow_conditional) is not bool:
        raise ValueError("allow_conditional must be a boolean")
    if permission not in PERMISSIONS:
        raise ValueError(f"Unknown permission: {permission!r}")
    names = tuple(dict.fromkeys((_MODE_CAPABILITIES[permission], "permission_control", *required)))
    for name in names:
        if name not in CAPABILITY_NAMES:
            raise ValueError(f"Unknown backend capability: {name!r}")

    eligible = []
    supported = {"supported", "conditional"} if allow_conditional else {"supported"}
    for backend in dict.fromkeys(ADAPTERS if allowed is None else allowed):
        profile = _profile(backend)
        if all(profile[name].support in supported and permission in profile[name].permissions for name in names):
            eligible.append(backend)
    return tuple(eligible)
