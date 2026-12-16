"""Backend runner — APIs/services/repos/tasks per architecture.md."""

from __future__ import annotations

from typing import Any, Callable

from harness.contract import AgentResult, RunContext

from ._common import execute_agent, listing

EventFn = Callable[[dict[str, Any]], None]


def run_backend(
    ctx: RunContext,
    *,
    client: Any | None = None,
    on_event: EventFn | None = None,
) -> AgentResult:
    specs = list(ctx.input_paths) or [
        p for p in ("reconciled/spec.md", "live/prd.md", "architecture.md", "sql/schema.sql")
        if (ctx.workspace / p).is_file() or p == "architecture.md"
    ]
    ctx = RunContext(
        run_id=ctx.run_id,
        workspace=ctx.workspace,
        agent_id="backend",
        user_message=ctx.user_message,
        model=ctx.model,
        max_turns=ctx.max_turns,
        max_tokens=ctx.max_tokens,
        resume=ctx.resume,
        input_paths=specs,
        meta=ctx.meta,
    )
    task = (
        "Implement the backend for this request following architecture.md "
        "(handlers → services → repositories, no ORM, Celery+Redis for tasks).\n"
        f"Read first:\n{listing(specs)}\n"
        "Also read `reconciled/handoff/backend.md` if present.\n"
        "Write API, services, repositories, schemas, celery_app, and tasks under the "
        "app layout the PRD names (default `app/`). Do not invent or alter DDL — "
        "if schema is missing, write a REQUEST note in `live/backend-requests.md` for "
        "data-modeling instead of inventing tables.\n"
        f"User request:\n{ctx.user_message}"
    )
    return execute_agent(
        ctx,
        prompt_file="backend-agent.md",
        task=task,
        client=client,
        on_event=on_event,
        artifact_paths=["app/", "live/backend-requests.md"],
    )
