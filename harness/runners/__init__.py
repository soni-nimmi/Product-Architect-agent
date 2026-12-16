"""One runner per agent — same RunContext → AgentResult contract.

PRD-only agents (everything except the orchestrator and the coder) share
`prd_agent.run_prd_agent`. The orchestrator routes at the start and reconciles
the PRDs before the coder runs. The coder is the only agent that writes code.
"""

from __future__ import annotations

from typing import Any, Callable

from harness.contract import AgentResult, RunContext

from .backend import run_backend
from .coder import run_coder_agent
from .data_modeling import run_data_modeling
from .frontend import run_frontend
from .orchestrator import run_orchestrator, run_reconciler
from .product_architect import run_product_architect
from .qa import run_qa
from .refactoring import run_refactoring
from .web_fetching import run_web_fetching

EventFn = Callable[[dict[str, Any]], None]

RUNNERS: dict[str, Callable[..., AgentResult]] = {
    "orchestrator": run_orchestrator,
    "product-architect-designer": run_product_architect,
    "web-fetching": run_web_fetching,
    "data-modeling": run_data_modeling,
    "backend": run_backend,
    "frontend": run_frontend,
    "qa": run_qa,
    "refactoring": run_refactoring,
    "reconciler": run_reconciler,
    "coder": run_coder_agent,
}


def run_named_agent(
    agent_id: str,
    ctx: RunContext,
    *,
    client: Any | None = None,
    on_event: EventFn | None = None,
) -> AgentResult:
    fn = RUNNERS.get(agent_id)
    if fn is None:
        return AgentResult(
            agent_id=agent_id,
            status="failed",
            stop_reason="unknown_agent",
            turns=0,
            error_class="validation",
            final_text=f"No runner registered for agent '{agent_id}'.",
        )
    return fn(ctx, client=client, on_event=on_event)


__all__ = [
    "RUNNERS",
    "run_backend",
    "run_coder_agent",
    "run_data_modeling",
    "run_frontend",
    "run_named_agent",
    "run_orchestrator",
    "run_product_architect",
    "run_qa",
    "run_reconciler",
    "run_refactoring",
    "run_web_fetching",
]
