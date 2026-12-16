"""Minimal agent loop: plan -> act (tools) -> observe -> repeat.

Supports disk turn checkpoints so a billing crash can resume mid-agent.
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

    def to_agent_result(
        self, agent_id: str, artifact_paths: list[str] | None = None
    ) -> AgentResult:
        return AgentResult(
            agent_id=agent_id,
            status=self.status,  # type: ignore[arg-type]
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
    On billing errors the loop returns ``paused_billing`` without losing state.
    Pass ``resume=True`` to continue from the last saved turn for this agent.
    """
    emit = on_event or (lambda _e: None)
    registry = {t.name: t for t in tools}
    api_tools = [t.to_api() for t in tools]
    tool_names = [t.name for t in tools]
    prompt_hash = system_prompt_hash(system)
    calls: list[tuple[str, bool]] = []
    last_text = ""
    start_turn = 1

    messages: list[dict[str, Any]] = [{"role": "user", "content": user_message}]
    if resume and checkpoint is not None:
        saved = checkpoint.load_turn(agent)
        if saved and saved.get("messages"):
            messages = list(saved["messages"])
            start_turn = int(saved.get("turn") or 0) + 1
            for item in saved.get("tool_calls") or []:
                calls.append((item["name"], bool(item.get("is_error"))))
            emit({
                "type": "phase", "agent": agent, "phase": "plan", "turn": start_turn,
                "detail": f"Resuming from turn {saved.get('turn')} checkpoint…",
            })

    emit({"type": "agent_start", "agent": agent})

    def _save(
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
            system_prompt_hash=prompt_hash,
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
            if err == "billing":
                # Messages already include prior successful turns; do not mark agent completed.
                paused_turn = max(turn - 1, start_turn - 1, 0)
                _save(
                    paused_turn,
                    status="paused_billing",
                    stop_reason="paused_billing",
                    error_class="billing",
                )
                emit({"type": "agent_end", "agent": agent, "stop_reason": "paused_billing"})
                emit({
                    "type": "done", "turn": turn, "stop_reason": "paused_billing",
                    "agent": agent, "error_class": "billing",
                })
                return RunResult(
                    last_text, "paused_billing", paused_turn, calls, messages,
                    status="paused_billing", error_class="billing",
                )
            emit({"type": "agent_end", "agent": agent, "stop_reason": f"error:{err}"})
            emit({
                "type": "done", "turn": turn, "stop_reason": f"error:{err}",
                "agent": agent, "error_class": err,
            })
            return RunResult(
                last_text, f"error:{err}", turn, calls, messages,
                status="failed", error_class=err,
            )

        messages.append({"role": "assistant", "content": response.content})
        last_text = _text_of(response.content) or last_text
        stop = response.stop_reason

        if last_text:
            emit({"type": "plan", "agent": agent, "turn": turn, "text": _clip(last_text, 2000)})

        if stop != "tool_use":
            reason = stop if stop in ("end_turn", "max_tokens", "refusal") else f"unexpected:{stop}"
            if last_text:
                emit({"type": "assistant", "agent": agent, "turn": turn, "text": last_text})
            _save(turn, status="completed", stop_reason=reason)
            emit({"type": "agent_end", "agent": agent, "stop_reason": reason})
            emit({"type": "done", "turn": turn, "stop_reason": reason, "agent": agent})
            status = "completed" if reason == "end_turn" else "failed"
            err = None
            if reason == "max_tokens":
                err = "unexpected"
            elif reason == "refusal":
                err = "refusal"
            elif reason.startswith("unexpected"):
                err = "unexpected"
            return RunResult(last_text, reason, turn, calls, messages, status=status, error_class=err)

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
            if checkpoint is not None:
                checkpoint.append_ledger(
                    agent_id=agent, turn=turn, tool=name,
                    tool_input=tool_input if isinstance(tool_input, dict) else {},
                    is_error=is_error,
                )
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
        _save(turn, status="in_progress")

    emit({"type": "agent_end", "agent": agent, "stop_reason": "max_turns"})
    emit({"type": "done", "turn": max_turns, "stop_reason": "max_turns", "agent": agent})
    _save(max_turns, status="failed", stop_reason="max_turns", error_class="max_turns")
    return RunResult(
        last_text, "max_turns", max_turns, calls, messages,
        status="failed", error_class="max_turns",
    )
