"""Temporal client helpers for starting / signaling the agent pipeline."""

from __future__ import annotations

import asyncio
import os
from pathlib import Path
from typing import Any

from temporalio.client import Client, WorkflowHandle

from harness.checkpoints import new_run_id
from harness.llm_client import default_model

TASK_QUEUE = os.environ.get("TEMPORAL_TASK_QUEUE", "agent-pipeline")
TEMPORAL_HOST = os.environ.get("TEMPORAL_HOST", "")
TEMPORAL_NAMESPACE = os.environ.get("TEMPORAL_NAMESPACE", "default")


def temporal_enabled() -> bool:
    """True when TEMPORAL_HOST is set (e.g. localhost:7233)."""
    return bool(TEMPORAL_HOST.strip())


async def connect_client() -> Client:
    host = TEMPORAL_HOST.strip() or "localhost:7233"
    return await Client.connect(host, namespace=TEMPORAL_NAMESPACE)


async def start_pipeline_workflow(
    *,
    user_message: str,
    workspace: Path | str,
    run_id: str | None = None,
    model: str | None = None,
    max_turns: int = 12,
    max_tokens: int = 2500,
    resume: bool = False,
) -> tuple[str, WorkflowHandle]:
    """Start RunWorkflow (stages + one child AgentWorkflow per agent); workflow id == run_id."""
    from harness.temporal.workflow import RunWorkflow

    run_id = run_id or new_run_id()
    client = await connect_client()
    handle = await client.start_workflow(
        RunWorkflow.run,
        {
            "user_message": user_message,
            "workspace": str(workspace),
            "run_id": run_id,
            "model": model or default_model(),
            "max_turns": max_turns,
            "max_tokens": max_tokens,
            "resume": resume,
        },
        id=run_id,
        task_queue=TASK_QUEUE,
    )
    return run_id, handle


async def resume_pipeline_workflow(run_id: str) -> WorkflowHandle:
    """Signal a paused workflow to continue after billing top-up."""
    from harness.temporal.workflow import RunWorkflow

    client = await connect_client()
    handle = client.get_workflow_handle(run_id)
    await handle.signal(RunWorkflow.resume_after_billing)
    return handle


async def query_pipeline_snapshot(run_id: str, timeout: float = 5.0) -> dict[str, Any]:
    from harness.temporal.workflow import RunWorkflow

    client = await connect_client()
    handle = client.get_workflow_handle(run_id)
    try:
        # A query needs a live worker. Without one it waits until the RPC deadline.
        return await asyncio.wait_for(handle.query(RunWorkflow.snapshot), timeout=timeout)
    except asyncio.TimeoutError as exc:
        raise RuntimeError("No worker answered. Start the worker to see live status.") from exc



async def signal_run(run_id: str, signal: str, *args: str) -> WorkflowHandle:
    """Send retry_agent(name), skip_agent(name) or stop to a run."""
    if signal not in ("retry_agent", "skip_agent", "stop", "resume_after_billing"):
        raise ValueError(f"Unknown run signal: {signal}")
    client = await connect_client()
    handle = client.get_workflow_handle(run_id)
    await handle.signal(signal, *args)
    return handle


async def retry_agent(run_id: str, agent_id: str) -> WorkflowHandle:
    return await signal_run(run_id, "retry_agent", agent_id)


async def skip_agent(run_id: str, agent_id: str) -> WorkflowHandle:
    return await signal_run(run_id, "skip_agent", agent_id)


async def stop_run(run_id: str) -> WorkflowHandle:
    return await signal_run(run_id, "stop")


async def resume_or_restart_workflow(run_id: str, workspace: Path | str) -> WorkflowHandle:
    """Signal a paused run; if the workflow already closed, start it again from its checkpoint."""
    try:
        return await resume_pipeline_workflow(run_id)
    except Exception as exc:
        if "already completed" not in str(exc) and "not found" not in str(exc).lower():
            raise
        from harness.checkpoints import CheckpointStore

        stage = CheckpointStore(Path(workspace), run_id).load_stage()
        if stage is None:
            raise
        _, handle = await start_pipeline_workflow(
            user_message=stage.get("user_message") or "",
            workspace=workspace, run_id=run_id, resume=True,
        )
        return handle
