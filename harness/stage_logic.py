"""Shared stage-machine helpers used by in-process pipeline and Temporal workflow activities."""

from __future__ import annotations

import re
from pathlib import Path

from harness.runners import RUNNERS

KNOWN_FOLLOW_ON = (
    "product-architect-designer",
    "data-modeling",
    "backend",
    "frontend",
    "coder",
    "qa",
)


def wants_code(text: str) -> bool:
    t = text.lower()
    if re.search(r"\b(do not|don't|dont|no need to)\b.{0,40}\b(code|implement|build)\b", t):
        return False
    keys = (
        "build", "implement", "write code", "write a function", "create a function",
        "python", "function", "api", "endpoint", "script", "write tests",
        "hello", "greet",
    )
    return any(k in t for k in keys)


def agents_from_plan(workspace: Path | str) -> list[str]:
    plan_path = Path(workspace) / "live" / "plan.md"
    if not plan_path.is_file():
        return []
    text = plan_path.read_text(encoding="utf-8").lower()
    found: list[str] = []
    aliases = {
        "product-architect-designer": (
            "product-architect-designer", "product architect", "architect",
        ),
        "data-modeling": ("data-modeling", "data modeling", "schema"),
        "backend": ("backend",),
        "frontend": ("frontend",),
        "coder": ("coder", "implement", "code"),
        "qa": ("qa", "quality"),
    }
    for agent_id, keys in aliases.items():
        if any(k in text for k in keys) and agent_id not in found:
            found.append(agent_id)
    return found


def default_follow_on(user_message: str) -> list[str]:
    if wants_code(user_message):
        return ["product-architect-designer", "coder"]
    return []


def resolve_follow_on(workspace: Path | str, user_message: str, completed: list[str]) -> list[str]:
    """Agents to run after orchestrator, excluding already completed."""
    follow = agents_from_plan(workspace) or default_follow_on(user_message)
    out: list[str] = []
    for nxt in follow:
        if nxt not in completed and nxt not in out and nxt in RUNNERS:
            out.append(nxt)
    return out
