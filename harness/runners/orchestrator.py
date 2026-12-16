"""Orchestrator runner — mode route (plan) and mode reconcile (merge the PRDs)."""

from __future__ import annotations

from typing import Any, Callable

from harness.contract import AgentResult, RunContext

from ._common import execute_agent

EventFn = Callable[[dict[str, Any]], None]

ARTIFACTS = [
    "live/plan.md",
    "reconciled/spec.md",
    "reconciled/conflicts.md",
    "reconciled/open-questions.md",
]


def run_orchestrator(
    ctx: RunContext,
    *,
    client: Any | None = None,
    on_event: EventFn | None = None,
) -> AgentResult:
    ctx = RunContext(
        run_id=ctx.run_id,
        workspace=ctx.workspace,
        agent_id="orchestrator",
        user_message=ctx.user_message,
        model=ctx.model,
        max_turns=ctx.max_turns,
        max_tokens=ctx.max_tokens,
        resume=ctx.resume,
        input_paths=ctx.input_paths,
        meta=ctx.meta,
    )
    task = (
        "Mode: route.\n"
        "The user sent this request for our multi-agent coding system:\n\n"
        f"{ctx.user_message}\n\n"
        "Your job:\n"
        "1. Use find or read_file if helpful to see what already exists in the workspace.\n"
        "2. Read `architecture.md` if present (Celery+Redis tasks, module layout, no ORM) "
        "and treat it as a hard constraint.\n"
        "3. Write a short routing plan to `live/plan.md` with sections:\n"
        "   ## Goal\n"
        "   ## Agents (ordered bullet list of which agents should run and why; "
        "use ids: product-architect-designer, web-fetching, data-modeling, backend, frontend, "
        "qa, refactoring, coder). Specialist agents write PRDs only; only the coder writes code.\n"
        "   ## Next step\n"
        "4. Also write:\n"
        "   - `reconciled/spec.md` — one-page reconciled summary of the request\n"
        "   - `reconciled/conflicts.md` — list conflicts or write 'None'\n"
        "   - `reconciled/open-questions.md` — open questions or write 'None'\n"
        "   - `reconciled/handoff/<agent>.md` for each agent you listed (short brief)\n"
        "5. End with a one-paragraph summary for the user.\n"
        "Do not write application code yourself. Overwrite these paths if they already exist."
    )
    return execute_agent(
        ctx,
        prompt_file="orchestrator-agent.md",
        task=task,
        client=client,
        on_event=on_event,
        artifact_paths=ARTIFACTS,
    )


RECONCILE_ARTIFACTS = [
    "reconciled/spec.md",
    "reconciled/conflicts.md",
    "reconciled/open-questions.md",
]


def list_prds(workspace) -> list[str]:
    prds = sorted(p.relative_to(workspace).as_posix() for p in (workspace / "prds").glob("*.md"))
    return prds


def run_reconciler(
    ctx: RunContext,
    *,
    client: Any | None = None,
    on_event: EventFn | None = None,
) -> AgentResult:
    """Orchestrator, mode reconcile: read every PRD and write the one reconciled spec."""
    prds = list(ctx.input_paths) or list_prds(ctx.workspace)
    ctx = RunContext(
        run_id=ctx.run_id,
        workspace=ctx.workspace,
        agent_id="reconciler",
        user_message=ctx.user_message,
        model=ctx.model,
        max_turns=ctx.max_turns,
        max_tokens=ctx.max_tokens,
        resume=ctx.resume,
        input_paths=prds,
        meta=ctx.meta,
    )
    listing = "\n".join(f"- {p}" for p in prds) or "(none)"
    task = (
        "Mode: reconcile.\n"
        "Read ALL of these PRDs completely, then find every disagreement and resolve it "
        f"with the rules in your prompt:\n{listing}\n"
        "Also read `architecture.md` (hard constraint) and `live/plan.md` if present.\n"
        "If `live/skipped-agents.md` exists, an agent was skipped: log each one in "
        "`reconciled/conflicts.md` as a gap.\n"
        "Write `reconciled/spec.md`, `reconciled/conflicts.md`, `reconciled/open-questions.md` "
        "and `reconciled/handoff/coder.md`. Overwrite them if they exist. "
        "Do not edit the source PRDs. Do not write code.\n"
        f"Original user request:\n{ctx.user_message}"
    )
    return execute_agent(
        ctx,
        prompt_file="orchestrator-agent.md",
        task=task,
        client=client,
        on_event=on_event,
        artifact_paths=RECONCILE_ARTIFACTS,
    )
