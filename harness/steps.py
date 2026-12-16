"""The agent loop as separate steps over one serialisable state.

    state = AgentState.start(...)             # or AgentState.from_dict(saved)
    while advance(state, env): pass           # what loop.run_agent does

Each pass of ``advance`` does exactly one action chosen by ``next_action(state)``:

    model   -> model_turn(...)   one model call   (PLAN)
    tools   -> run_tool(...)     one tool call    (ACT, OBSERVE), once per tool_use block
    done    -> finish            nothing left to do

``next_action`` is a pure function of the state. The state holds everything the loop
needs (messages, turn, calls, status), so it can be written to JSON after any step and
read back. This is the shape the Temporal activities use (model_turn, run_tool).
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, NamedTuple

from agent_tools import Tool

from .checkpoints import CheckpointStore
from .contract import classify_exception, messages_to_json, system_prompt_hash

EventFn = Callable[[dict[str, Any]], None]

IN_PROGRESS = "in_progress"
COMPLETED = "completed"
FAILED = "failed"
PAUSED_BILLING = "paused_billing"


# ---- small helpers ----------------------------------------------------------

def _get(obj: Any, name: str, default: Any = None) -> Any:
    return obj.get(name, default) if isinstance(obj, dict) else getattr(obj, name, default)


def _text_of(content: list[Any]) -> str:
    return "".join(_get(b, "text", "") or "" for b in content if _get(b, "type") == "text").strip()


def _clip(text: str, limit: int = 1200) -> str:
    text = text or ""
    if len(text) <= limit:
        return text
    return text[:limit] + f"…[+{len(text) - limit} chars]"


# ---- state ------------------------------------------------------------------

@dataclass
class AgentState:
    """Everything the loop needs. ``to_dict`` / ``from_dict`` make it JSON-safe."""

    agent: str
    model: str
    system_hash: str
    tool_names: list[str]
    messages: list[dict[str, Any]]
    turn: int = 0  # model turns finished so far
    max_turns: int = 40
    max_tokens: int = 8192
    calls: list[tuple[str, bool]] = field(default_factory=list)  # (tool name, is_error)
    last_text: str = ""
    status: str = IN_PROGRESS  # in_progress | completed | failed | paused_billing
    stop_reason: str | None = None
    error_class: str | None = None

    @classmethod
    def start(
        cls,
        *,
        agent: str,
        model: str,
        system: str,
        tools: list[Tool],
        user_message: str,
        max_turns: int = 40,
        max_tokens: int = 8192,
    ) -> AgentState:
        return cls(
            agent=agent,
            model=model,
            system_hash=system_prompt_hash(system),
            tool_names=[t.name for t in tools],
            messages=[{"role": "user", "content": user_message}],
            max_turns=max_turns,
            max_tokens=max_tokens,
        )

    # -- JSON --

    def to_dict(self) -> dict[str, Any]:
        return {
            "agent": self.agent,
            "model": self.model,
            "system_hash": self.system_hash,
            "tool_names": list(self.tool_names),
            "messages": messages_to_json(self.messages),
            "turn": self.turn,
            "max_turns": self.max_turns,
            "max_tokens": self.max_tokens,
            "calls": [{"name": n, "is_error": e} for n, e in self.calls],
            "last_text": self.last_text,
            "status": self.status,
            "stop_reason": self.stop_reason,
            "error_class": self.error_class,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> AgentState:
        return cls(
            agent=str(data["agent"]),
            model=str(data["model"]),
            system_hash=str(data["system_hash"]),
            tool_names=list(data.get("tool_names") or []),
            messages=list(data["messages"]),
            turn=int(data.get("turn") or 0),
            max_turns=int(data.get("max_turns") or 40),
            max_tokens=int(data.get("max_tokens") or 8192),
            calls=[(str(c["name"]), bool(c.get("is_error"))) for c in data.get("calls") or []],
            last_text=str(data.get("last_text") or ""),
            status=str(data.get("status") or IN_PROGRESS),
            stop_reason=data.get("stop_reason"),
            error_class=data.get("error_class"),
        )

    def dump(self, path: Path | str) -> None:
        """Write the state to a JSON file (atomic)."""
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(path.suffix + ".tmp")
        tmp.write_text(json.dumps(self.to_dict(), indent=2, default=str), encoding="utf-8")
        tmp.replace(path)

    @classmethod
    def load(cls, path: Path | str) -> AgentState:
        return cls.from_dict(json.loads(Path(path).read_text(encoding="utf-8")))

    @classmethod
    def from_turn_checkpoint(
        cls, saved: dict[str, Any], *, max_turns: int, max_tokens: int
    ) -> AgentState:
        """Rebuild the state from a ``CheckpointStore`` turn file (live/runs/<id>/turns/)."""
        return cls(
            agent=str(saved["agent"]),
            model=str(saved.get("model") or ""),
            system_hash=str(saved.get("system_prompt_hash") or ""),
            tool_names=list(saved.get("tool_names") or []),
            messages=list(saved["messages"]),
            turn=int(saved.get("turn") or 0),
            max_turns=max_turns,
            max_tokens=max_tokens,
            calls=[(i["name"], bool(i.get("is_error"))) for i in saved.get("tool_calls") or []],
        )

    # -- result --

    @property
    def result_turns(self) -> int:
        if self.stop_reason == "max_turns":
            return self.max_turns
        if self.status == FAILED and (self.stop_reason or "").startswith("error:"):
            return self.turn + 1  # the turn that was attempted
        return self.turn

    @property
    def finished(self) -> bool:
        return self.status != IN_PROGRESS


# ---- next action (pure) -----------------------------------------------------

class Action(NamedTuple):
    kind: str  # model | tools | max_turns | done
    tool_uses: list[Any] = []


def next_action(state: AgentState) -> Action:
    """What to do next. Pure: reads the state, changes nothing."""
    if state.finished:
        return Action("done")
    last = state.messages[-1]
    if last.get("role") == "assistant":
        content = last.get("content")
        uses = [b for b in content if _get(b, "type") == "tool_use"] if isinstance(content, list) else []
        return Action("tools", uses) if uses else Action("done")
    if state.turn >= state.max_turns:
        return Action("max_turns")
    return Action("model")


# ---- the steps --------------------------------------------------------------

@dataclass
class StepEnv:
    """What the steps need besides the state: the model client, the tools, the event sink."""

    client: Any
    system: str
    tools: list[Tool]
    emit: EventFn = lambda _e: None
    checkpoint: CheckpointStore | None = None

    def __post_init__(self) -> None:
        self.registry = {t.name: t for t in self.tools}
        self.api_tools = [t.to_api() for t in self.tools]


@dataclass
class ModelResult:
    """Outcome of one model call. ``error`` is set when the call raised."""

    content: list[Any] = field(default_factory=list)
    stop_reason: str | None = None
    error: Exception | None = None


def model_turn(state: AgentState, env: StepEnv) -> ModelResult:
    """PLAN: one model call. Reads the state, does not change it."""
    turn = state.turn + 1
    env.emit({
        "type": "phase", "agent": state.agent, "phase": "plan", "turn": turn,
        "detail": "Model is planning the next step…",
    })
    try:
        response = env.client.messages.create(
            model=state.model, max_tokens=state.max_tokens, system=env.system,
            tools=env.api_tools, messages=state.messages,
        )
    except Exception as exc:
        return ModelResult(error=exc)
    return ModelResult(content=response.content, stop_reason=response.stop_reason)


def apply_model_turn(state: AgentState, result: ModelResult, env: StepEnv) -> None:
    """Fold a model result into the state and emit the events. Saves on terminal states."""
    emit, agent = env.emit, state.agent
    turn = state.turn + 1

    if result.error is not None:
        err = classify_exception(result.error)
        if err == "billing":
            # The messages hold every finished turn; the agent is not marked completed.
            state.status, state.stop_reason, state.error_class = PAUSED_BILLING, PAUSED_BILLING, "billing"
            _save(state, env)
            emit({"type": "agent_end", "agent": agent, "stop_reason": "paused_billing"})
            emit({
                "type": "done", "turn": turn, "stop_reason": "paused_billing",
                "agent": agent, "error_class": "billing",
            })
            return
        state.status, state.stop_reason, state.error_class = FAILED, f"error:{err}", err
        # No save: the last good turn checkpoint stays, so a retry can continue from it.
        emit({
            "type": "error", "agent": agent,
            "message": f"{type(result.error).__name__}: {result.error}"[:500],
        })
        emit({"type": "agent_end", "agent": agent, "stop_reason": f"error:{err}"})
        emit({
            "type": "done", "turn": turn, "stop_reason": f"error:{err}",
            "agent": agent, "error_class": err,
        })
        return

    state.messages.append({"role": "assistant", "content": result.content})
    state.turn = turn
    state.last_text = _text_of(result.content) or state.last_text
    if state.last_text:
        emit({"type": "plan", "agent": agent, "turn": turn, "text": _clip(state.last_text, 2000)})

    if result.stop_reason == "tool_use":
        return  # next_action will say "tools"

    reason = (
        result.stop_reason
        if result.stop_reason in ("end_turn", "max_tokens", "refusal")
        else f"unexpected:{result.stop_reason}"
    )
    if state.last_text:
        emit({"type": "assistant", "agent": agent, "turn": turn, "text": state.last_text})
    state.stop_reason = reason
    state.status = COMPLETED if reason == "end_turn" else FAILED
    if reason == "max_tokens" or reason.startswith("unexpected"):
        state.error_class = "unexpected"
    elif reason == "refusal":
        state.error_class = "refusal"
    _save(state, env, status=COMPLETED)  # the checkpoint says the turn finished, as before
    emit({"type": "agent_end", "agent": agent, "stop_reason": reason})
    emit({"type": "done", "turn": turn, "stop_reason": reason, "agent": agent})


def run_tool(state: AgentState, block: Any, env: StepEnv) -> dict[str, Any]:
    """ACT + OBSERVE: run one tool_use block. Records the call; returns a tool_result block."""
    emit, agent, turn = env.emit, state.agent, state.turn
    name, tool_input = _get(block, "name"), _get(block, "input") or {}
    emit({"type": "phase", "agent": agent, "phase": "act", "turn": turn,
          "detail": f"Invoking tool `{name}`"})
    emit({"type": "act", "agent": agent, "turn": turn, "name": name, "input": tool_input})
    tool = env.registry.get(name)
    if tool is None:
        outcome_text, is_error = (
            f"Unknown tool '{name}'. Available: {', '.join(env.registry)}.",
            True,
        )
    else:
        outcome = tool.run(tool_input)
        outcome_text, is_error = outcome.content, outcome.is_error
    state.calls.append((name, is_error))
    if env.checkpoint is not None:
        env.checkpoint.append_ledger(
            agent_id=agent, turn=turn, tool=name,
            tool_input=tool_input if isinstance(tool_input, dict) else {},
            is_error=is_error,
        )
    emit({"type": "tool", "agent": agent, "turn": turn, "name": name,
          "input": tool_input, "is_error": is_error})
    emit({"type": "phase", "agent": agent, "phase": "observe", "turn": turn,
          "detail": f"Observing result from `{name}`"})
    emit({"type": "observe", "agent": agent, "turn": turn, "name": name,
          "content": _clip(outcome_text), "is_error": is_error})
    return {
        "type": "tool_result", "tool_use_id": _get(block, "id"),
        "content": outcome_text, "is_error": is_error,
    }


def apply_tool_results(state: AgentState, results: list[dict[str, Any]], env: StepEnv) -> None:
    state.messages.append({"role": "user", "content": results})
    _save(state, env)


def finish_max_turns(state: AgentState, env: StepEnv) -> None:
    state.status, state.stop_reason, state.error_class = FAILED, "max_turns", "max_turns"
    env.emit({"type": "agent_end", "agent": state.agent, "stop_reason": "max_turns"})
    env.emit({"type": "done", "turn": state.max_turns, "stop_reason": "max_turns", "agent": state.agent})
    _save(state, env, turn=state.max_turns)


def _save(
    state: AgentState, env: StepEnv, *, status: str | None = None, turn: int | None = None
) -> None:
    if env.checkpoint is None:
        return
    env.checkpoint.save_turn(
        agent_id=state.agent,
        turn=state.turn if turn is None else turn,
        messages=state.messages,
        model=state.model,
        system_prompt_hash=state.system_hash,
        tool_names=state.tool_names,
        status=status or state.status,
        stop_reason=state.stop_reason,
        error_class=state.error_class,
        tool_calls=state.calls,
    )


def advance(state: AgentState, env: StepEnv) -> bool:
    """Do one action. Returns False when the agent is finished."""
    action = next_action(state)
    if action.kind == "model":
        apply_model_turn(state, model_turn(state, env), env)
    elif action.kind == "tools":
        results = [run_tool(state, block, env) for block in action.tool_uses]
        apply_tool_results(state, results, env)
    elif action.kind == "max_turns":
        finish_max_turns(state, env)
    else:
        if not state.finished:  # an assistant message with no tool call and no stop: stop cleanly
            state.status, state.stop_reason, state.error_class = FAILED, "unexpected:no_tool_use", "unexpected"
            _save(state, env)
        return False
    return not state.finished
