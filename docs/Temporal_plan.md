# Temporal integration

Durable multi-agent runs use Temporal when `TEMPORAL_HOST` is set. The in-process
stage machine in `harness/pipeline.py` remains the default (and is what unit
tests exercise without a Temporal server).

## Mapping

| Temporal concept | Code |
|---|---|
| Workflow | `harness.temporal.workflow.AgentPipelineWorkflow` |
| Activity per agent | `run_named_agent_activity` → `harness.runners.run_named_agent` |
| Inputs / outputs | `RunContext.to_dict()` / `AgentResult.to_dict()` |
| Heartbeat | activity heartbeats on each plan/act/observe event |
| Billing pause | workflow waits on signal `resume_after_billing` |
| Workflow id | `run_id` |
| Live UI events | `live/runs/<run_id>/events.jsonl` (SSE tails the file) |

## Run locally

Use **one** Python interpreter for the worker and the web UI, and make sure it has
everything in `requirements.txt` (`anthropic` and `temporalio`). A virtualenv that
is missing `anthropic` makes every agent activity fail at start.

```bash
pip install -r requirements.txt

# 1. Temporal server + UI (http://localhost:8088) — pick one:
docker compose -f docker-compose.temporal.yml up -d
# or, without Docker, the Temporal CLI dev server:
temporal server start-dev --port 7233 --ui-port 8088 --db-filename /tmp/temporal-agent.db

# 2. Worker (separate terminal)
export TEMPORAL_HOST=localhost:7233
export OPENROUTER_API_KEY=...   # or ANTHROPIC_API_KEY
export AGENT_WORKSPACE=$PWD/demos/live_ui_workspace
python -m harness.temporal.worker

# 3. Live UI (separate terminal) — same TEMPORAL_HOST
export TEMPORAL_HOST=localhost:7233
python webapp.py                # http://127.0.0.1:8765
```

Without `TEMPORAL_HOST`, `/api/chat` and `/api/resume` use the in-process pipeline
(disk checkpoints only).

## Resume after billing

1. Activity returns `paused_billing`; workflow emits `pipeline_paused` and waits.
2. UI **Resume** → `POST /api/resume` → signals `resume_after_billing`.
3. Workflow re-queues the same agent with `resume=True` (turn checkpoint).
