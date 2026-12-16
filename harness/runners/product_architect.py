"""Product Architect + Designer runner — compact MVP PRD."""

from __future__ import annotations

from typing import Any, Callable

from harness.contract import AgentResult, RunContext

from ._common import execute_agent

EventFn = Callable[[dict[str, Any]], None]

ARTIFACTS = ["live/prd.md"]


def run_product_architect(
    ctx: RunContext,
    *,
    client: Any | None = None,
    on_event: EventFn | None = None,
) -> AgentResult:
    ctx = RunContext(
        run_id=ctx.run_id,
        workspace=ctx.workspace,
        agent_id="product-architect-designer",
        user_message=ctx.user_message,
        model=ctx.model,
        max_turns=ctx.max_turns,
        max_tokens=ctx.max_tokens,
        resume=ctx.resume,
        input_paths=ctx.input_paths,
        meta=ctx.meta,
    )
    task = (
        "The user request:\n\n"
        f"{ctx.user_message}\n\n"
        "Read `live/plan.md` and `reconciled/spec.md` if present. "
        "Write a compact MVP PRD to `live/prd.md` with:\n"
        "- Summary (3 sentences)\n"
        "- REQ-1 … REQ-N with acceptance criteria\n"
        "- Non-goals\n"
        "- Architecture notes that follow repository `architecture.md` "
        "(Celery+Redis for async tasks, no ORM, module table)\n"
        "Keep it small enough that downstream agents can implement in a few files. "
        "Use write_file (overwrite `live/prd.md` if it exists). "
        "Do not write production application source code."
    )
    return execute_agent(
        ctx,
        prompt_file="product-architect-designer-agent.md",
        task=task,
        client=client,
        on_event=on_event,
        artifact_paths=ARTIFACTS,
    )
