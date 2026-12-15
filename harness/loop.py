"""Minimal agent loop: plan -> act (tools) -> observe -> repeat."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable

from agent_tools import Tool


@dataclass
class RunResult:
    final_text: str
    stop_reason: str  # end_turn | max_turns | max_tokens | refusal | unexpected:<reason>
    turns: int
    tool_calls: list[tuple[str, bool]] = field(default_factory=list)  # (tool name, is_error)
    messages: list[dict[str, Any]] = field(default_factory=list)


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
) -> RunResult:
    """Run one agent to completion, emitting plan / act / observe events.

    Event shapes (for the live UI):
      {"type":"agent_start","agent":...}
      {"type":"phase","agent":...,"phase":"plan"|"act"|"observe","turn":n,"detail":...}
      {"type":"plan","agent":...,"turn":n,"text":...}          # model text before tools
      {"type":"act","agent":...,"turn":n,"name":...,"input":...}
      {"type":"observe","agent":...,"turn":n,"name":...,"content":...,"is_error":bool}
      {"type":"assistant","agent":...,"turn":n,"text":...}     # final text
      {"type":"agent_end","agent":...,"stop_reason":...}
      {"type":"done","turn":n,"stop_reason":...}
    """
    emit = on_event or (lambda _e: None)
    registry = {t.name: t for t in tools}
    api_tools = [t.to_api() for t in tools]
    messages: list[dict[str, Any]] = [{"role": "user", "content": user_message}]
    calls: list[tuple[str, bool]] = []
    last_text = ""

    emit({"type": "agent_start", "agent": agent})

    for turn in range(1, max_turns + 1):
        emit({
            "type": "phase", "agent": agent, "phase": "plan", "turn": turn,
            "detail": "Model is planning the next step…",
        })
        response = client.messages.create(
            model=model, max_tokens=max_tokens, system=system,
            tools=api_tools, messages=messages,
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
            emit({"type": "agent_end", "agent": agent, "stop_reason": reason})
            emit({"type": "done", "turn": turn, "stop_reason": reason, "agent": agent})
            return RunResult(last_text, reason, turn, calls, messages)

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
            # Back-compat for CLI printers that listen for type=tool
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

    emit({"type": "agent_end", "agent": agent, "stop_reason": "max_turns"})
    emit({"type": "done", "turn": max_turns, "stop_reason": "max_turns", "agent": agent})
    return RunResult(last_text, "max_turns", max_turns, calls, messages)
