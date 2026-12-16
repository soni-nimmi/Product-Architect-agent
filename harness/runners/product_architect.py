"""Product Architect + Designer runner: writes the Product PRD only."""

from __future__ import annotations

from typing import Any, Callable

from harness.contract import AgentResult, RunContext

from .prd_agent import run_prd_agent

EventFn = Callable[[dict[str, Any]], None]


def run_product_architect(
    ctx: RunContext,
    *,
    client: Any | None = None,
    on_event: EventFn | None = None,
) -> AgentResult:
    return run_prd_agent("product-architect-designer", ctx, client=client, on_event=on_event)
