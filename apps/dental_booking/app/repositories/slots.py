"""Slot persistence — parameterized SQL only."""

from __future__ import annotations

import sqlite3
from typing import Any


def upsert_slot(conn: sqlite3.Connection, starts_at: str, ends_at: str) -> int:
    conn.execute(
        "INSERT OR IGNORE INTO slots (starts_at, ends_at) VALUES (?, ?)",
        (starts_at, ends_at),
    )
    row = conn.execute(
        "SELECT id FROM slots WHERE starts_at = ?",
        (starts_at,),
    ).fetchone()
    assert row is not None
    return int(row["id"])


def list_slots_for_day(conn: sqlite3.Connection, day: str) -> list[dict[str, Any]]:
    """day is YYYY-MM-DD. Returns slots with availability."""
    rows = conn.execute(
        """
        SELECT s.id, s.starts_at, s.ends_at,
               CASE WHEN b.id IS NULL OR b.status = 'cancelled' THEN 1 ELSE 0 END AS available
        FROM slots s
        LEFT JOIN bookings b
          ON b.slot_id = s.id AND b.status = 'confirmed'
        WHERE s.starts_at >= ? AND s.starts_at < ?
        ORDER BY s.starts_at ASC
        """,
        (f"{day}T00:00:00", f"{day}T23:59:59.999"),
    ).fetchall()
    return [
        {
            "id": int(r["id"]),
            "starts_at": r["starts_at"],
            "ends_at": r["ends_at"],
            "available": bool(r["available"]),
        }
        for r in rows
    ]


def get_slot(conn: sqlite3.Connection, slot_id: int) -> dict[str, Any] | None:
    row = conn.execute(
        "SELECT id, starts_at, ends_at FROM slots WHERE id = ?",
        (slot_id,),
    ).fetchone()
    if row is None:
        return None
    return {"id": int(row["id"]), "starts_at": row["starts_at"], "ends_at": row["ends_at"]}
