# Multi-agent coding system

Prompts, tools and skills for a team of coding agents. No harness yet.

## Setup

This repo uses a git submodule (`vendor/getdesign`, from https://github.com/MohtashamMurshid/getdesign).

```bash
git clone --recurse-submodules <repo-url>
# or, in an existing clone:
git submodule update --init --depth 1 vendor/getdesign
```

Without the submodule, loading the frontend agent's skills fails on purpose (`SkillError`).

## Layout

- `architecture.md`: **canonical app architecture** for everything agents generate (Celery+Redis tasks, backend module table, frontend tool rules)
- `prompts/`: agent system prompts
- `agent_tools/`: `read_file`, `write_file`, `web_search`, `graphify_build`, `find` (Graphify knowledge graph), `ast_outline`, `ast_edit` (Python), plus `skills.py` (always-on skills)
- `harness/`: agent loop with turn checkpoints (`loop.py`), `contract.py` / `checkpoints.py`, stage-machine pipeline, and `runners/` (one `run_*` per agent)
- `webapp.py` + `web/`: live ChatGPT-style demo UI (plan → act → observe) with **pause/resume by `run_id`** after billing crashes
- Optional **Temporal** durability: `harness/temporal/` workflow + activities; enable with `TEMPORAL_HOST` (see `docs/temporal-later.md`)
- `agents/<agent>/skills.json`: skills an agent must load on every run
- `vendor/getdesign/`: design.md skill (git submodule, pinned to a commit on `main`)
- `PROMPT_LOG.md`, `DECISIONS.md`: every prompt and every decision

## Always-on skills

The harness must append `build_skill_prompt("frontend")` to the frontend agent's system
prompt on every run. That injects getdesign's `SKILL.md` in code, so the agent cannot run
without it. Reference files open with `read_file` at `skill:getdesign/<file>`
(e.g. `skill:getdesign/TEMPLATE.md`).

## Live demo UI (plan → act → observe)

One-page ChatGPT-style UI that streams every triggered agent, tool call, and
plan/act/observe phase over SSE:

```bash
pip install -r requirements.txt
export OPENROUTER_API_KEY=...          # or ANTHROPIC_API_KEY
export CODER_MODEL=deepseek/deepseek-v4-pro
python webapp.py                       # http://127.0.0.1:8765
```

If a provider returns 402 / out-of-credits, the UI shows **Resume**. That calls `POST /api/resume` with the same `run_id`, skipping completed agents and continuing mid-turn from `live/runs/<run_id>/`.

## Running the coder agent

```bash
export ANTHROPIC_API_KEY=...              # or OPENROUTER_API_KEY (+ optional OPENROUTER_SSL_VERIFY=0)
export AGENT_WORKSPACE=/path/to/project   # the only folder the agent can read or write
# OpenRouter (default when ANTHROPIC_API_KEY is unset):
# export OPENROUTER_API_KEY=...
# export CODER_MODEL=deepseek/deepseek-v4-pro   # or z-ai/glm-5.3
python -m harness.coder reconciled/spec.md
# small live demo:
# export AGENT_WORKSPACE=$PWD/demos/live_greet
# python -m harness.coder prd.md --max-turns 20 --max-tokens 2500
```

The coder reads the spec, writes code and tests, and edits existing Python by symbol with
`ast_edit`. It cannot run code or tests (no shell tool yet). Every roster agent has a
runner under `harness/runners/` (`orchestrator`, `product-architect-designer`,
`data-modeling`, `backend`, `frontend`, `coder`, `qa`).

## Knowledge graph (Graphify)

Code discovery uses [Graphify](https://github.com/Graphify-Labs/graphify) (`pip install graphifyy`). **Every agent** gets `find` + `graphify_build` via `tools_for_agent(name)` / `shared_tools()`, and `system_prompt_for` always appends the shared Graphify tool block.

```bash
# or let any agent call find / graphify_build
graphify extract . --code-only
```

That writes `graphify-out/graph.json`. The `find` tool queries it (query / path / explain / def / callers / …) instead of grepping; it auto-builds if the graph is missing. Paths under `.graphifyignore` (e.g. `vendor/`) are skipped.

### Live watch (local)

Keep the graph fresh while you edit:

```bash
pip install -r requirements.txt   # includes watchdog
export GRAPHIFY_BACKEND=none GRAPHIFY_QUERY_LOG_DISABLE=1
graphify extract . --code-only    # bootstrap once
graphify watch .                  # rebuilds on code changes (Ctrl+C to stop)
```

Or: `./scripts/graphify-watch.sh`

## Tests

```bash
pip install -r requirements.txt
python -m pytest tests
```

## Updating getdesign

```bash
git -C vendor/getdesign fetch --depth 1 origin main
git -C vendor/getdesign checkout FETCH_HEAD
git add vendor/getdesign && git commit -m "Bump getdesign"
```
