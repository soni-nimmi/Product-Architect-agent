# Multi-agent coding system

Prompts, tools and skills for a team of coding agents. No harness yet.

## Setup

This repo uses a git submodule (`vendor/impeccable`, from https://github.com/pbakaus/impeccable).

```bash
git clone --recurse-submodules <repo-url>
# or, in an existing clone:
git submodule update --init --depth 1 vendor/impeccable
```

Without the submodule, loading the frontend agent's skills fails on purpose (`SkillError`).

## Layout

- `prompts/`: agent system prompts
- `agent_tools/`: `read_file`, `write_file`, `web_search`, `ast_outline`, `ast_edit` (Python), plus `skills.py` (always-on skills)
- `harness/`: minimal agent loop (`loop.py`), prompt loader, and the coder agent (`coder.py`)
- `agents/<agent>/skills.json`: skills an agent must load on every run
- `vendor/impeccable/`: design skill (git submodule, pinned to a commit)
- `PROMPT_LOG.md`, `DECISIONS.md`: every prompt and every decision

## Always-on skills

The harness must append `build_skill_prompt("frontend")` to the frontend agent's system
prompt on every run. That injects impeccable's SKILL.md in code, so the agent cannot run
without it. Reference files open with `read_file` at `skill:impeccable/reference/<file>`.

## Running the coder agent

```bash
export ANTHROPIC_API_KEY=...
export AGENT_WORKSPACE=/path/to/project   # the only folder the agent can read or write
python -m harness.coder reconciled/spec.md
```

The coder reads the spec, writes code and tests, and edits existing Python by symbol with
`ast_edit`. It cannot run code or tests (no shell tool yet). The orchestrator
(`prompts/orchestrator-agent.md`) is a prompt only; it has no runner yet.

## Tests

```bash
pip install -r requirements.txt
python -m pytest tests
```

## Updating impeccable

```bash
git -C vendor/impeccable fetch --depth 1 origin main
git -C vendor/impeccable checkout FETCH_HEAD
git add vendor/impeccable && git commit -m "Bump impeccable"
```
