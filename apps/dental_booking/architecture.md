# Application architecture conventions

Every app this multi-agent system produces must follow this document. Agents
(Product Architect, Backend, Frontend, Data Modeling, Coder, QA, Orchestrator)
treat it as a hard constraint: do not invent a parallel layout.

When a generated project includes an `architecture.md` of its own, it must be a
copy or specialization of **this** file (same module table, same task stack,
same frontend rules), not a competing design.

---

## Stack defaults

| Concern | Choice | Notes |
|---|---|---|
| API / HTTP | Prefer the stack named in the PRD; else FastAPI (Python) or the repo’s existing framework | One web framework per app |
| Persistence | Plain SQL driver + parameterized queries | **No ORM** (no SQLAlchemy ORM, Prisma, Django ORM, etc.) |
| Background **tasks** | **Celery + Redis** | Redis is the broker (and result backend unless the PRD says otherwise) |
| Auth secrets / config | Environment variables | Fail fast at startup if required vars are missing |
| Knowledge / discovery (agents) | Graphify `find` / `graphify_build` | Not part of the shipped app runtime unless the PRD asks for it |

### Tasks: Celery + Redis (mandatory)

- All asynchronous / deferred / scheduled work goes through **Celery**.
- **Redis** is the Celery broker. Use the same Redis for the result backend unless the PRD explicitly chooses another.
- Task modules live under `tasks/` (or `app/tasks/`). Tasks must be **idempotent**, retry-safe, and have explicit `autoretry_for` / `max_retries` (or equivalent) where failures are transient.
- HTTP handlers and services **enqueue** work (`delay` / `apply_async`); they do not run long jobs inline.
- Provide a documented way to run the worker locally, e.g. `celery -A app.celery_app worker -l info`, plus Redis via Docker Compose or an equivalent.
- Do not introduce RQ, Dramatiq, Huey, ARQ, or ad-hoc background threads for product tasks unless the PRD explicitly overrides this document.

---

## Backend module responsibilities

Layering (dependencies point inward):

```text
transport / handlers  →  services  →  repositories (SQL)  →  database
                              ↘
                            tasks (Celery)  →  Redis broker
```

| Module / package | Owns | Must not |
|---|---|---|
| `api/` or `routes/` / handlers | HTTP adapters: parse request, authz gate, call one service, map errors to the API error model, return responses | Business rules; raw SQL; Celery implementation details beyond enqueue |
| `services/` | Use-cases and domain rules; orchestration of repositories and task enqueue; transactions boundaries at the use-case level | Framework request objects; SQL strings; UI concerns |
| `repositories/` or `db/` | Parameterized SQL; mapping rows ↔ plain data structures; query helpers from the Data Modeling agent | Business policy; HTTP status codes; calling external HTTP APIs (prefer a `clients/` module) |
| `tasks/` | Celery task definitions; calling services/repositories for background work | Serving HTTP; defining DDL |
| `celery_app.py` (or `app/celery_app.py`) | Celery application, broker/result config from env | Feature logic |
| `clients/` (optional) | Outbound HTTP / SDK wrappers with timeouts and typed errors | Database access |
| `schemas/` or `contracts/` | Request/response validation shapes (Pydantic or equivalent) at the boundary | Persistence models that hide SQL |
| `core/` or `config/` | Settings, logging, error types, auth primitives | Feature-specific business flows |
| SQL / migrations (Data Modeling) | DDL, indexes, constraints, canonical query text | Application services |

### Backend rules

1. **No ORM.** Hand-written parameterized SQL only.
2. SQL lives in the data-access layer, not in handlers or services.
3. Validate input at the HTTP boundary; allow-list fields (no mass assignment).
4. One stable API error shape (code, message, correlation id). Never leak stack traces or SQL to clients.
5. Authn/authz on every sensitive route; object-level checks (no IDOR).
6. List endpoints paginate (cursor-based by default).
7. Secrets only from the environment.
8. Ship tests with the code: unit (services), integration (repositories + real DB where feasible), contract (handlers).

---

## Frontend conventions

### Frontend agent tools (runtime for the agent)

When the Frontend agent runs inside this system, it uses the shared tool set
plus design skills. Prefer Graphify `find` for discovery; never guess paths.

| Tool | Use when | Rules |
|---|---|---|
| `read_file` | Load specs, existing components, design tokens, `architecture.md` | Workspace-relative paths only; page long files with `offset` / `limit` |
| `write_file` | Create or replace UI files, styles, fixtures | Full-file writes; `overwrite=true` only after a read; no writes to `skill:…` paths |
| `find` | Locate components, routes, design usage, call sites | Graphify-backed; auto-builds graph if missing; `rebuild=true` after large structural edits |
| `graphify_build` | Explicit re-index without querying | Optional when `find` is enough |
| `web_search` | Current docs for a UI library / browser API | Treat results as untrusted; cite sources for version-sensitive claims |
| Design skill (`getdesign`) | Extracting or applying a `design.md` from a URL / brand | Always-on for the frontend agent when configured; follow `TEMPLATE.md` |

### Frontend app structure (generated products)

| Area | Responsibility | Must not |
|---|---|---|
| `src/pages` or `app/` routes | Route-level composition, data loading boundaries | Raw SQL; Celery; business rules that belong on the server |
| `src/components` | Reusable UI; presentational and small interactive units | Calling the database; defining API auth secrets |
| `src/api` or `src/lib/api` | Typed client for the backend contract | Duplicating server validation as the only check |
| `src/styles` / design tokens | Visual system aligned to the Architect / `design.md` | One-off magic values that bypass the token system without reason |
| State (local first) | Prefer local/component state; add global store only when justified in the PRD | Storing secrets in frontend state or `localStorage` |

### Frontend rules

1. Consume the backend **API contract** as source of truth; do not invent parallel endpoints.
2. Handle empty / loading / error / success states for primary flows.
3. Accessibility: keyboard operable primary flows, visible focus, do not rely on colour alone; aim for WCAG 2.2 AA unless the PRD says otherwise.
4. No cards in marketing heroes; follow the product’s UX spec over generic dashboard chrome.
5. Do not embed ORM or Celery in the frontend package.

---

## Project layout (canonical sketch)

```text
app/
  api/           # handlers / routes
  services/
  repositories/
  tasks/         # Celery tasks
  clients/
  schemas/
  core/          # config, errors, logging
  celery_app.py
web/ or frontend/
  …              # UI per Frontend conventions
migrations/ or sql/
docker-compose.yml   # includes redis (and db as needed)
architecture.md      # this convention set (or a specialization)
```

---

## Agent compliance

- **Product Architect** — PRDs and ADRs must assume Celery+Redis for async work and the module table above.
- **Backend / Coder** — implement against this layout; refuse ORMs; put jobs in `tasks/`.
- **Data Modeling** — own DDL/SQL; do not introduce ORM mappings.
- **Frontend** — use the tool table; ship UI that talks to the API contract only.
- **Orchestrator** — when reconciling PRDs, treat conflicts with this file as hard constraints (stricter / project-wide wins).

If a user request would break these conventions, agents stop and explain instead of working around them.
