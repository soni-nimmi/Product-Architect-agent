# Temporal integration (deferred)

This document records the intentional **non-implementation** of Temporal until
agent runners are durable on disk.

## Why wait

Temporal workflows should call **existing** runners as activities:

- `run_orchestrator` / `run_product_architect` / `run_data_modeling` /
  `run_backend` / `run_frontend` / `run_coder_agent` / `run_qa`
- Inputs: `RunContext` (JSON-serializable fields)
- Outputs: `AgentResult.to_dict()`

Stage + turn checkpoints under `live/runs/<run_id>/` already provide local
resume for billing crashes. Temporal will replace the in-process stage machine
in `harness/pipeline.py` without redesigning agents.

## Suggested mapping (future)

| Temporal concept | Current code |
|---|---|
| Workflow | `run_live_pipeline` stage machine |
| Activity per agent | `harness.runners.run_named_agent` |
| Activity heartbeat / cancel | turn checkpoints in `CheckpointStore` |
| Workflow id | `run_id` |

Do not add the Temporal SDK until pause/resume via `/api/resume` is proven in
production use.
