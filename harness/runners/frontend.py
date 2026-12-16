"""Frontend runner — UI consuming the API contract."""

from __future__ import annotations

from typing import Any, Callable

from harness.contract import AgentResult, RunContext

from ._common import execute_agent, listing

EventFn = Callable[[dict[str, Any]], None]


def run_frontend(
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
        agent_id="frontend",
        user_message=ctx.user_message,
        model=ctx.model,
        max_turns=ctx.max_turns,
        max_tokens=ctx.max_tokens,
        resume=ctx.resume,
        input_paths=specs,
        meta=ctx.meta,
    )
    task = (
        "Implement the frontend for this product. Follow architecture.md frontend rules "
        "and any getdesign skill instructions in your system prompt.\n"
        f"Read first:\n{listing(specs)}\n"
        "Also read `reconciled/handoff/frontend.md` if present.\n"
        "Prefer a one-page or small multi-file UI under `web/` that calls the backend API. "
        "Handle loading/empty/error/success. Overwrite existing web files when updating.\n"
        f"User request:\n{ctx.user_message}"
    )
    return execute_agent(
        ctx,
        prompt_file="frontend-agent.md",
        task=task,
        client=client,
        on_event=on_event,
        artifact_paths=["web/"],
    )
