"""Coder runner — implement from PRD/spec with turn checkpoints."""

from __future__ import annotations

from typing import Any, Callable

from harness.contract import AgentResult, RunContext

from ._common import execute_agent, listing

EventFn = Callable[[dict[str, Any]], None]


def run_coder_agent(
    ctx: RunContext,
    *,
    client: Any | None = None,
    on_event: EventFn | None = None,
) -> AgentResult:
    workspace = ctx.workspace
    specs = list(ctx.input_paths)
    if not specs:
        for candidate in ("live/prd.md", "reconciled/spec.md"):
            if (workspace / candidate).is_file():
                specs.append(candidate)
    if not specs:
        (workspace / "live").mkdir(parents=True, exist_ok=True)
        (workspace / "live" / "prd.md").write_text(
            "# Auto PRD\n\n## REQ-1\n"
            "Implement the user's request as a small, testable Python module.\n\n"
            f"User request:\n> {ctx.user_message}\n",
            encoding="utf-8",
        )
        specs = ["live/prd.md"]

    ctx = RunContext(
        run_id=ctx.run_id,
        workspace=workspace,
        agent_id="coder",
        user_message=ctx.user_message,
        model=ctx.model,
        max_turns=ctx.max_turns,
        max_tokens=ctx.max_tokens,
        resume=ctx.resume,
        input_paths=specs,
        meta=ctx.meta,
    )
    task = (
        "Implement the specification completely, including tests.\n"
        f"Read these files first:\n{listing(specs)}\n"
        "Also read repository `architecture.md` (module layout, no ORM, Celery+Redis for tasks). "
        "Prefer find for discovery. Write code under the workspace root (not inside prompts/). "
        "Tag implementations with requirement IDs. Overwrite existing files when updating them.\n\n"
        f"Original user request for context:\n{ctx.user_message}"
    )
    return execute_agent(
        ctx,
        prompt_file="coder-agent.md",
        task=task,
        client=client,
        on_event=on_event,
        artifact_paths=specs,
    )
