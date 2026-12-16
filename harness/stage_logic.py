"""Shared stage-machine helpers used by in-process pipeline and Temporal workflow activities."""

from __future__ import annotations

import re
from pathlib import Path

from harness.runners import RUNNERS
from harness.stage_table import CANONICAL_ORDER, group_stages  # noqa: F401

# Canonical run order after the orchestrator's route step:
# PRD agents first (each writes one PRD), then the reconcile step, then the coder.
PRD_AGENTS = (
    "product-architect-designer",
    "web-fetching",
    "data-modeling",
    "backend",
    "frontend",
    "qa",
    "refactoring",
)
RECONCILER = "reconciler"
CODER = "coder"
KNOWN_FOLLOW_ON = (*PRD_AGENTS, RECONCILER, CODER)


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
        "web-fetching": ("web-fetching", "web fetching", "web_fetching"),
        "data-modeling": ("data-modeling", "data modeling", "schema"),
        "backend": ("backend",),
        "frontend": ("frontend",),
        "qa": ("qa", "quality"),
        "refactoring": ("refactoring", "refactor"),
        "coder": ("coder", "implement", "code"),
    }
    for agent_id, keys in aliases.items():
        if any(k in text for k in keys) and agent_id not in found:
            found.append(agent_id)
    return found


def with_reconcile(agents: list[str]) -> list[str]:
    """Order agents canonically and run the reconciler before the coder.

    The reconciler (orchestrator, mode reconcile) only runs when there are two
    or more PRDs to merge, and only when a coder follows.
    """
    wanted = set(agents)
    ordered = [a for a in CANONICAL_ORDER if a in wanted and a in PRD_AGENTS]
    if CODER in wanted:
        if len(ordered) >= 2:
            ordered.append(RECONCILER)
        ordered.append(CODER)
    return ordered


def default_follow_on(user_message: str) -> list[str]:
    if wants_code(user_message):
        return ["product-architect-designer", CODER]
    return []


def resolve_follow_on(workspace: Path | str, user_message: str, completed: list[str]) -> list[str]:
    """Agents to run after orchestrator, excluding already completed."""
    follow = with_reconcile(agents_from_plan(workspace) or default_follow_on(user_message))
    out: list[str] = []
    for nxt in follow:
        if nxt not in completed and nxt not in out and nxt in RUNNERS:
            out.append(nxt)
    return out
