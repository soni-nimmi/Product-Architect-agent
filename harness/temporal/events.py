"""Append-only event log for Temporal runs (SSE can tail this file)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any


def events_path(workspace: Path | str, run_id: str) -> Path:
    return Path(workspace) / "live" / "runs" / run_id / "events.jsonl"


def append_event(workspace: Path | str, run_id: str, event: dict[str, Any]) -> None:
    path = events_path(workspace, run_id)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(event, default=str) + "\n")


def read_events_since(workspace: Path | str, run_id: str, offset: int = 0) -> tuple[list[dict[str, Any]], int]:
    """Return (events, new_offset) reading JSONL from byte offset."""
    path = events_path(workspace, run_id)
    if not path.is_file():
        return [], offset
    data = path.read_bytes()
    if offset > len(data):
        offset = 0
    chunk = data[offset:].decode("utf-8", errors="replace")
    events: list[dict[str, Any]] = []
    consumed = offset
    for line in chunk.splitlines(keepends=True):
        consumed += len(line.encode("utf-8"))
        stripped = line.strip()
        if not stripped:
            continue
        try:
            events.append(json.loads(stripped))
        except json.JSONDecodeError:
            continue
    return events, consumed
