-- Dental clinic booking schema (no ORM).
-- One patient booking per time slot; slots are unique by start time.

PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS slots (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    starts_at   TEXT NOT NULL UNIQUE,  -- ISO-8601 local datetime
    ends_at     TEXT NOT NULL,
    created_at  TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS bookings (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    slot_id         INTEGER NOT NULL UNIQUE REFERENCES slots(id),
    patient_name    TEXT NOT NULL,
    patient_phone   TEXT NOT NULL,
    patient_email   TEXT,
    notes           TEXT,
    status          TEXT NOT NULL DEFAULT 'confirmed'
                    CHECK (status IN ('confirmed', 'cancelled')),
    confirmation_sent INTEGER NOT NULL DEFAULT 0,
    created_at      TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE INDEX IF NOT EXISTS idx_slots_starts_at ON slots(starts_at);
CREATE INDEX IF NOT EXISTS idx_bookings_status ON bookings(status);
