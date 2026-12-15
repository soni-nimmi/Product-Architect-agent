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
