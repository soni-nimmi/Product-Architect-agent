"""Background notifications via Celery + Redis.

Idempotent: marking confirmation_sent only once. Retries on transient failures.
"""

from __future__ import annotations

import logging
from pathlib import Path

from app.celery_app import celery_app
from app.core.config import APP_ROOT, load_settings
from app.repositories import bookings as booking_repo
from app.repositories.db import transaction

log = logging.getLogger(__name__)
OUTBOX = APP_ROOT / "data" / "confirmations.log"


@celery_app.task(
    name="notifications.send_booking_confirmation",
    bind=True,
    autoretry_for=(OSError, ConnectionError, TimeoutError),
    retry_backoff=True,
    retry_jitter=True,
    max_retries=5,
)
def send_booking_confirmation(self, booking_id: int) -> dict:
    """Send (or simulate) a booking confirmation. Safe to run more than once."""
    settings = load_settings()
    with transaction() as conn:
        row = booking_repo.get_booking(conn, booking_id)
        if row is None:
            return {"ok": False, "reason": "not_found", "booking_id": booking_id}
        if row["status"] != "confirmed":
            return {"ok": False, "reason": "not_confirmed", "booking_id": booking_id}
        if row["confirmation_sent"]:
            return {"ok": True, "reason": "already_sent", "booking_id": booking_id}

        OUTBOX.parent.mkdir(parents=True, exist_ok=True)
        line = (
            f"clinic={settings.clinic_name} booking={booking_id} "
            f"patient={row['patient_name']} phone={row['patient_phone']} "
            f"email={row['patient_email'] or '-'} "
            f"slot={row['starts_at']}..{row['ends_at']}\n"
        )
        with OUTBOX.open("a", encoding="utf-8") as fh:
            fh.write(line)
        booking_repo.mark_confirmation_sent(conn, booking_id)
        log.info("confirmation written for booking %s", booking_id)
        return {"ok": True, "reason": "sent", "booking_id": booking_id}
