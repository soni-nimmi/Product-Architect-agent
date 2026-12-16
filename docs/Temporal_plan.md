# Temporal integration

Durable multi-agent runs use Temporal when `TEMPORAL_HOST` is set. The in-process
stage machine in `harness/pipeline.py` remains the default (and is what unit
tests exercise without a Temporal server).

## Mapping

| Temporal concept | Code |
|---|---|
| Run workflow (stages) | `harness.temporal.workflow.RunWorkflow` |
| Child workflow per agent | `harness.temporal.workflow.AgentWorkflow` (id `<run_id>:<agent>:<attempt>`) |
| Activity per agent | `run_named_agent_activity` → `harness.runners.run_named_agent` |
| Inputs / outputs | `RunContext.to_dict()` / `AgentResult.to_dict()` |
| Heartbeat | activity heartbeats on each plan/act/observe event |
| Billing pause | the child waits on signal `resume`; one `resume_after_billing` on the run passes it to every paused agent |
| Failed agent | run moves to `needs_attention`; signals `retry_agent(name)`, `skip_agent(name)`, `stop` |
| Workflow id | `run_id` |
| Live UI events | `live/runs/<run_id>/events.jsonl` (SSE tails the file) |

## The loop in steps (phase 1)

`harness/loop.py` is a thin `while` over `harness/steps.py`. All state is one `AgentState`
(messages, turn, calls, status), which converts to and from JSON.

| Step | Function | What it does |
|---|---|---|
| decide | `next_action(state)` | Pure. Returns `model`, `tools`, `max_turns` or `done` from the state alone |
| PLAN | `model_turn(state, env)` | One model call; does not change the state |
| apply | `apply_model_turn(state, result, env)` | Adds the reply, sets the status, saves on a finished state |
| ACT + OBSERVE | `run_tool(state, block, env)` | One tool call; records it in the state and the ledger |
| apply | `apply_tool_results(state, results, env)` | Adds the results and saves the turn |
| loop | `advance(state, env)` | One action; returns `False` when the agent is done |

Resume sources: the run store (`--run-id --resume`), one JSON file (`--state-file F --resume`),
or an `AgentState` object (`run_agent(state=...)`). A state that stopped in the middle of a tool
batch continues with the tools, because `next_action` reads the last message.

## Stages (phase 5)

`RunWorkflow` runs the stages from `harness/stage_table.py`. Agents in one stage run
at the same time, one child `AgentWorkflow` each. The next stage starts when all of them
are done.

| Stage | Agents |
|---|---|
| 0 | orchestrator (route) |
| 1 | product-architect-designer |
| 2 | web-fetching, data-modeling |
| 3 | backend, frontend |
| 4 | qa, refactoring |
| 5 | reconciler |
| 6 | coder |

- An agent that fails does not cancel its siblings. The run waits for the whole stage,
  then enters `needs_attention` and emits `pipeline_paused` with `reason: "attention"`.
- `retry_agent(name)` runs that agent alone. It continues the saved turn checkpoint when the
  turn stopped in the middle (`reopen_agent`), and starts fresh when the turn already ended.
- `skip_agent(name)` records the agent in `live/skipped-agents.md`; the reconciler logs it as a gap.
- `stop` ends the run (`status: "stopped"`) and reaches paused children.
- Each finished PRD is copied to `live/runs/<run_id>/prds/<name>.v<N>.md` (`collect_prd`).
- The query `snapshot` shows `status`, `stage`, `agents`, `needs_attention`, `paused_agents`.

Signals from Python: `harness.temporal.client.retry_agent / skip_agent / stop_run`.
The page controls for these signals are phase 6.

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

## The page and the server (phase 6)

The web server starts and watches `RunWorkflow`. It does not run agents.

- **Event log.** Every event is appended to `live/runs/<run_id>/events.jsonl`. `GET /api/runs/<id>/events?after=<offset>` tails it as SSE. Each batch carries an `id:` (byte offset), so a browser that reconnects with `Last-Event-ID` gets no repeats and no gaps. The stream stays open while a run is paused.
- **Status.** `GET /api/runs/<id>` returns the stage file, the workflow snapshot, a link to the run in the Temporal UI, and one link per agent attempt. If no worker answers within 5 seconds, it returns `workflow_error` and the page shows "Worker offline".
- **Controls.** `POST /api/runs/<id>/control` with `{action: resume | retry | skip | stop, agent?}`. Run ids must match `^[A-Za-z0-9_-]{4,64}$`.
- **Page.** A Run panel shows the status, a Retry / Skip row for each failed agent, Resume (credits) and Stop. `#run=<id>` in the URL re-attaches after a reload.
- **Worker.** `python -m harness.temporal.worker` is a separate process. Killing it loses no state; the run continues when a worker starts again.

Checked live (local Temporal, real worker and server, browser):

| Check | Result |
| --- | --- |
| Agent fails, page loads with `#run=<id>` | Panel shows "Needs attention" with Retry, Skip, Stop |
| Retry | New attempt starts, `control` event in the timeline |
| Skip | Run completes, chat input unlocks |
| Kill the worker, reload the page | "Worker offline" |
| Start the worker again | Same run shows "Needs attention" again, nothing lost |
| Stop (API) | Workflow status `stopped` |

Not checked live: the 402 "Paused" then Resume flow. The account had credits again, so no real 402 occurred. Unit tests cover it with a stub client that raises a 402.
