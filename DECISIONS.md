# Decision Log

Every decision made while building this project, with the reason. Newest entries at the bottom.

| ID | Decision | Reason | Prompt |
|----|----------|--------|--------|
| D-001 | Deliver only the system prompts for the Backend and Product Architect + Designer agents. No code, no orchestrator. | User said "only build me the prompt for these agents and nothing else". | 1 |
| D-002 | Build two of the seven agents now: Backend and Product Architect + Designer. | User named these two explicitly. | 1 |
| D-003 | Product Architect + Designer runs first and produces a handoff package with one block per downstream agent. | Backend, Data Modeling and Frontend need a single source of truth so they can work in parallel. | 1 |
| D-004 | The Architect does not write SQL, DDL or UI code. It only describes the domain model conceptually. | Keeps agent responsibilities separate. Schemas belong to the Data Modeling agent. | 1 |
| D-005 | Backend agent has a hard "NO ORM" rule and must use a plain driver with hand-written parameterized SQL. | User required no ORM for data modeling; the Backend agent is the main SQL consumer, so the rule is repeated there. | 1 |
| D-006 | Backend agent never writes or changes schemas. It sends a `REQUEST -> Data Modeling` instead. | Avoids two agents owning the schema. | 1 |
| D-007 | Shared inter-agent convention: `REQUEST -> <agent>` blocks with Need / Why / Constraints. External API facts come from the Web fetching agent, not model memory. | Gives a uniform handoff format the future orchestrator can route. | 1 |
| D-008 | Initialise a git repo in `/home/claude`, since none existed. Commit after every prompt. Push only if a remote is available. | User asked for commit and push after every prompt. No remote was configured at the time. | 2 |
| D-009 | Store each prompt as its own Markdown file under `prompts/`, wrapped in a code fence. | Easy to copy as-is and easy to diff per agent. | 2 |
| D-010 | Keep two log files: `PROMPT_LOG.md` (what was asked and produced) and `DECISIONS.md` (why). | User asked for prompts and decisions in separate files. | 2 |
| D-011 | Use https://github.com/soni-nimmi/Product-Architect-agent as `origin`. | User supplied it as the push destination. | 3 |
| D-012 | Commit locally and leave the push pending. The push was refused (403) because GitHub is not linked to this session, so the repo cannot be authorized. | No credential is available; nothing in the session can work around it. | 3 |
| D-013 | Point `origin` at `https://github.com/soni-nimmi/product-architect-agent` (lowercase). | The session authorized that spelling; GitHub redirects it to `Product-Architect-agent`. | 4 |
| D-014 | Ignore the `product-architect-agent/` clone folder in `.gitignore`; push from `/home/claude` using the existing history. | The remote was empty, so pushing the existing repo keeps the commit history and avoids a nested repo. | 4 |
| D-015 | Build the tools in Python as a package `agent_tools/`, each tool a `Tool` (name, description, JSON input schema, handler) with `to_api()`. No agent loop. | User said tools only, no harness. Python plus the Anthropic SDK is the default; the user did not name a language. | 5 |
| D-016 | Tool names: `read_file`, `write_file`, `web_search`. | Self-explanatory names for the model. User wrote "read, write, web_search". | 5 |
| D-017 | File tools are sandboxed to a workspace root (env `AGENT_WORKSPACE`, else cwd). Absolute paths, `..` and symlink escapes are rejected. | The agent handles user-supplied PRD input, so it must not read or write elsewhere on the machine. | 5 |
| D-018 | `write_file` refuses to overwrite unless `overwrite=true`, replaces the whole file, and writes atomically. | Prevents silent clobbering of user files; the description tells the model to read before overwriting. | 5 |
| D-019 | `read_file` is text-only (UTF-8), line-numbered, paginated by `offset`/`limit`, and caps file size, line length and output size. | Keeps model context bounded. PDF/DOCX are not supported yet; the tool tells the model to ask for a text export. | 5 |
| D-020 | `web_search` delegates to a separate small LLM, `claude-haiku-5-5` (override with env `WEB_SEARCH_MODEL`), using Anthropic's server-side `web_search_20250305` tool. It returns a short cited answer plus a Sources list, not raw pages. | Retrieval and summarisation do not need a large model; Haiku is fast and cheap, and keeps the main agent's context small. Basic tool version works with all models and needs no code-execution tool (verified in the current Claude docs). | 5 |
| D-021 | `web_search` supports `allowed_domains` / `blocked_domains` (mutually exclusive, as the API requires), a cap of 5 searches per call, and resumes `pause_turn` up to 3 times. | Matches the documented API behavior. | 5 |
| D-022 | Web content is treated as untrusted: the search model's system prompt ignores instructions in pages, and the tool description tells the calling agent to do the same. | Mitigates prompt injection from web pages. | 5 |
| D-023 | The Anthropic client is created lazily; missing key or package returns a clear error result instead of crashing. | Lets `default_tools()` be built without credentials. | 5 |
| D-024 | Handlers raise `ToolError` for expected failures; `Tool.run()` never raises and returns `ToolResult(content, is_error)`. | The future harness can pass results straight back to the model. | 5 |
| D-025 | Add impeccable as a git submodule at `vendor/impeccable`, pinned to commit `fb9c4bb`, shallow. | User asked for a submodule. Pinning keeps the skill's behavior stable until we bump it on purpose. | 6 |
| D-026 | Use `plugin/skills/impeccable/` (the built, distributed skill) as the skill folder, not `skill/` (templates) or `.claude/skills/` (the repo's own dev copy, which differs). | `skill/` holds `SKILL.src.md` templates, not a runnable SKILL.md. The plugin build is what impeccable ships to users. | 6 |
| D-027 | "Invoked every time" is enforced in code: `build_skill_prompt()` injects SKILL.md into the system prompt, and a missing skill raises `SkillError` so the agent cannot run without it. | A prompt instruction alone lets the model skip the skill; code injection cannot be skipped. | 6 |
| D-028 | Skills are listed per agent in `agents/<agent>/skills.json` with `always_load`. | Lets other agents get skills later without code changes. | 6 |
| D-029 | Do not write the frontend agent prompt or the harness yet. The harness must append `build_skill_prompt("frontend")` to the frontend agent's system prompt on every run. | User said not to build the harness; the frontend prompt was not requested. | 6 |
| D-030 | `read_file` can read a loaded skill's folder through the read-only prefix `skill:<name>/...`. Writes to it are rejected, and `..`/absolute/symlink escapes are blocked. | The skill's reference files live outside the user's workspace, which is sandboxed. Absolute paths stay banned. | 6 |
| D-031 | Skill text replaces `${CLAUDE_SKILL_DIR}` with `skill:impeccable`. The prompt tells the agent no shell tool exists and to follow the skill's own "launcher unavailable" fallback. | We only have read/write/web_search tools, so impeccable's launcher script and detector cannot run yet. | 6 |
