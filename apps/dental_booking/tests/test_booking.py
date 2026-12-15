"""Service + API tests for dental booking (temp SQLite, no Redis required)."""

from __future__ import annotations

import os
from datetime import date, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

# Point settings at a temp DB before app import side effects in fixtures.
@pytest.fixture()
def client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    db = tmp_path / "clinic.db"
    monkeypatch.setenv("DATABASE_PATH", str(db))
    monkeypatch.setenv("REDIS_URL", "redis://127.0.0.1:6379/0")
    monkeypatch.setenv("CLINIC_NAME", "Test Dental")
    monkeypatch.setenv("OPEN_HOUR", "9")
    monkeypatch.setenv("CLOSE_HOUR", "12")
    monkeypatch.setenv("SLOT_MINUTES", "30")

    # Reload settings-dependent modules against the temp DB.
    import app.core.config as config
    import app.repositories.db as dbmod
    import app.services.booking as booking_svc
    import app.main as mainmod

    monkeypatch.setattr(config, "load_settings", config.load_settings)
    # Force fresh settings each call (already env-driven).
    dbmod.init_db(db)

    # Stub Celery enqueue so tests do not need Redis.
    monkeypatch.setattr(booking_svc, "_enqueue_confirmation", lambda _id: True)

    with TestClient(mainmod.app) as c:
        yield c


def _next_open_day() -> date:
    """Always use a future calendar day so slots are bookable."""
    d = date.today() + timedelta(days=1)
    return d


def test_clinic_info(client: TestClient):
    res = client.get("/api/clinic")
    assert res.status_code == 200
    body = res.json()
    assert body["clinic_name"] == "Test Dental"
    assert body["slot_minutes"] == 30
    assert body["open_hour"] == 9
    assert body["close_hour"] == 12


def test_list_and_book_slot(client: TestClient):
    day = _next_open_day().isoformat()
    slots = client.get("/api/slots", params={"day": day})
    assert slots.status_code == 200
    data = slots.json()
    assert len(data) == 6  # 9:00–12:00 every 30m
    free = [s for s in data if s["available"]]
    assert free
    slot = free[0]

    booked = client.post(
        "/api/bookings",
        json={
            "slot_id": slot["id"],
            "patient_name": "Ada Patient",
            "patient_phone": "+1-555-0100",
            "patient_email": "ada@example.com",
        },
    )
    assert booked.status_code == 200
    body = booked.json()
    assert body["patient_name"] == "Ada Patient"
    assert body["slot_id"] == slot["id"]
    assert body["status"] == "confirmed"
    assert body["confirmation_queued"] is True

    again = client.get("/api/slots", params={"day": day}).json()
    taken = next(s for s in again if s["id"] == slot["id"])
    assert taken["available"] is False

    conflict = client.post(
        "/api/bookings",
        json={
            "slot_id": slot["id"],
            "patient_name": "Other",
            "patient_phone": "+1-555-0199",
        },
    )
    assert conflict.status_code == 409
    assert conflict.json()["error"]["code"] == "slot_taken"


def test_invalid_day(client: TestClient):
    res = client.get("/api/slots", params={"day": "not-a-day"})
    assert res.status_code == 400
    assert res.json()["error"]["code"] == "invalid_date"


def test_ui_served(client: TestClient):
    res = client.get("/")
    assert res.status_code == 200
    assert "Pick a time" in res.text
