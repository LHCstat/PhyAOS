"""Translate the supported provider CLIs to one reply format."""

from collections.abc import Iterable, Iterator
from dataclasses import dataclass
import json
import math
from typing import Any


@dataclass(frozen=True)
class AgentReply:
    response: str
    session_id: str | None
    usage: dict[str, Any] | None


def finite_float(value: str) -> float:
    parsed = float(value)
    if not math.isfinite(parsed):
        raise ValueError("Backend emitted a nonfinite number")
    return parsed


def events(lines: Iterable[str]) -> Iterator[dict]:
    for line in lines:
        if not line.strip():
            continue
        try:
            value = json.loads(line, parse_float=finite_float, parse_constant=finite_float)
        except (ValueError, RecursionError) as error:
            raise ValueError("Backend emitted invalid JSON") from error
        if not isinstance(value, dict):
            raise ValueError("Backend event must be a JSON object")
        yield value


def reply(response, session_id, usage):
    if not isinstance(response, str) or not response.strip():
        raise ValueError("Backend returned no final message")
    return AgentReply(
        response,
        session_id if isinstance(session_id, str) else None,
        usage if isinstance(usage, dict) else None,
    )


class Codex:
    executable = "codex"

    def arguments(self, permission: str) -> list[str]:
        return [
            "-c", "approval_policy=never", "exec", "--json", "--color", "never",
            "--sandbox", permission, "--ignore-user-config", "--ephemeral", "-",
        ]

    def input(self, prompt: str) -> str:
        return prompt

    def parse(self, lines: Iterable[str]) -> AgentReply:
        session_id = response = usage = None
        completed = False
        for event in events(lines):
            kind = event.get("type")
            if kind == "thread.started":
                session_id = event.get("thread_id")
            elif kind == "item.completed":
                item = event.get("item")
                if isinstance(item, dict) and item.get("type") == "agent_message":
                    response = item.get("text")
            elif kind == "turn.completed":
                usage = event.get("usage")
                completed = True
            elif kind == "turn.failed":
                raise ValueError("Codex reported a failed turn")
        if not completed:
            raise ValueError("Codex did not emit turn.completed")
        return reply(response, session_id, usage)


class Claude:
    executable = "claude"

    def arguments(self, permission: str) -> list[str]:
        writable = permission == "workspace-write"
        return [
            "-p", "--output-format", "json", "--restricted", "--strict-mcp-config",
            "--permission-mode", "acceptEdits" if writable else "plan",
            "--tools", "Read,Glob,Grep,Edit,Write" if writable else "Read,Glob,Grep",
            "--max-turns", "12",
        ]

    def input(self, prompt: str) -> str:
        return prompt

    def parse(self, lines: Iterable[str]) -> AgentReply:
        final = None
        for event in events(lines):
            if event.get("type") == "result":
                final = event
        if not final or final.get("subtype") != "success" or final.get("is_error"):
            raise ValueError("Claude Code did not report a successful result")
        return reply(final.get("result"), final.get("session_id"), final.get("usage"))


class Antigravity:
    executable = "agy"

    def arguments(self, permission: str) -> list[str]:
        return [
            "--input-format", "stream-json", "--output-format", "stream-json",
            "--mode", "plan" if permission == "read-only" else "accept-edits",
            "--sandbox", "--disable-slash-commands",
        ]

    def input(self, prompt: str) -> str:
        return json.dumps({"event": "user", "message": {"content": prompt}}) + "\n"

    def parse(self, lines: Iterable[str]) -> AgentReply:
        final = None
        for event in events(lines):
            if event.get("event") == "result":
                final = event.get("result")
        if (
            not isinstance(final, dict)
            or final.get("status") != "SUCCESS"
            or final.get("finished_reason") in ("error", "interrupted", "print_timeout")
        ):
            raise ValueError("Antigravity did not report a successful result")
        return reply(final.get("response"), final.get("conversation_id"), final.get("usage"))


ADAPTERS = {"codex": Codex(), "claude": Claude(), "antigravity": Antigravity()}
