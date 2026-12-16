"""Shared run contract for durable, restartable agents (pre-Temporal)."""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal

AgentStatus = Literal["completed", "failed", "paused_billing"]
ErrorClass = Literal[
    "billing",
    "rate_limit",
    "transient",
    "tool_error",
    "validation",
    "max_turns",
    "refusal",
    "unexpected",
]


@dataclass
class RunContext:
    """Inputs shared by every agent runner."""

    run_id: str
    workspace: Path
    agent_id: str
    user_message: str = ""
    model: str | None = None
    max_turns: int = 40
    max_tokens: int = 8192
    resume: bool = False
    # Extra paths the agent should read (specs, PRDs, handoffs).
    input_paths: list[str] = field(default_factory=list)
    # Extra metadata (routing hints, etc.).
    meta: dict[str, Any] = field(default_factory=dict)

    def runs_dir(self) -> Path:
        return self.workspace / "live" / "runs" / self.run_id


@dataclass
class AgentResult:
    """Serializable outcome of one agent runner."""

    agent_id: str
    status: AgentStatus
    stop_reason: str
    turns: int
    final_text: str = ""
    error_class: ErrorClass | None = None
    artifact_paths: list[str] = field(default_factory=list)
    tool_calls: list[tuple[str, bool]] = field(default_factory=list)
    messages: list[dict[str, Any]] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "agent_id": self.agent_id,
            "status": self.status,
            "stop_reason": self.stop_reason,
            "turns": self.turns,
            "final_text": self.final_text,
            "error_class": self.error_class,
            "artifact_paths": list(self.artifact_paths),
            "tool_calls": [{"name": n, "is_error": e} for n, e in self.tool_calls],
        }


def system_prompt_hash(system: str) -> str:
    return hashlib.sha256(system.encode("utf-8")).hexdigest()[:16]


def content_block_to_dict(block: Any) -> dict[str, Any]:
    if isinstance(block, dict):
        return dict(block)
    kind = getattr(block, "type", None) or (block.get("type") if hasattr(block, "get") else None)
    if kind == "text":
        return {"type": "text", "text": getattr(block, "text", "") or ""}
    if kind == "tool_use":
        return {
            "type": "tool_use",
            "id": getattr(block, "id", None),
            "name": getattr(block, "name", None),
            "input": getattr(block, "input", None) or {},
        }
    # Best-effort for unknown SDK blocks.
    data: dict[str, Any] = {"type": kind or "unknown"}
    for attr in ("text", "id", "name", "input", "content"):
        if hasattr(block, attr):
            data[attr] = getattr(block, attr)
    return data


def content_to_json(content: Any) -> Any:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return [content_block_to_dict(b) for b in content]
    return content


def messages_to_json(messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for msg in messages:
        out.append({
            "role": msg.get("role"),
            "content": content_to_json(msg.get("content")),
        })
    return out


def classify_exception(exc: BaseException) -> ErrorClass:
    """Map provider / transport errors to a stable error_class."""
    text = f"{type(exc).__name__}: {exc}".lower()
    status = getattr(exc, "status_code", None)
    if status is None:
        body = getattr(exc, "body", None) or getattr(exc, "response", None)
        status = getattr(body, "status_code", None)

    if status == 402 or "402" in text or "credit" in text or "balance" in text or "billing" in text:
        return "billing"
    if status == 429 or "rate limit" in text or "rate_limit" in text or "too many requests" in text:
        return "rate_limit"
    if status in (408, 500, 502, 503, 504) or "timeout" in text or "temporarily" in text:
        return "transient"
    if "validation" in text or isinstance(exc, (ValueError, TypeError)):
        return "validation"
    return "unexpected"


_BILLING_RE = re.compile(r"\b(402|credit|balance|billing|payment required)\b", re.I)


def is_billing_error(exc: BaseException) -> bool:
    return classify_exception(exc) == "billing" or bool(_BILLING_RE.search(str(exc)))
