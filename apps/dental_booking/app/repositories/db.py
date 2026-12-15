"""SQLite connection helpers — parameterized SQL only, no ORM."""

from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from pathlib import Path

from app.core.config import APP_ROOT, load_settings

SCHEMA_PATH = APP_ROOT / "sql" / "schema.sql"


def connect(database_path: Path | None = None) -> sqlite3.Connection:
    settings = load_settings()
    path = database_path or settings.database_path
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path), detect_types=sqlite3.PARSE_DECLTYPES)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def init_db(database_path: Path | None = None) -> None:
    schema = SCHEMA_PATH.read_text(encoding="utf-8")
    with connect(database_path) as conn:
        conn.executescript(schema)
        conn.commit()


@contextmanager
def transaction(database_path: Path | None = None):
    conn = connect(database_path)
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
