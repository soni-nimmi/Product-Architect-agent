"""Generic runner for PRD-only agents.

Every specialist agent (product architect, data modeling, backend, frontend,
web fetching, QA, refactoring) writes exactly one PRD under `prds/` and no code.
The Coder agent is the only agent that writes code. The write scope is enforced
in agent_tools (`WRITE_SCOPES`), not only in the prompt.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable

from agent_tools import PRD_OUTPUTS

from harness.contract import AgentResult, RunContext

from ._common import execute_agent, listing

EventFn = Callable[[dict[str, Any]], None]


@dataclass(frozen=True)
class PrdSpec:
    agent_id: str
    prompt_file: str
    prd_name: str  # e.g. "Backend PRD"
    upstream: tuple[str, ...]  # PRDs to read first, when they exist
    focus: str  # one sentence of agent-specific instruction


PRD_SPECS: dict[str, PrdSpec] = {
    "product-architect-designer": PrdSpec(
        "product-architect-designer", "product-architect-designer-agent.md", "Product PRD",
        (), "Cover scope, requirements, architecture, domain model, API contract and UX.",
    ),
    "web-fetching": PrdSpec(
        "web-fetching", "web-fetching-agent.md", "Integration PRD",
        ("prds/product-prd.md",),
        "Verify every external API, SDK and library with web_search. Cite source and date.",
    ),
    "data-modeling": PrdSpec(
        "data-modeling", "data-modeling-agent.md", "Data PRD",
        ("prds/product-prd.md", "prds/integration-prd.md"),
        "Specify tables, constraints, indexes and parameterized queries. No ORM.",
    ),
    "backend": PrdSpec(
        "backend", "backend-agent.md", "Backend PRD",
        ("prds/product-prd.md", "prds/data-prd.md", "prds/integration-prd.md"),
        "Specify endpoints, services, repositories and Celery+Redis tasks.",
    ),
    "frontend": PrdSpec(
        "frontend", "frontend-agent.md", "Frontend PRD",
        ("prds/product-prd.md", "prds/backend-prd.md", "prds/integration-prd.md"),
        "Specify screens, states, API usage and the design system (getdesign skill).",
    ),
    "qa": PrdSpec(
        "qa", "qa-agent.md", "Test PRD",
        (
            "prds/product-prd.md", "prds/data-prd.md", "prds/backend-prd.md",
            "prds/frontend-prd.md", "prds/integration-prd.md",
        ),
        "Specify test cases that map to every requirement ID. You cannot run tests.",
    ),
    "refactoring": PrdSpec(
        "refactoring", "refactoring-agent.md", "Refactoring PRD",
        (
            "prds/product-prd.md", "prds/backend-prd.md", "prds/frontend-prd.md",
            "prds/data-prd.md", "prds/test-prd.md",
        ),
        "Inspect existing code and specify behavior-preserving refactoring items.",
    ),
}

assert set(PRD_SPECS) == set(PRD_OUTPUTS), "PRD_SPECS and PRD_OUTPUTS must list the same agents"

BASE_INPUTS = ("architecture.md", "reconciled/spec.md", "live/plan.md")


def prd_inputs(ctx: RunContext, spec: PrdSpec) -> list[str]:
    if ctx.input_paths:
        return list(ctx.input_paths)
    wanted = (*BASE_INPUTS, *spec.upstream)
    return [
        p for p in wanted
        if p == "architecture.md" or (ctx.workspace / p).is_file()
    ]


def run_prd_agent(
    agent_id: str,
    ctx: RunContext,
    *,
    client: Any | None = None,
    on_event: EventFn | None = None,
) -> AgentResult:
    spec = PRD_SPECS[agent_id]
    output = PRD_OUTPUTS[agent_id]
    inputs = prd_inputs(ctx, spec)
    ctx = RunContext(
        run_id=ctx.run_id,
        workspace=ctx.workspace,
        agent_id=agent_id,
        user_message=ctx.user_message,
        model=ctx.model,
        max_turns=ctx.max_turns,
        max_tokens=ctx.max_tokens,
        resume=ctx.resume,
        input_paths=inputs,
        meta=ctx.meta,
    )
    task = (
        f"Write the {spec.prd_name} to `{output}`. Write a PRD only. "
        "Do not write code, SQL files or tests. You can write nothing except this file.\n"
        f"{spec.focus}\n"
        f"Read first:\n{listing(inputs)}\n"
        "Follow architecture.md (module table, no ORM, Celery+Redis for tasks). "
        f"Use write_file with overwrite=true if `{output}` already exists.\n"
        f"User request:\n{ctx.user_message}"
    )
    result = execute_agent(
        ctx,
        prompt_file=spec.prompt_file,
        task=task,
        client=client,
        on_event=on_event,
        artifact_paths=[output],
    )
    # A PRD agent that ends without its PRD did not do its job.
    if result.status == "completed" and not (ctx.workspace / output).is_file():
        return AgentResult(
            agent_id=agent_id,
            status="failed",
            stop_reason="missing_prd",
            turns=result.turns,
            final_text=f"{spec.prd_name} was not written to {output}. {result.final_text}",
            error_class="validation",
            artifact_paths=[output],
            tool_calls=result.tool_calls,
            messages=result.messages,
        )
    return result
