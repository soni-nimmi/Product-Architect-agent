# Ridgeway Dental — booking app

Small clinic booking MVP: patients pick a day and time slot, leave contact details, and a Celery worker writes a confirmation.

Follows the repo `architecture.md`: FastAPI handlers → services → SQL repositories (no ORM), Celery + Redis for background work, static `web/` UI.

## Layout

```text
app/
  api/            # HTTP handlers
  services/       # booking use-cases
  repositories/   # parameterized SQLite SQL
  tasks/          # Celery confirmation task
  schemas/        # Pydantic request/response
  core/           # settings, errors
  celery_app.py
  main.py
sql/schema.sql
web/              # one-page slot picker
docker-compose.yml
tests/
```

## Run locally

```bash
cd apps/dental_booking
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt

# Redis (Celery broker)
docker compose up -d redis

# API + static UI
uvicorn app.main:app --reload --port 8080

# Worker (separate terminal)
celery -A app.celery_app worker -l info
```

Open http://127.0.0.1:8080

Confirmations append to `data/confirmations.log` when the worker runs.

### Environment

| Variable | Default |
|---|---|
| `DATABASE_PATH` | `data/clinic.db` |
| `REDIS_URL` | `redis://127.0.0.1:6379/0` |
| `CLINIC_NAME` | `Ridgeway Dental` |
| `SLOT_MINUTES` | `30` |
| `OPEN_HOUR` | `9` |
| `CLOSE_HOUR` | `17` |
| `TIMEZONE_LABEL` | `local clinic time` |

## API

- `GET /api/clinic` — clinic hours / slot length
- `GET /api/slots?day=YYYY-MM-DD` — available + taken slots (creates the day’s slots if missing)
- `POST /api/bookings` — book a free slot; enqueues confirmation

## Tests

```bash
cd apps/dental_booking
pytest -q
```
