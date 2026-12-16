"""QA runner — write tests + report (no shell execution claims)."""

from __future__ import annotations

from typing import Any, Callable

from harness.contract import AgentResult, RunContext

from ._common import execute_agent, listing

EventFn = Callable[[dict[str, Any]], None]


def run_qa(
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
        agent_id="qa",
        user_message=ctx.user_message,
        model=ctx.model,
        max_turns=ctx.max_turns,
        max_tokens=ctx.max_tokens,
        resume=ctx.resume,
        input_paths=specs,
        meta=ctx.meta,
    )
    task = (
        "Derive tests from the PRD acceptance criteria and existing code.\n"
        f"Read first:\n{listing(specs)}\n"
        "Use find to locate modules. Write pytest (or matching) tests under `tests/`, "
        "tag with REQ-IDs, and write `live/qa-report.md`. "
        "Do NOT claim that tests were run or passed — there is no shell tool.\n"
        f"User request:\n{ctx.user_message}"
    )
    return execute_agent(
        ctx,
        prompt_file="qa-agent.md",
        task=task,
        client=client,
        on_event=on_event,
        artifact_paths=["tests/", "live/qa-report.md"],
    )
