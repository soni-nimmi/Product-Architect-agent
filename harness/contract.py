"""Shared run contract for durable, restartable agents (pre-Temporal)."""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal

AgentStatus = Literal["completed", "failed", "paused_billing", "in_progress"]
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
    user_message: str
    model: str | None = None
    max_turns: int = 40
    max_tokens: int = 8192
    resume: bool = False
    input_paths: list[str] = field(default_factory=list)
    meta: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "run_id": self.run_id,
            "workspace": str(self.workspace),
            "agent_id": self.agent_id,
            "user_message": self.user_message,
            "model": self.model,
            "max_turns": self.max_turns,
            "max_tokens": self.max_tokens,
            "resume": self.resume,
            "input_paths": list(self.input_paths),
            "meta": dict(self.meta),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> RunContext:
        return cls(
            run_id=str(data["run_id"]),
            workspace=Path(data["workspace"]),
            agent_id=str(data["agent_id"]),
            user_message=str(data.get("user_message") or ""),
            model=data.get("model"),
            max_turns=int(data.get("max_turns") or 40),
            max_tokens=int(data.get("max_tokens") or 8192),
            resume=bool(data.get("resume")),
            input_paths=list(data.get("input_paths") or []),
            meta=dict(data.get("meta") or {}),
        )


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
            "messages": messages_to_json(self.messages),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> AgentResult:
        calls_raw = data.get("tool_calls") or []
        calls: list[tuple[str, bool]] = []
        for item in calls_raw:
            if isinstance(item, (list, tuple)) and len(item) >= 2:
                calls.append((str(item[0]), bool(item[1])))
            elif isinstance(item, dict):
                calls.append((str(item.get("name") or ""), bool(item.get("is_error"))))
        return cls(
            agent_id=str(data["agent_id"]),
            status=data.get("status") or "failed",  # type: ignore[arg-type]
            stop_reason=str(data.get("stop_reason") or ""),
            turns=int(data.get("turns") or 0),
            final_text=str(data.get("final_text") or ""),
            error_class=data.get("error_class"),
            artifact_paths=list(data.get("artifact_paths") or []),
            tool_calls=calls,
            messages=list(data.get("messages") or []),
        )


def system_prompt_hash(system: str) -> str:
    return hashlib.sha256(system.encode("utf-8")).hexdigest()[:16]


def content_block_to_dict(block: Any) -> dict[str, Any]:
    if isinstance(block, dict):
        return dict(block)
    if hasattr(block, "model_dump"):
        try:
            return block.model_dump()
        except Exception:
            pass
    t = getattr(block, "type", None) or "unknown"
    if t == "text":
        return {"type": "text", "text": getattr(block, "text", "") or ""}
    if t == "tool_use":
        return {
            "type": "tool_use",
            "id": getattr(block, "id", ""),
            "name": getattr(block, "name", ""),
            "input": getattr(block, "input", None) or {},
        }
    if t == "tool_result":
        return {
            "type": "tool_result",
            "tool_use_id": getattr(block, "tool_use_id", ""),
            "content": getattr(block, "content", ""),
            "is_error": bool(getattr(block, "is_error", False)),
        }
    return {"type": str(t), "repr": repr(block)}


def content_to_json(content: Any) -> Any:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return [content_block_to_dict(b) for b in content]
    return content_block_to_dict(content)


def messages_to_json(messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for msg in messages:
        out.append({
            "role": msg.get("role", "user"),
            "content": content_to_json(msg.get("content")),
        })
    return out


_BILLING_RE = re.compile(
    r"\b(402|credit|balance|billing|payment required)\b",
    re.I,
)


def classify_exception(exc: BaseException) -> ErrorClass:
    """Map provider / transport errors to a stable error_class."""
    parts = [str(exc)]
    for attr in ("status_code", "body", "message"):
        val = getattr(exc, attr, None)
        if val is not None:
            parts.append(str(val))
    resp = getattr(exc, "response", None)
    if resp is not None:
        parts.append(str(getattr(resp, "status_code", "")))
        parts.append(str(getattr(resp, "text", "") or getattr(resp, "content", ""))[:500])
    blob = " : ".join(parts).lower()

    if "402" in blob or _BILLING_RE.search(blob):
        return "billing"
    if "rate limit" in blob or "too many requests" in blob or "429" in blob:
        return "rate_limit"
    if "timeout" in blob or "temporarily" in blob or "503" in blob or "502" in blob:
        return "transient"
    if "validation" in blob or "invalid" in blob:
        return "validation"
    return "unexpected"


def is_billing_error(exc: BaseException) -> bool:
    return classify_exception(exc) == "billing"
