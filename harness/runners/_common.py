"""Shared helpers for agent runners."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Callable

from agent_tools import Tool, assert_has_graphify, tools_for_agent

from harness.checkpoints import CheckpointStore
from harness.contract import AgentResult, RunContext
from harness.llm_client import default_client, default_model
from harness.loop import run_agent
from harness.prompts import system_prompt_for

EventFn = Callable[[dict[str, Any]], None]


def ensure_architecture(workspace: Path) -> None:
    """Copy repo architecture.md into the workspace if missing/stale."""
    arch_src = Path(__file__).resolve().parents[2] / "architecture.md"
    arch_dst = workspace / "architecture.md"
    if arch_src.is_file() and (
        not arch_dst.is_file() or arch_dst.read_bytes() != arch_src.read_bytes()
    ):
        arch_dst.write_bytes(arch_src.read_bytes())


def execute_agent(
    ctx: RunContext,
    *,
    prompt_file: str,
    task: str,
    client: Any | None = None,
    on_event: EventFn | None = None,
    tools: list[Tool] | None = None,
    artifact_paths: list[str] | None = None,
) -> AgentResult:
    """Run one agent with turn checkpoints under the run_id."""
    ensure_architecture(ctx.workspace)
    store = CheckpointStore(ctx.workspace, ctx.run_id)
    chosen = tools or tools_for_agent(ctx.agent_id)
    assert_has_graphify(chosen)
    api = client or default_client()
    model = ctx.model or default_model()

    # Resume if caller asked, or if a paused_billing turn exists for this agent.
    resume = ctx.resume
    if not resume:
        saved = store.load_turn(ctx.agent_id)
        if saved and saved.get("status") == "paused_billing":
            resume = True

    result = run_agent(
        client=api,
        model=model,
        system=system_prompt_for(ctx.agent_id, prompt_file),
        tools=chosen,
        user_message=task,
        max_turns=ctx.max_turns,
        max_tokens=ctx.max_tokens,
        on_event=on_event,
        agent=ctx.agent_id,
        checkpoint=store,
        resume=resume,
    )
    return result.to_agent_result(ctx.agent_id, artifact_paths)


def listing(paths: list[str]) -> str:
    return "\n".join(f"- {p}" for p in paths) if paths else "(none)"
