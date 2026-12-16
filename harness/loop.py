"""Minimal agent loop: plan -> act (tools) -> observe -> repeat.

Supports turn checkpoints and resume after billing / process crashes.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable

from agent_tools import Tool

from .checkpoints import CheckpointStore
from .contract import (
    AgentResult,
    classify_exception,
    messages_to_json,
    system_prompt_hash,
)


@dataclass
class RunResult:
    final_text: str
    stop_reason: str  # end_turn | max_turns | max_tokens | refusal | paused_billing | unexpected:<reason>
    turns: int
    tool_calls: list[tuple[str, bool]] = field(default_factory=list)
    messages: list[dict[str, Any]] = field(default_factory=list)
    status: str = "completed"  # completed | failed | paused_billing
    error_class: str | None = None

    def to_agent_result(self, agent_id: str, artifact_paths: list[str] | None = None) -> AgentResult:
        status = self.status
        if status == "completed" and self.stop_reason not in ("end_turn",):
            if self.stop_reason == "paused_billing":
                status = "paused_billing"
            elif self.stop_reason in ("max_turns", "max_tokens", "refusal") or self.stop_reason.startswith(
                "unexpected:"
            ):
                status = "failed"
        return AgentResult(
            agent_id=agent_id,
            status=status,  # type: ignore[arg-type]
            stop_reason=self.stop_reason,
            turns=self.turns,
            final_text=self.final_text,
            error_class=self.error_class,  # type: ignore[arg-type]
            artifact_paths=list(artifact_paths or []),
            tool_calls=list(self.tool_calls),
            messages=messages_to_json(self.messages),
        )


def _get(obj: Any, name: str, default: Any = None) -> Any:
    return obj.get(name, default) if isinstance(obj, dict) else getattr(obj, name, default)


def _text_of(content: list[Any]) -> str:
    return "".join(_get(b, "text", "") or "" for b in content if _get(b, "type") == "text").strip()


def _clip(text: str, limit: int = 1200) -> str:
    text = text or ""
    if len(text) <= limit:
        return text
    return text[:limit] + f"…[+{len(text) - limit} chars]"


def run_agent(
    *,
    client: Any,
    model: str,
    system: str,
    tools: list[Tool],
    user_message: str,
    max_turns: int = 40,
    max_tokens: int = 8192,
    on_event: Callable[[dict[str, Any]], None] | None = None,
    agent: str = "agent",
    checkpoint: CheckpointStore | None = None,
    resume: bool = False,
) -> RunResult:
    """Run one agent to completion, emitting plan / act / observe events.

    When ``checkpoint`` is set, messages are saved after each successful turn.
    On billing errors the checkpoint is kept and status becomes ``paused_billing``.
    Pass ``resume=True`` to continue from the saved turn messages.
    """
    emit = on_event or (lambda _e: None)
    registry = {t.name: t for t in tools}
    api_tools = [t.to_api() for t in tools]
    tool_names = [t.name for t in tools]
    sys_hash = system_prompt_hash(system)

    messages: list[dict[str, Any]] = [{"role": "user", "content": user_message}]
    calls: list[tuple[str, bool]] = []
    last_text = ""
    start_turn = 1

    if resume and checkpoint is not None:
        saved = checkpoint.load_turn(agent)
        if saved and saved.get("messages"):
            messages = list(saved["messages"])
            start_turn = int(saved.get("turn", 0)) + 1
            calls = [
                (c["name"], bool(c.get("is_error")))
                for c in (saved.get("tool_calls") or [])
            ]
            if saved.get("status") == "paused_billing":
                emit({
                    "type": "resume",
                    "agent": agent,
                    "turn": saved.get("turn"),
                    "detail": "Resuming after billing pause",
                })

    emit({"type": "agent_start", "agent": agent, "resumed": bool(resume and start_turn > 1)})

    def _persist(
        turn: int,
        *,
        status: str = "in_progress",
        stop_reason: str | None = None,
        error_class: str | None = None,
    ) -> None:
        if checkpoint is None:
            return
        checkpoint.save_turn(
            agent_id=agent,
            turn=turn,
            messages=messages,
            model=model,
            system_prompt_hash=sys_hash,
            tool_names=tool_names,
            status=status,
            stop_reason=stop_reason,
            error_class=error_class,
            tool_calls=calls,
        )

    for turn in range(start_turn, max_turns + 1):
        emit({
            "type": "phase", "agent": agent, "phase": "plan", "turn": turn,
            "detail": "Model is planning the next step…",
        })
        try:
            response = client.messages.create(
                model=model, max_tokens=max_tokens, system=system,
                tools=api_tools, messages=messages,
            )
        except Exception as exc:
            err = classify_exception(exc)
            reason = "paused_billing" if err == "billing" else f"unexpected:{err}"
            status = "paused_billing" if err == "billing" else "failed"
            # Messages are still pre-call; checkpoint last completed turn index.
            completed = turn - 1
            _persist(completed, status=status, stop_reason=reason, error_class=err)
            emit({
                "type": "error",
                "agent": agent,
                "error_class": err,
                "message": f"{type(exc).__name__}: {exc}",
                "status": status,
            })
            emit({"type": "agent_end", "agent": agent, "stop_reason": reason, "status": status})
            emit({"type": "done", "turn": turn, "stop_reason": reason, "agent": agent, "status": status})
            return RunResult(
                last_text, reason, max(0, completed), calls, messages,
                status=status, error_class=err,
            )

        messages.append({"role": "assistant", "content": response.content})
        last_text = _text_of(response.content) or last_text
        stop = response.stop_reason

        if last_text:
            emit({"type": "plan", "agent": agent, "turn": turn, "text": _clip(last_text, 2000)})

        if stop != "tool_use":
            reason = stop if stop in ("end_turn", "max_tokens", "refusal") else f"unexpected:{stop}"
            status = "completed" if reason == "end_turn" else "failed"
            err_class = None
            if reason == "max_tokens":
                err_class = "transient"
            elif reason == "refusal":
                err_class = "refusal"
            elif reason != "end_turn":
                err_class = "unexpected"
            if last_text:
                emit({"type": "assistant", "agent": agent, "turn": turn, "text": last_text})
            _persist(turn, status=status, stop_reason=reason, error_class=err_class)
            emit({"type": "agent_end", "agent": agent, "stop_reason": reason, "status": status})
            emit({"type": "done", "turn": turn, "stop_reason": reason, "agent": agent, "status": status})
            return RunResult(
                last_text, reason, turn, calls, messages,
                status=status, error_class=err_class,
            )

        results: list[dict[str, Any]] = []
        for block in response.content:
            if _get(block, "type") != "tool_use":
                continue
            name, tool_input = _get(block, "name"), _get(block, "input") or {}
            emit({
                "type": "phase", "agent": agent, "phase": "act", "turn": turn,
                "detail": f"Invoking tool `{name}`",
            })
            emit({
                "type": "act", "agent": agent, "turn": turn,
                "name": name, "input": tool_input,
            })
            tool = registry.get(name)
            if tool is None:
                outcome_text, is_error = (
                    f"Unknown tool '{name}'. Available: {', '.join(registry)}.",
                    True,
                )
            else:
                outcome = tool.run(tool_input)
                outcome_text, is_error = outcome.content, outcome.is_error
            calls.append((name, is_error))
            emit({
                "type": "tool", "agent": agent, "turn": turn,
                "name": name, "input": tool_input, "is_error": is_error,
            })
            emit({
                "type": "phase", "agent": agent, "phase": "observe", "turn": turn,
                "detail": f"Observing result from `{name}`",
            })
            emit({
                "type": "observe", "agent": agent, "turn": turn,
                "name": name, "content": _clip(outcome_text), "is_error": is_error,
            })
            results.append({
                "type": "tool_result", "tool_use_id": _get(block, "id"),
                "content": outcome_text, "is_error": is_error,
            })
        messages.append({"role": "user", "content": results})
        # Checkpoint after a full plan→act→observe cycle, before the next LLM call.
        _persist(turn, status="in_progress")

    _persist(max_turns, status="failed", stop_reason="max_turns", error_class="max_turns")
    emit({"type": "agent_end", "agent": agent, "stop_reason": "max_turns", "status": "failed"})
    emit({"type": "done", "turn": max_turns, "stop_reason": "max_turns", "agent": agent, "status": "failed"})
    return RunResult(
        last_text, "max_turns", max_turns, calls, messages,
        status="failed", error_class="max_turns",
    )
