"""Booking persistence — parameterized SQL only."""

from __future__ import annotations

import sqlite3
from typing import Any


def slot_is_taken(conn: sqlite3.Connection, slot_id: int) -> bool:
    row = conn.execute(
        """
        SELECT 1 FROM bookings
        WHERE slot_id = ? AND status = 'confirmed'
        LIMIT 1
        """,
        (slot_id,),
    ).fetchone()
    return row is not None


def create_booking(
    conn: sqlite3.Connection,
    *,
    slot_id: int,
    patient_name: str,
    patient_phone: str,
    patient_email: str | None,
    notes: str | None,
) -> int:
    cur = conn.execute(
        """
        INSERT INTO bookings (slot_id, patient_name, patient_phone, patient_email, notes, status)
        VALUES (?, ?, ?, ?, ?, 'confirmed')
        """,
        (slot_id, patient_name, patient_phone, patient_email, notes),
    )
    return int(cur.lastrowid)


def get_booking(conn: sqlite3.Connection, booking_id: int) -> dict[str, Any] | None:
    row = conn.execute(
        """
        SELECT b.id, b.slot_id, b.patient_name, b.patient_phone, b.patient_email,
               b.notes, b.status, b.confirmation_sent, s.starts_at, s.ends_at
        FROM bookings b
        JOIN slots s ON s.id = b.slot_id
        WHERE b.id = ?
        """,
        (booking_id,),
    ).fetchone()
    if row is None:
        return None
    return {
        "id": int(row["id"]),
        "slot_id": int(row["slot_id"]),
        "patient_name": row["patient_name"],
        "patient_phone": row["patient_phone"],
        "patient_email": row["patient_email"],
        "notes": row["notes"],
        "status": row["status"],
        "confirmation_sent": int(row["confirmation_sent"]),
        "starts_at": row["starts_at"],
        "ends_at": row["ends_at"],
    }


def mark_confirmation_sent(conn: sqlite3.Connection, booking_id: int) -> None:
    conn.execute(
        "UPDATE bookings SET confirmation_sent = 1 WHERE id = ? AND confirmation_sent = 0",
        (booking_id,),
    )
