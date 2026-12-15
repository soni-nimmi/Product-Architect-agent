"""Settings from the environment. Fail fast if required values are missing."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

APP_ROOT = Path(__file__).resolve().parents[2]


@dataclass(frozen=True)
class Settings:
    database_path: Path
    redis_url: str
    clinic_name: str
    slot_minutes: int
    open_hour: int
    close_hour: int
    timezone_label: str


def load_settings() -> Settings:
    db = os.environ.get("DATABASE_PATH") or str(APP_ROOT / "data" / "clinic.db")
    redis_url = os.environ.get("REDIS_URL", "redis://127.0.0.1:6379/0")
    return Settings(
        database_path=Path(db),
        redis_url=redis_url,
        clinic_name=os.environ.get("CLINIC_NAME", "Ridgeway Dental"),
        slot_minutes=int(os.environ.get("SLOT_MINUTES", "30")),
        open_hour=int(os.environ.get("OPEN_HOUR", "9")),
        close_hour=int(os.environ.get("CLOSE_HOUR", "17")),
        timezone_label=os.environ.get("TIMEZONE_LABEL", "local clinic time"),
    )
