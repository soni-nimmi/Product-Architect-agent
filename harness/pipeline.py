"""Stage-machine multi-agent pipeline with disk checkpoints (pre-Temporal).

Runs agents as discrete runners. Stage state lives under
``live/runs/<run_id>/stage.json``; each agent also writes turn checkpoints.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any, Callable

from .checkpoints import CheckpointStore, new_run_id
from .contract import AgentResult, RunContext
from .llm_client import default_client, default_model
from .runners import RUNNERS, run_named_agent
from .runners._common import ensure_architecture

EventFn = Callable[[dict[str, Any]], None]

AGENT_ROSTER = [
    {"id": "orchestrator", "label": "Orchestrator", "role": "Reconcile & route"},
    {"id": "product-architect-designer", "label": "Product Architect", "role": "Brief & UX"},
    {"id": "data-modeling", "label": "Data Modeling", "role": "SQL & schema"},
    {"id": "backend", "label": "Backend", "role": "APIs & services"},
    {"id": "frontend", "label": "Frontend", "role": "UI & UX"},
    {"id": "coder", "label": "Coder", "role": "Write code"},
    {"id": "qa", "label": "QA", "role": "Tests"},
]

# Default order when the orchestrator plan is thin.
_DEFAULT_CODE_STAGES = [
    "product-architect-designer",
    "data-modeling",
    "backend",
    "frontend",
    "coder",
    "qa",
]

def _wants_code(text: str) -> bool:
    t = text.lower()
    if re.search(r"\b(do not|don't|dont|no need to)\b.{0,40}\b(code|implement|build)\b", t):
        return False
    keys = (
        "build", "implement", "write code", "write a function", "create a function",
        "python", "function", "api", "endpoint", "script", "write tests",
        "hello", "greet", "booking", "app",
    )
    return any(k in t for k in keys)


def _emit(on_event: EventFn | None, event: dict[str, Any]) -> None:
    if on_event:
        on_event(event)


def _parse_plan_agents(workspace: Path) -> list[str]:
    plan_path = workspace / "live" / "plan.md"
    if not plan_path.is_file():
        return []
    text = plan_path.read_text(encoding="utf-8").lower()
    ordered: list[str] = []
    # Prefer explicit ids in plan bullets.
    for aid in (
        "product-architect-designer",
        "data-modeling",
        "backend",
        "frontend",
        "coder",
        "qa",
    ):
        if aid in text and aid not in ordered:
            ordered.append(aid)
    # Fuzzy labels
    fuzzy = [
        ("architect", "product-architect-designer"),
        ("data model", "data-modeling"),
        ("schema", "data-modeling"),
        ("backend", "backend"),
        ("frontend", "frontend"),
        ("coder", "coder"),
        ("implement", "coder"),
        ("qa", "qa"),
        ("test", "qa"),
    ]
    for needle, aid in fuzzy:
        if needle in text and aid not in ordered:
            ordered.append(aid)
    return [a for a in ordered if a in RUNNERS]


def _default_pending(user_message: str) -> list[str]:
    if _wants_code(user_message):
        return list(_DEFAULT_CODE_STAGES)
    return []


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
    """Execute the agent stage machine; returns a summary for the chat bubble."""
    workspace = Path(workspace)
    workspace.mkdir(parents=True, exist_ok=True)
    ensure_architecture(workspace)

    api = client or default_client()
    model_name = model or default_model()
    rid = run_id or new_run_id()
    store = CheckpointStore(workspace, rid)

    completed: list[str] = []
    pending: list[str] = []
    results: dict[str, AgentResult] = {}
    final_bits: list[str] = []

    if resume:
        stage = store.load_stage()
        if stage is None:
            raise ValueError(f"No stage checkpoint for run_id={rid}")
        user_message = stage.get("user_message") or user_message
        completed = list(stage.get("completed_agents") or [])
        pending = list(stage.get("pending_agents") or [])
        # Re-queue the agent that paused on billing.
        paused = stage.get("current_agent")
        if paused and paused not in pending and paused not in completed:
            pending = [paused] + pending
        _emit(on_event, {
            "type": "session",
            "roster": AGENT_ROSTER,
            "model": model_name,
            "workspace": str(workspace),
            "run_id": rid,
            "resumed": True,
        })
    else:
        _emit(on_event, {
            "type": "session",
            "roster": AGENT_ROSTER,
            "model": model_name,
            "workspace": str(workspace),
            "run_id": rid,
            "resumed": False,
        })
        store.save_stage({
            "status": "running",
            "user_message": user_message,
            "completed_agents": [],
            "pending_agents": ["orchestrator"],
            "current_agent": "orchestrator",
            "handoff_paths": [],
        })
        pending = ["orchestrator"]

    def save_stage(*, status: str, current: str | None = None) -> None:
        store.save_stage({
            "status": status,
            "user_message": user_message,
            "completed_agents": list(completed),
            "pending_agents": list(pending),
            "current_agent": current,
            "handoff_paths": [
                "live/plan.md",
                "live/prd.md",
                "reconciled/spec.md",
            ],
            "agents": {k: v.to_dict() for k, v in results.items()},
        })

    def run_one(agent_id: str) -> AgentResult:
        turn = store.load_turn(agent_id) or {}
        ctx = RunContext(
            run_id=rid,
            workspace=workspace,
            agent_id=agent_id,
            user_message=user_message,
            model=model_name,
            max_turns=max_turns,
            max_tokens=max_tokens,
            # Only resume an agent that actually paused; never replay completed agents.
            resume=turn.get("status") == "paused_billing",
        )
        save_stage(status="running", current=agent_id)
        return run_named_agent(agent_id, ctx, client=api, on_event=on_event)

    def handle_result(agent_id: str, result: AgentResult) -> dict[str, Any] | None:
        """Return early pipeline summary if paused/failed; else None to continue."""
        results[agent_id] = result
        if result.final_text:
            final_bits.append(result.final_text)
        if result.status == "paused_billing":
            if agent_id not in pending:
                pending.insert(0, agent_id)
            save_stage(status="paused_billing", current=agent_id)
            _emit(on_event, {
                "type": "pipeline_paused",
                "run_id": rid,
                "agent": agent_id,
                "reason": "billing",
                "summary": (
                    f"Paused on {agent_id}: provider billing/credits. "
                    f"Resume run_id={rid} after topping up."
                ),
            })
            return _summary(rid, final_bits, results, status="paused_billing")
        if result.status != "completed":
            save_stage(status="failed", current=agent_id)
            _emit(on_event, {
                "type": "pipeline_done",
                "run_id": rid,
                "agents": sorted(results),
                "summary": result.final_text or result.stop_reason,
                "status": "failed",
            })
            return _summary(rid, final_bits, results, status="failed")
        completed.append(agent_id)
        save_stage(status="running", current=None)
        return None

    # ---- orchestrator first when not yet completed ----
    if "orchestrator" not in completed:
        if "orchestrator" in pending:
            pending = [p for p in pending if p != "orchestrator"]
        early = handle_result("orchestrator", run_one("orchestrator"))
        if early is not None:
            return early
        if not pending:
            pending = _parse_plan_agents(workspace) or _default_pending(user_message)
        pending = [p for p in pending if p not in completed]
        save_stage(status="running", current=None)

    if not pending and "orchestrator" in completed:
        pending = _parse_plan_agents(workspace) or _default_pending(user_message)
        pending = [p for p in pending if p not in completed]

    while pending:
        agent_id = pending.pop(0)
        if agent_id in completed:
            continue
        if agent_id not in RUNNERS:
            _emit(on_event, {
                "type": "agent_idle",
                "agent": agent_id,
                "reason": f"No runner for '{agent_id}'",
            })
            continue
        early = handle_result(agent_id, run_one(agent_id))
        if early is not None:
            return early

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
    save_stage(status="completed", current=None)
    _emit(on_event, {
        "type": "pipeline_done",
        "run_id": rid,
        "agents": sorted(triggered),
        "summary": summary[:4000],
        "status": "completed",
    })
    return _summary(rid, final_bits, results, status="completed")


def _summary(
    run_id: str,
    final_bits: list[str],
    results: dict[str, AgentResult],
    *,
    status: str,
) -> dict[str, Any]:
    summary = "\n\n---\n\n".join(b for b in final_bits if b.strip()) or status
    return {
        "run_id": run_id,
        "status": status,
        "summary": summary,
        "agents": {
            k: {
                "status": v.status,
                "stop_reason": v.stop_reason,
                "turns": v.turns,
                "tools": len(v.tool_calls),
                "error_class": v.error_class,
            }
            for k, v in results.items()
        },
    }
