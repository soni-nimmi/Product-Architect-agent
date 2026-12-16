"""Temporal activities — thin wrappers around existing runners / checkpoints."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from temporalio import activity

from harness.checkpoints import CheckpointStore
from harness.contract import RunContext
from harness.llm_client import default_model
from harness.pipeline import AGENT_ROSTER
from harness.runners import run_named_agent
from harness.runners._common import ensure_architecture
from harness.stage_logic import resolve_follow_on
from harness.temporal.events import append_event


def _emit_file(workspace: str, run_id: str, event: dict[str, Any]) -> None:
    append_event(workspace, run_id, event)


@activity.defn(name="pipeline_bootstrap")
def pipeline_bootstrap(payload: dict[str, Any]) -> dict[str, Any]:
    """Ensure workspace + architecture; emit session event; init or load stage."""
    workspace = Path(payload["workspace"])
    run_id = str(payload["run_id"])
    user_message = str(payload["user_message"])
    resume = bool(payload.get("resume"))
    model = payload.get("model") or default_model()

    workspace.mkdir(parents=True, exist_ok=True)
    ensure_architecture(workspace)
    store = CheckpointStore(workspace, run_id)

    _emit_file(str(workspace), run_id, {
        "type": "session",
        "roster": AGENT_ROSTER,
        "model": model,
        "workspace": str(workspace),
        "run_id": run_id,
        "resume": resume,
        "backend": "temporal",
    })

    completed: list[str] = []
    pending: list[str] = []
    current_agent: str | None = None
    message = user_message

    if resume:
        stage = store.load_stage()
        if stage is None:
            err = {"type": "error", "message": f"No stage checkpoint for run_id={run_id}"}
            _emit_file(str(workspace), run_id, err)
            return {
                "ok": False,
                "error": err["message"],
                "user_message": message,
                "completed": [],
                "pending": [],
                "current_agent": None,
                "model": model,
            }
        message = stage.get("user_message") or user_message
        completed = list(stage.get("completed_agents") or [])
        pending = list(stage.get("pending_agents") or [])
        current_agent = stage.get("current_agent")
        if current_agent and current_agent not in pending:
            pending = [current_agent, *[p for p in pending if p != current_agent]]
    else:
        pending = ["orchestrator"]
        store.save_stage({
            "user_message": message,
            "completed_agents": completed,
            "pending_agents": pending,
            "current_agent": None,
            "status": "in_progress",
        })

    return {
        "ok": True,
        "user_message": message,
        "completed": completed,
        "pending": pending,
        "current_agent": current_agent,
        "model": model,
        "workspace": str(workspace),
        "run_id": run_id,
    }


@activity.defn(name="run_named_agent_activity")
def run_named_agent_activity(payload: dict[str, Any]) -> dict[str, Any]:
    """Run one agent; events go to events.jsonl. Returns AgentResult.to_dict()."""
    workspace = Path(payload["workspace"])
    run_id = str(payload["run_id"])
    agent_id = str(payload["agent_id"])
    store = CheckpointStore(workspace, run_id)

    # Parallel children do not write stage.json (RunWorkflow does, after each stage).
    if "completed" in payload or "pending" in payload:
        store.save_stage({
            "user_message": payload["user_message"],
            "completed_agents": list(payload.get("completed") or []),
            "pending_agents": list(payload.get("pending") or []),
            "current_agent": agent_id,
            "status": "in_progress",
        })
    if payload.get("fresh"):
        store.clear_turn(agent_id)

    def on_event(event: dict[str, Any]) -> None:
        event = {**event, "run_id": run_id}
        _emit_file(str(workspace), run_id, event)
        activity.heartbeat(event.get("type"))

    ctx = RunContext(
        run_id=run_id,
        workspace=workspace,
        agent_id=agent_id,
        user_message=str(payload["user_message"]),
        model=payload.get("model"),
        max_turns=int(payload.get("max_turns") or 12),
        max_tokens=int(payload.get("max_tokens") or 2500),
        resume=bool(payload.get("resume")),
        input_paths=list(payload.get("input_paths") or []),
    )
    try:
        result = run_named_agent(agent_id, ctx, on_event=on_event)
    except Exception as exc:
        # Never let an agent crash kill the workflow silently: report it as a failed
        # result so the workflow records the stage and emits pipeline_done / error.
        from harness.contract import AgentResult, classify_exception

        err_class = classify_exception(exc)
        message = f"{type(exc).__name__}: {exc}"
        on_event({"type": "error", "agent": agent_id, "message": message})
        status = "paused_billing" if err_class == "billing" else "failed"
        result = AgentResult(
            agent_id=agent_id,
            status=status,  # type: ignore[arg-type]
            stop_reason="paused_billing" if status == "paused_billing" else f"error:{err_class}",
            turns=0,
            final_text=message,
            error_class=err_class,
        )
    return result.to_dict()


@activity.defn(name="resolve_follow_on_activity")
def resolve_follow_on_activity(payload: dict[str, Any]) -> list[str]:
    return resolve_follow_on(
        payload["workspace"],
        payload["user_message"],
        list(payload.get("completed") or []),
    )


@activity.defn(name="save_stage_activity")
def save_stage_activity(payload: dict[str, Any]) -> dict[str, Any]:
    store = CheckpointStore(Path(payload["workspace"]), str(payload["run_id"]))
    stage = {
        "user_message": payload["user_message"],
        "completed_agents": list(payload.get("completed") or []),
        "pending_agents": list(payload.get("pending") or []),
        "current_agent": payload.get("current_agent"),
        "status": payload.get("status") or "in_progress",
        "summary": payload.get("summary") or "",
    }
    store.save_stage(stage)
    return stage


@activity.defn(name="emit_pipeline_event")
def emit_pipeline_event(payload: dict[str, Any]) -> None:
    event = dict(payload.get("event") or {})
    _emit_file(str(payload["workspace"]), str(payload["run_id"]), event)


@activity.defn(name="mark_idle_agents")
def mark_idle_agents(payload: dict[str, Any]) -> None:
    triggered = set(payload.get("triggered") or [])
    workspace = str(payload["workspace"])
    run_id = str(payload["run_id"])
    for entry in AGENT_ROSTER:
        if entry["id"] not in triggered:
            _emit_file(workspace, run_id, {
                "type": "agent_idle",
                "agent": entry["id"],
                "reason": "Not selected for this request",
                "run_id": run_id,
            })


RESUMABLE_TURN_STATES = ("in_progress", "paused_billing")


@activity.defn(name="reopen_agent")
def reopen_agent(payload: dict[str, Any]) -> dict[str, Any]:
    """Decide how to retry a failed agent: continue its saved state or start fresh.

    A saved turn that stopped mid-run (in_progress or paused_billing) is continued.
    A finished turn (failed, max_turns, missing PRD) cannot make progress again, so
    its saved messages are cleared and the agent starts over.
    """
    store = CheckpointStore(Path(payload["workspace"]), str(payload["run_id"]))
    agent_id = str(payload["agent_id"])
    saved = store.load_turn(agent_id)
    if saved and saved.get("status") in RESUMABLE_TURN_STATES:
        return {"resume": True, "fresh": False, "from_turn": saved.get("turn")}
    store.clear_turn(agent_id)
    return {"resume": False, "fresh": True, "from_turn": 0}


@activity.defn(name="collect_prd")
def collect_prd(payload: dict[str, Any]) -> dict[str, Any]:
    """Snapshot a finished agent's PRD into live/runs/<run_id>/prds/<name>.v<N>.md."""
    from agent_tools import PRD_OUTPUTS

    workspace = Path(payload["workspace"])
    run_id = str(payload["run_id"])
    agent_id = str(payload["agent_id"])
    rel = PRD_OUTPUTS.get(agent_id)
    if rel is None or not (workspace / rel).is_file():
        return {"collected": False, "path": rel}
    dest_dir = CheckpointStore(workspace, run_id).root / "prds"
    dest_dir.mkdir(parents=True, exist_ok=True)
    stem = Path(rel).stem
    version = len(list(dest_dir.glob(f"{stem}.v*.md"))) + 1
    dest = dest_dir / f"{stem}.v{version}.md"
    dest.write_bytes((workspace / rel).read_bytes())
    return {"collected": True, "path": rel, "artifact": dest.relative_to(workspace).as_posix(),
            "version": version}


@activity.defn(name="record_skip")
def record_skip(payload: dict[str, Any]) -> dict[str, Any]:
    """Remember an agent the user chose to skip, so the reconciler logs it as a gap."""
    workspace = Path(payload["workspace"])
    agent_id = str(payload["agent_id"])
    reason = str(payload.get("reason") or "failed and was skipped by the user")
    path = workspace / "live" / "skipped-agents.md"
    path.parent.mkdir(parents=True, exist_ok=True)
    existing = path.read_text(encoding="utf-8") if path.is_file() else (
        "# Skipped agents\n\nThese agents did not write a PRD. Log each as a gap.\n\n"
    )
    line = f"- {agent_id}: {reason}\n"
    if line not in existing:
        path.write_text(existing + line, encoding="utf-8")
    return {"path": "live/skipped-agents.md", "agent_id": agent_id}
