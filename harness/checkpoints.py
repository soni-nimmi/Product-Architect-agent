"""Disk checkpoints for agent stages and turns (pre-Temporal durability)."""

from __future__ import annotations

import hashlib
import json
import re
import time
import uuid
from pathlib import Path
from typing import Any

from .contract import messages_to_json

# Folder-safe id: letters, digits, '_' and '-'. No dots or separators, so '../' cannot pass.
# The web UI still requires 4–64 chars; the store allows 1–64 for short test / CLI ids.
RUN_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
# Agent ids become turn filenames; no separators, dots, or parent segments.
AGENT_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")


def new_run_id() -> str:
    return uuid.uuid4().hex[:12]


def _require_run_id(run_id: str) -> str:
    if not RUN_ID_RE.match(run_id or ""):
        raise ValueError(
            "Invalid run_id (use 1-64 letters, digits, '-' or '_'; no path separators)."
        )
    return run_id


def _require_agent_id(agent_id: str) -> str:
    if not AGENT_ID_RE.match(agent_id or ""):
        raise ValueError(
            "Invalid agent_id (use 1-64 letters, digits, '-' or '_'; no path separators)."
        )
    return agent_id


class CheckpointStore:
    """Persists stage + turn state under workspace/live/runs/<run_id>/."""

    def __init__(self, workspace: Path, run_id: str):
        self.workspace = Path(workspace)
        self.run_id = _require_run_id(run_id)
        runs_root = (self.workspace / "live" / "runs").resolve()
        self.root = (runs_root / self.run_id).resolve()
        # Reject any join that escapes live/runs/ (defence if the regex ever changes).
        if self.root != runs_root and not self.root.is_relative_to(runs_root):
            raise ValueError(f"run_id escapes live/runs/: {run_id!r}")
        self.root.mkdir(parents=True, exist_ok=True)
        self.stage_path = self.root / "stage.json"
        self.turns_dir = self.root / "turns"
        self.turns_dir.mkdir(parents=True, exist_ok=True)

    # ---- stage ----

    def save_stage(self, payload: dict[str, Any]) -> Path:
        data = {"run_id": self.run_id, **payload}
        self._write_json(self.stage_path, data)
        return self.stage_path

    def load_stage(self) -> dict[str, Any] | None:
        return self._read_json(self.stage_path)

    # ---- turn ----

    def turn_path(self, agent_id: str) -> Path:
        safe = _require_agent_id(agent_id)
        path = (self.turns_dir / f"{safe}.json").resolve()
        if not path.is_relative_to(self.turns_dir.resolve()):
            raise ValueError(f"agent_id escapes turns/: {agent_id!r}")
        return path

    def save_turn(
        self,
        *,
        agent_id: str,
        turn: int,
        messages: list[dict[str, Any]],
        model: str,
        system_prompt_hash: str,
        tool_names: list[str],
        status: str = "in_progress",
        stop_reason: str | None = None,
        error_class: str | None = None,
        tool_calls: list[tuple[str, bool]] | None = None,
    ) -> Path:
        path = self.turn_path(agent_id)
        payload = {
            "run_id": self.run_id,
            "agent": agent_id,
            "turn": turn,
            "messages": messages_to_json(messages),
            "model": model,
            "system_prompt_hash": system_prompt_hash,
            "tool_names": list(tool_names),
            "status": status,
            "stop_reason": stop_reason,
            "error_class": error_class,
            "tool_calls": [
                {"name": n, "is_error": e} for n, e in (tool_calls or [])
            ],
        }
        self._write_json(path, payload)
        return path

    def load_turn(self, agent_id: str) -> dict[str, Any] | None:
        return self._read_json(self.turn_path(agent_id))

    def clear_turn(self, agent_id: str) -> None:
        path = self.turn_path(agent_id)
        if path.is_file():
            path.unlink()

    # ---- tool ledger (append-only audit of every tool call) ----

    @property
    def ledger_path(self) -> Path:
        return self.root / "ledger.jsonl"

    def append_ledger(
        self,
        *,
        agent_id: str,
        turn: int,
        tool: str,
        tool_input: dict[str, Any],
        is_error: bool,
    ) -> None:
        raw = json.dumps(tool_input, sort_keys=True, default=str)
        entry = {
            "ts": round(time.time(), 3),
            "run_id": self.run_id,
            "agent": agent_id,
            "turn": turn,
            "tool": tool,
            "input_sha256": hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16],
            "path": tool_input.get("path") if isinstance(tool_input, dict) else None,
            "is_error": is_error,
        }
        with self.ledger_path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(entry) + "\n")

    def read_ledger(self) -> list[dict[str, Any]]:
        if not self.ledger_path.is_file():
            return []
        return [
            json.loads(line)
            for line in self.ledger_path.read_text(encoding="utf-8").splitlines()
            if line.strip()
        ]

    # ---- run summary (stage + artifacts that exist on disk) ----

    def summary(self) -> dict[str, Any]:
        stage = self.load_stage() or {}
        artifacts: dict[str, list[str]] = {}
        for turn_file in sorted(self.turns_dir.glob("*.json")):
            data = self._read_json(turn_file) or {}
            artifacts[data.get("agent", turn_file.stem)] = [
                c["name"] for c in data.get("tool_calls", [])
            ]
        prds = sorted(
            p.relative_to(self.workspace).as_posix()
            for p in (self.workspace / "prds").glob("*.md")
        ) if (self.workspace / "prds").is_dir() else []
        ledger = self.read_ledger()
        return {
            "run_id": self.run_id,
            "status": stage.get("status"),
            "completed": stage.get("completed", []),
            "pending": stage.get("pending", []),
            "prds": prds,
            "tool_calls": len(ledger),
            "tool_errors": sum(1 for e in ledger if e["is_error"]),
            "agents": artifacts,
        }

    # ---- helpers ----

    @staticmethod
    def _write_json(path: Path, data: dict[str, Any]) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(path.suffix + ".tmp")
        tmp.write_text(json.dumps(data, indent=2, default=str), encoding="utf-8")
        tmp.replace(path)

    @staticmethod
    def _read_json(path: Path) -> dict[str, Any] | None:
        if not path.is_file():
            return None
        return json.loads(path.read_text(encoding="utf-8"))
