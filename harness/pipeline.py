"""Multi-agent stage machine with disk checkpoints (pre-Temporal).

Runs agents via harness.runners.RUNNERS. Stage state lives under
live/runs/<run_id>/stage.json so a paused or killed process can resume
without re-running completed agents.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Callable

from harness.checkpoints import CheckpointStore, new_run_id
from harness.contract import AgentResult, RunContext
from harness.llm_client import default_model
from harness.runners import RUNNERS  # mutated in tests; same object as runners.RUNNERS
from harness.runners import run_named_agent
from harness.runners._common import ensure_architecture
from harness.stage_logic import (
    resolve_follow_on as _resolve_follow_on,
    wants_code as _wants_code,
)

EventFn = Callable[[dict[str, Any]], None]

AGENT_ROSTER = [
    {"id": "orchestrator", "label": "Orchestrator", "role": "Reconcile & route"},
    {"id": "product-architect-designer", "label": "Product Architect", "role": "Product PRD"},
    {"id": "web-fetching", "label": "Web Fetching", "role": "Integration PRD"},
    {"id": "data-modeling", "label": "Data Modeling", "role": "Data PRD"},
    {"id": "backend", "label": "Backend", "role": "Backend PRD"},
    {"id": "frontend", "label": "Frontend", "role": "Frontend PRD"},
    {"id": "qa", "label": "QA", "role": "Test PRD"},
    {"id": "refactoring", "label": "Refactoring", "role": "Refactoring PRD"},
    {"id": "reconciler", "label": "Reconciler", "role": "Merge PRDs"},
    {"id": "coder", "label": "Coder", "role": "Write code"},
]

def _emit(on_event: EventFn | None, event: dict[str, Any]) -> None:
    if on_event:
        on_event(event)


def _save_stage(
    store: CheckpointStore,
    *,
    user_message: str,
    completed: list[str],
    pending: list[str],
    current_agent: str | None,
    status: str,
    summary: str = "",
) -> None:
    store.save_stage({
        "user_message": user_message,
        "completed_agents": list(completed),
        "pending_agents": list(pending),
        "current_agent": current_agent,
        "status": status,
        "summary": summary,
    })


def run_live_pipeline(
    user_message: str,
    *,
    workspace: Path,
    client: Any | None = None,
    model: str | None = None,
    max_turns: int = 12,
    max_tokens: int = 2500,
    on_event: EventFn | None = None,
    run_id: str | None = None,
    resume: bool = False,
) -> dict[str, Any]:
    """Execute the agent stage machine; returns a summary dict for the UI."""
    workspace = Path(workspace)
    workspace.mkdir(parents=True, exist_ok=True)
    ensure_architecture(workspace)

    run_id = run_id or new_run_id()
    store = CheckpointStore(workspace, run_id)
    model_name = model or default_model()
    # client may be a stub in tests; only build a real one when runners need it
    api = client

    _emit(on_event, {
        "type": "session",
        "roster": AGENT_ROSTER,
        "model": model_name,
        "workspace": str(workspace),
        "run_id": run_id,
        "resume": resume,
    })

    completed: list[str] = []
    pending: list[str] = []
    current_agent: str | None = None
    results: dict[str, AgentResult] = {}
    final_bits: list[str] = []
    message = user_message

    if resume:
        stage = store.load_stage()
        if stage is None:
            _emit(on_event, {
                "type": "error",
                "message": f"No stage checkpoint for run_id={run_id}",
            })
            return {
                "summary": f"No stage checkpoint for run_id={run_id}",
                "status": "failed",
                "run_id": run_id,
                "agents": {},
            }
        message = stage.get("user_message") or user_message
        completed = list(stage.get("completed_agents") or [])
        pending = list(stage.get("pending_agents") or [])
        current_agent = stage.get("current_agent")
        if current_agent and current_agent not in pending:
            pending = [current_agent, *[p for p in pending if p != current_agent]]
    else:
        pending = ["orchestrator"]
        _save_stage(
            store,
            user_message=message,
            completed=completed,
            pending=pending,
            current_agent=None,
            status="in_progress",
        )

    while pending:
        agent_id = pending.pop(0)
        current_agent = agent_id
        # Only the first agent in a resumed pipeline invocation continues mid-turn.
        resume_agent = bool(resume)
        resume = False
        _save_stage(
            store,
            user_message=message,
            completed=completed,
            pending=pending,
            current_agent=current_agent,
            status="in_progress",
        )

        ctx = RunContext(
            run_id=run_id,
            workspace=workspace,
            agent_id=agent_id,
            user_message=message,
            model=model_name,
            max_turns=max_turns,
            max_tokens=max_tokens,
            resume=resume_agent,
        )

        result = run_named_agent(agent_id, ctx, client=api, on_event=on_event)
        results[agent_id] = result
        if result.final_text:
            final_bits.append(result.final_text)

        if result.status == "paused_billing":
            _save_stage(
                store,
                user_message=message,
                completed=completed,
                pending=pending,
                current_agent=agent_id,
                status="paused_billing",
                summary=result.final_text,
            )
            _emit(on_event, {
                "type": "pipeline_paused",
                "run_id": run_id,
                "agent": agent_id,
                "reason": "billing",
                "message": (
                    "Paused: provider billing/credits exhausted. "
                    "Add credits, then Resume with this run_id."
                ),
            })
            return {
                "summary": result.final_text or "Paused for billing.",
                "status": "paused_billing",
                "run_id": run_id,
                "agents": {
                    k: {"stop_reason": v.stop_reason, "turns": v.turns,
                        "status": v.status, "tools": len(v.tool_calls)}
                    for k, v in results.items()
                },
            }

        if result.status != "completed":
            _save_stage(
                store,
                user_message=message,
                completed=completed,
                pending=pending,
                current_agent=agent_id,
                status="failed",
                summary=result.final_text,
            )
            _emit(on_event, {
                "type": "pipeline_done",
                "run_id": run_id,
                "agents": sorted(results),
                "status": "failed",
                "summary": (result.final_text or result.stop_reason)[:4000],
            })
            return {
                "summary": result.final_text or f"Agent {agent_id} failed: {result.stop_reason}",
                "status": "failed",
                "run_id": run_id,
                "agents": {
                    k: {"stop_reason": v.stop_reason, "turns": v.turns,
                        "status": v.status, "tools": len(v.tool_calls)}
                    for k, v in results.items()
                },
            }

        completed.append(agent_id)
        if agent_id == "orchestrator":
            for nxt in _resolve_follow_on(workspace, message, completed):
                if nxt not in pending:
                    pending.append(nxt)

        _save_stage(
            store,
            user_message=message,
            completed=completed,
            pending=pending,
            current_agent=None,
            status="in_progress" if pending else "completed",
        )

    triggered = set(results) | set(completed)
    for entry in AGENT_ROSTER:
        if entry["id"] not in triggered:
            _emit(on_event, {
                "type": "agent_idle",
                "agent": entry["id"],
                "reason": "Not selected for this request",
            })

    summary = "\n\n---\n\n".join(b for b in final_bits if b.strip()) or (
        "Agents finished without a final text reply. Check the live timeline."
    )
    _save_stage(
        store,
        user_message=message,
        completed=completed,
        pending=[],
        current_agent=None,
        status="completed",
        summary=summary[:2000],
    )
    _emit(on_event, {
        "type": "pipeline_done",
        "run_id": run_id,
        "agents": sorted(triggered),
        "status": "completed",
        "summary": summary[:4000],
    })
    return {
        "summary": summary,
        "status": "completed",
        "run_id": run_id,
        "agents": {
            k: {"stop_reason": v.stop_reason, "turns": v.turns,
                "status": v.status, "tools": len(v.tool_calls)}
            for k, v in results.items()
        },
    }
