"""Temporal worker for the agent pipeline.

    export TEMPORAL_HOST=localhost:7233
    export AGENT_WORKSPACE=...   # optional default for activities
    export OPENROUTER_API_KEY=... # or ANTHROPIC_API_KEY
    python -m harness.temporal.worker
"""

from __future__ import annotations

import asyncio
import os
from concurrent.futures import ThreadPoolExecutor

from temporalio.worker import Worker

from harness.temporal.activities import (
    collect_prd,
    emit_pipeline_event,
    mark_idle_agents,
    pipeline_bootstrap,
    record_skip,
    reopen_agent,
    resolve_follow_on_activity,
    run_named_agent_activity,
    save_stage_activity,
)
from harness.temporal.client import TASK_QUEUE, connect_client
from harness.temporal.workflow import AgentWorkflow, RunWorkflow


async def run_worker() -> None:
    client = await connect_client()
    # Sync activities (LLM + tools) need a thread pool.
    executor = ThreadPoolExecutor(max_workers=int(os.environ.get("TEMPORAL_ACTIVITY_THREADS", "4")))
    worker = Worker(
        client,
        task_queue=TASK_QUEUE,
        workflows=[RunWorkflow, AgentWorkflow],
        activities=[
            pipeline_bootstrap,
            run_named_agent_activity,
            resolve_follow_on_activity,
            save_stage_activity,
            emit_pipeline_event,
            mark_idle_agents,
            reopen_agent,
            collect_prd,
            record_skip,
        ],
        activity_executor=executor,
    )
    print(f"Temporal worker listening on queue={TASK_QUEUE} host={os.environ.get('TEMPORAL_HOST')}")
    await worker.run()


def main() -> None:
    if not os.environ.get("TEMPORAL_HOST"):
        os.environ.setdefault("TEMPORAL_HOST", "localhost:7233")
    asyncio.run(run_worker())


if __name__ == "__main__":
    main()
