"""Data Modeling runner — DDL and query text only."""

from __future__ import annotations

from typing import Any, Callable

from harness.contract import AgentResult, RunContext

from ._common import execute_agent, listing

EventFn = Callable[[dict[str, Any]], None]


def run_data_modeling(
    ctx: RunContext,
    *,
    client: Any | None = None,
    on_event: EventFn | None = None,
) -> AgentResult:
    specs = list(ctx.input_paths) or [
        p for p in ("live/prd.md", "reconciled/spec.md", "architecture.md")
        if (ctx.workspace / p).is_file() or p == "architecture.md"
    ]
    ctx = RunContext(
        run_id=ctx.run_id,
        workspace=ctx.workspace,
        agent_id="data-modeling",
        user_message=ctx.user_message,
        model=ctx.model,
        max_turns=ctx.max_turns,
        max_tokens=ctx.max_tokens,
        resume=ctx.resume,
        input_paths=specs,
        meta=ctx.meta,
    )
    task = (
        "Design the persistence schema for this product. No ORM. "
        "Follow architecture.md.\n"
        f"Read first:\n{listing(specs)}\n"
        "Also read `reconciled/handoff/data-modeling.md` if present.\n"
        "Write `sql/schema.sql` (overwrite if exists) and optional `sql/queries.md` "
        "with parameterized query text for repositories. Do not write app services.\n"
        f"User request:\n{ctx.user_message}"
    )
    return execute_agent(
        ctx,
        prompt_file="data-modeling-agent.md",
        task=task,
        client=client,
        on_event=on_event,
        artifact_paths=["sql/schema.sql", "sql/queries.md"],
    )
