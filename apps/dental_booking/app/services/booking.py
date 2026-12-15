"""Booking use-cases: ensure slots, list availability, book a slot."""

from __future__ import annotations

from datetime import date, datetime, timedelta
from typing import Any
from uuid import uuid4

from app.core.config import Settings, load_settings
from app.core.errors import AppError
from app.repositories import bookings as booking_repo
from app.repositories import slots as slot_repo
from app.repositories.db import init_db, transaction
from app.schemas.booking import BookingCreate


def ensure_day_slots(day: date, settings: Settings | None = None) -> int:
    """Create the day's appointment slots if missing. Returns count of slots for the day."""
    settings = settings or load_settings()
    if day < date.today():
        raise AppError("past_date", "Cannot list or create slots in the past.", status=400)

    created_or_existing = 0
    with transaction() as conn:
        cursor = datetime(day.year, day.month, day.day, settings.open_hour, 0, 0)
        end_of_day = datetime(day.year, day.month, day.day, settings.close_hour, 0, 0)
        delta = timedelta(minutes=settings.slot_minutes)
        while cursor + delta <= end_of_day:
            starts = cursor.isoformat(timespec="seconds")
            ends = (cursor + delta).isoformat(timespec="seconds")
            slot_repo.upsert_slot(conn, starts, ends)
            created_or_existing += 1
            cursor += delta
    return created_or_existing


def list_available_slots(day_str: str) -> list[dict[str, Any]]:
    try:
        day = date.fromisoformat(day_str)
    except ValueError as exc:
        raise AppError("invalid_date", "Use YYYY-MM-DD for the day query.", status=400) from exc

    ensure_day_slots(day)
    now = datetime.now().replace(microsecond=0)
    with transaction() as conn:
        slots = slot_repo.list_slots_for_day(conn, day_str)
    for slot in slots:
        if datetime.fromisoformat(slot["starts_at"]) < now:
            slot["available"] = False
    return slots


def book_slot(payload: BookingCreate) -> dict[str, Any]:
    """Book a free slot. Enqueues confirmation via Celery (does not send inline)."""
    correlation_id = str(uuid4())
    with transaction() as conn:
        slot = slot_repo.get_slot(conn, payload.slot_id)
        if slot is None:
            raise AppError("slot_not_found", "That time slot does not exist.", status=404,
                           correlation_id=correlation_id)
        starts = datetime.fromisoformat(slot["starts_at"])
        if starts.date() < date.today() or starts < datetime.now().replace(microsecond=0):
            # allow same-day future slots only
            if starts < datetime.now():
                raise AppError("slot_in_past", "That time slot is already in the past.", status=400,
                               correlation_id=correlation_id)
        if booking_repo.slot_is_taken(conn, payload.slot_id):
            raise AppError("slot_taken", "That time slot was just booked. Pick another.", status=409,
                           correlation_id=correlation_id)
        try:
            booking_id = booking_repo.create_booking(
                conn,
                slot_id=payload.slot_id,
                patient_name=payload.patient_name,
                patient_phone=payload.patient_phone,
                patient_email=str(payload.patient_email) if payload.patient_email else None,
                notes=payload.notes,
            )
        except Exception as exc:  # unique constraint race
            raise AppError("slot_taken", "That time slot was just booked. Pick another.", status=409,
                           correlation_id=correlation_id) from exc
        row = booking_repo.get_booking(conn, booking_id)
        assert row is not None

    queued = _enqueue_confirmation(booking_id)
    return {
        "id": row["id"],
        "slot_id": row["slot_id"],
        "starts_at": row["starts_at"],
        "ends_at": row["ends_at"],
        "patient_name": row["patient_name"],
        "patient_phone": row["patient_phone"],
        "patient_email": row["patient_email"],
        "status": row["status"],
        "confirmation_queued": queued,
    }


def _enqueue_confirmation(booking_id: int) -> bool:
    """Enqueue Celery task. If Redis/worker is down, booking still succeeds."""
    try:
        from app.tasks.notifications import send_booking_confirmation

        send_booking_confirmation.delay(booking_id)
        return True
    except Exception:
        return False


def clinic_info() -> dict[str, Any]:
    s = load_settings()
    return {
        "clinic_name": s.clinic_name,
        "slot_minutes": s.slot_minutes,
        "open_hour": s.open_hour,
        "close_hour": s.close_hour,
        "timezone_label": s.timezone_label,
    }


def bootstrap() -> None:
    init_db()
