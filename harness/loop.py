"""Agent loop: plan -> act (tools) -> observe -> repeat.

The loop is a thin ``while`` over the steps in ``harness.steps``. All state lives in one
serialisable ``AgentState``; ``CheckpointStore`` saves it after every turn, so a billing
crash (or any other stop) can resume mid-agent.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable

from agent_tools import Tool

from .checkpoints import CheckpointStore
from pathlib import Path

from .contract import AgentResult, messages_to_json, system_prompt_hash
from .steps import AgentState, StepEnv, advance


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
    state: AgentState | None = None,
    state_file: Path | str | None = None,
) -> RunResult:
    """Run one agent to completion, emitting plan / act / observe events.

    When ``checkpoint`` is set, the state is saved after each successful turn.
    On billing errors the loop returns ``paused_billing`` without losing state.
    Pass ``resume=True`` to continue from the last saved turn for this agent, or pass a
    ``state`` (for example ``AgentState.load(path)``) to continue from that state.
    With ``state_file`` the state is written to that JSON file after every step, and
    ``resume=True`` continues from it (no run store needed).
    """
    emit = on_event or (lambda _e: None)

    if state is None and resume and state_file is not None and Path(state_file).is_file():
        state = AgentState.load(state_file)
        state.max_turns, state.max_tokens = max_turns, max_tokens
        state.model, state.system_hash = model, system_prompt_hash(system)
        if state.status == "paused_billing" or (state.stop_reason or "").startswith("error:"):
            state.status, state.stop_reason, state.error_class = "in_progress", None, None
        emit({
            "type": "phase", "agent": agent, "phase": "plan", "turn": state.turn + 1,
            "detail": f"Resuming from turn {state.turn} state file…",
        })

    if state is None:
        state = AgentState.start(
            agent=agent, model=model, system=system, tools=tools,
            user_message=user_message, max_turns=max_turns, max_tokens=max_tokens,
        )
        if resume and checkpoint is not None:
            saved = checkpoint.load_turn(agent)
            if saved and saved.get("messages"):
                state = AgentState.from_turn_checkpoint(
                    saved, max_turns=max_turns, max_tokens=max_tokens
                )
                state.model, state.system_hash = model, system_prompt_hash(system)
                emit({
                    "type": "phase", "agent": agent, "phase": "plan", "turn": state.turn + 1,
                    "detail": f"Resuming from turn {saved.get('turn')} checkpoint…",
                })

    emit({"type": "agent_start", "agent": agent})
    env = StepEnv(client=client, system=system, tools=tools, emit=emit, checkpoint=checkpoint)
    if state_file is not None:
        state.dump(state_file)
    while advance(state, env):
        if state_file is not None:
            state.dump(state_file)
    if state_file is not None:
        state.dump(state_file)

    return RunResult(
        state.last_text,
        state.stop_reason or "end_turn",
        state.result_turns,
        list(state.calls),
        state.messages,
        status=state.status,
        error_class=state.error_class,
    )
