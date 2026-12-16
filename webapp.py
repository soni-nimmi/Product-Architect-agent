"""Live multi-agent demo UI.

    export OPENROUTER_API_KEY=...   # or ANTHROPIC_API_KEY
    export AGENT_WORKSPACE=...      # optional; default demos/live_ui_workspace
    python webapp.py

Optional Temporal durability:
    export TEMPORAL_HOST=localhost:7233
    docker compose -f docker-compose.temporal.yml up -d
    python -m harness.temporal.worker   # separate process
    python webapp.py

Opens a ChatGPT-style page that streams agent triggers, tools, and the
plan → act → observe loop over Server-Sent Events. Supports pause/resume
by run_id when a provider billing error stops a run.
"""

from __future__ import annotations

import asyncio
import json
import os
import queue
import re
import threading
import time
from pathlib import Path
from typing import Literal

from fastapi import FastAPI, Header, HTTPException
from fastapi.responses import FileResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from harness.checkpoints import CheckpointStore, new_run_id
from harness.llm_client import default_model
from harness.pipeline import AGENT_ROSTER, run_live_pipeline
from harness.temporal.client import temporal_enabled
from harness.temporal.events import read_events_since

ROOT = Path(__file__).resolve().parent
WEB = ROOT / "web"
DEFAULT_WS = ROOT / "demos" / "live_ui_workspace"

app = FastAPI(title="Agent Live", version="0.3.0")
app.mount("/static", StaticFiles(directory=WEB), name="static")


# Run ids become folder names under live/runs/, so only these characters are allowed.
RUN_ID_PATTERN = r"^[A-Za-z0-9_-]{4,64}$"
_RUN_ID_RE = re.compile(RUN_ID_PATTERN)
TEMPORAL_UI_URL = os.environ.get("TEMPORAL_UI_URL", "http://localhost:8088").rstrip("/")
TEMPORAL_NAMESPACE = os.environ.get("TEMPORAL_NAMESPACE", "default")


def _check_run_id(run_id: str) -> str:
    if not _RUN_ID_RE.match(run_id or ""):
        raise HTTPException(400, "Invalid run_id (use 4-64 letters, digits, '-' or '_').")
    return run_id


class ChatRequest(BaseModel):
    message: str = Field(min_length=1, max_length=8000)
    max_turns: int = Field(default=10, ge=2, le=30)
    max_tokens: int = Field(default=2500, ge=500, le=8000)
    run_id: str | None = Field(default=None, max_length=64, pattern=RUN_ID_PATTERN)


class ResumeRequest(BaseModel):
    run_id: str = Field(min_length=4, max_length=64, pattern=RUN_ID_PATTERN)
    max_turns: int = Field(default=10, ge=2, le=30)
    max_tokens: int = Field(default=2500, ge=500, le=8000)


def _workspace() -> Path:
    return Path(os.environ.get("AGENT_WORKSPACE") or DEFAULT_WS).resolve()


@app.get("/")
def index() -> FileResponse:
    return FileResponse(WEB / "index.html")


@app.get("/api/roster")
def roster() -> dict:
    return {
        "roster": AGENT_ROSTER,
        "model": default_model() if _has_creds() else None,
        "workspace": str(_workspace()),
        "ready": _has_creds(),
        "temporal": temporal_enabled(),
    }


def _workflow_link(workflow_id: str) -> str:
    return f"{TEMPORAL_UI_URL}/namespaces/{TEMPORAL_NAMESPACE}/workflows/{workflow_id}"


@app.get("/api/runs/{run_id}")
def run_status(run_id: str) -> dict:
    _check_run_id(run_id)
    stage_path = _workspace() / "live" / "runs" / run_id / "stage.json"
    if not stage_path.is_file():  # do not create folders for unknown ids
        raise HTTPException(404, f"Unknown run_id={run_id}")
    stage = CheckpointStore(_workspace(), run_id).load_stage()
    out: dict = {"run_id": run_id, "stage": stage, "temporal": temporal_enabled()}
    if temporal_enabled():
        out["temporal_ui"] = _workflow_link(run_id)
        try:
            from harness.temporal.client import query_pipeline_snapshot

            snap = asyncio.run(query_pipeline_snapshot(run_id))
            out["workflow"] = snap
            out["agent_links"] = {
                agent: _workflow_link(f"{run_id}:{agent}:{n}")
                for agent, n in (snap.get("attempts") or {}).items()
            }
        except Exception as exc:
            out["workflow_error"] = f"{type(exc).__name__}: {exc}"
    return out


def _has_creds() -> bool:
    return bool(os.environ.get("ANTHROPIC_API_KEY") or os.environ.get("OPENROUTER_API_KEY"))


def _sse_stream(worker_fn) -> StreamingResponse:
    events: queue.Queue[dict | None] = queue.Queue()

    def worker() -> None:
        try:
            worker_fn(events.put)
        except Exception as exc:
            events.put({"type": "error", "message": f"{type(exc).__name__}: {exc}"})
        finally:
            events.put(None)

    threading.Thread(target=worker, daemon=True).start()

    def stream():
        while True:
            try:
                item = events.get(timeout=15)
            except queue.Empty:
                yield ": ping\n\n"  # keeps proxies and the browser from closing an idle stream
                continue
            if item is None:
                yield "event: close\ndata: {}\n\n"
                break
            sid = item.pop("_sid", None)  # byte offset in events.jsonl, for reconnect
            prefix = f"id: {sid}\n" if sid is not None else ""
            yield f"{prefix}data: {json.dumps(item, default=str)}\n\n"

    return StreamingResponse(
        stream(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


_CLOSED_STATUSES = {"COMPLETED", "FAILED", "CANCELED", "TERMINATED", "TIMED_OUT", "CONTINUED_AS_NEW"}


def _workflow_status(handle) -> str:
    desc = asyncio.run(handle.describe())
    return str(getattr(desc.status, "name", desc.status))


def _tail_temporal_events(
    put, workspace: Path, run_id: str, handle, *, offset: int = 0
) -> None:
    """Stream events.jsonl to the UI until the workflow closes.

    The stream stays open through a billing pause or ``needs_attention``: the page
    sends Resume / Retry / Skip / Stop as separate requests and the same stream goes on.
    Each batch ends with an ``_sid`` (the file offset) so a client can reconnect with
    ``GET /api/runs/{id}/events?after=<sid>`` and miss nothing (it may see a repeat).
    """
    deadline = time.time() + 60 * 60 * 6  # 6h safety
    last_check = 0.0

    def flush() -> None:
        nonlocal offset
        batch, offset = read_events_since(workspace, run_id, offset)
        for i, ev in enumerate(batch):
            if i == len(batch) - 1:
                ev = {**ev, "_sid": offset}
            put(ev)

    while time.time() < deadline:
        flush()
        now = time.time()
        if now - last_check >= 1.0:
            last_check = now
            try:
                status_name = _workflow_status(handle)
            except Exception as exc:
                put({"type": "error", "message": f"Lost contact with Temporal: {exc}"})
                return
            if status_name in _CLOSED_STATUSES:
                flush()
                if status_name not in ("COMPLETED",) and not _log_has_done(workspace, run_id):
                    put({
                        "type": "error",
                        "message": f"Workflow ended with status {status_name}. "
                                   f"Check the worker log / Temporal UI ({TEMPORAL_UI_URL}).",
                    })
                return
        time.sleep(0.15)


def _log_has_done(workspace: Path, run_id: str) -> bool:
    events, _ = read_events_since(workspace, run_id, 0)
    return any(e.get("type") == "pipeline_done" for e in events)


@app.get("/api/runs/{run_id}/events")
def run_events(
    run_id: str,
    after: int | None = None,
    last_event_id: str | None = Header(default=None),
) -> StreamingResponse:
    """Replay a run's events from a file offset, then follow it live (Temporal runs).

    ``after`` (or the ``Last-Event-ID`` header) is the ``id`` of the last event the client saw.
    Use it to reconnect after a reload or a dropped connection.
    """
    _check_run_id(run_id)
    if not temporal_enabled():
        raise HTTPException(409, "Event replay needs Temporal (set TEMPORAL_HOST).")
    ws = _workspace()
    if not (ws / "live" / "runs" / run_id).is_dir():
        raise HTTPException(404, f"Unknown run_id={run_id}")
    offset = after
    if offset is None and last_event_id and last_event_id.isdigit():
        offset = int(last_event_id)

    def work(put) -> None:
        from harness.temporal.client import connect_client

        async def get_handle():
            return (await connect_client()).get_workflow_handle(run_id)

        handle = asyncio.run(get_handle())
        _tail_temporal_events(put, ws, run_id, handle, offset=max(offset or 0, 0))

    return _sse_stream(work)


class ControlRequest(BaseModel):
    action: Literal["resume", "retry", "skip", "stop"]
    agent: str | None = Field(default=None, max_length=64)


@app.post("/api/runs/{run_id}/control")
def run_control(run_id: str, req: ControlRequest) -> dict:
    """Send resume / retry / skip / stop to a Temporal run."""
    _check_run_id(run_id)
    if not temporal_enabled():
        raise HTTPException(409, "Run controls need Temporal (set TEMPORAL_HOST).")
    if req.action in ("retry", "skip"):
        known = {a["id"] for a in AGENT_ROSTER}
        if not req.agent or req.agent not in known:
            raise HTTPException(400, f"'{req.action}' needs a valid agent (one of {sorted(known)}).")
    from harness.temporal import client as tclient

    async def go() -> dict:
        try:
            if req.action == "resume":
                before = await tclient.connect_client()
                handle = before.get_workflow_handle(run_id)
                try:
                    status = str((await handle.describe()).status.name)
                except Exception as exc:
                    raise HTTPException(404, f"Unknown run_id={run_id}") from exc
                restarted = status in _CLOSED_STATUSES
                await tclient.resume_or_restart_workflow(run_id, _workspace())
                return {"ok": True, "action": "resume", "restarted": restarted}
            if req.action == "retry":
                await tclient.retry_agent(run_id, req.agent)
            elif req.action == "skip":
                await tclient.skip_agent(run_id, req.agent)
            else:
                await tclient.stop_run(run_id)
        except HTTPException:
            raise
        except Exception as exc:
            if "already completed" in str(exc) or "not found" in str(exc).lower():
                raise HTTPException(409, f"Run {run_id} is not running ({req.action} ignored).") from exc
            raise HTTPException(502, f"Temporal error: {type(exc).__name__}: {exc}") from exc
        return {"ok": True, "action": req.action, "agent": req.agent}

    return asyncio.run(go())


@app.post("/api/chat")
def chat(req: ChatRequest) -> StreamingResponse:
    if not _has_creds():
        raise HTTPException(
            503,
            "Set OPENROUTER_API_KEY or ANTHROPIC_API_KEY before starting a live run.",
        )
    message = req.message.strip()
    if not message:
        raise HTTPException(400, "Empty message")

    ws = _workspace()
    ws.mkdir(parents=True, exist_ok=True)
    os.environ["AGENT_WORKSPACE"] = str(ws)
    run_id = req.run_id or new_run_id()

    if temporal_enabled():
        def work(put) -> None:
            put({"type": "user", "text": message, "run_id": run_id})
            from harness.temporal.client import start_pipeline_workflow

            rid, handle = asyncio.run(start_pipeline_workflow(
                user_message=message,
                workspace=ws,
                run_id=run_id,
                max_turns=req.max_turns,
                max_tokens=req.max_tokens,
                resume=False,
            ))
            put({"type": "session", "run_id": rid, "backend": "temporal",
                 "roster": AGENT_ROSTER, "model": default_model(),
                 "workspace": str(ws)})
            _tail_temporal_events(put, ws, rid, handle)

        return _sse_stream(work)

    def work(put) -> None:
        put({"type": "user", "text": message, "run_id": run_id})
        run_live_pipeline(
            message,
            workspace=ws,
            max_turns=req.max_turns,
            max_tokens=req.max_tokens,
            on_event=put,
            run_id=run_id,
            resume=False,
        )

    return _sse_stream(work)


@app.post("/api/resume")
def resume(req: ResumeRequest) -> StreamingResponse:
    if not _has_creds():
        raise HTTPException(
            503,
            "Set OPENROUTER_API_KEY or ANTHROPIC_API_KEY before resuming a run.",
        )
    ws = _workspace()
    store = CheckpointStore(ws, req.run_id)
    stage = store.load_stage()
    if stage is None:
        raise HTTPException(404, f"No checkpoint for run_id={req.run_id}")
    if stage.get("status") not in ("paused_billing", "failed", "in_progress"):
        raise HTTPException(
            409,
            f"Run {req.run_id} is not resumable (status={stage.get('status')}).",
        )

    os.environ["AGENT_WORKSPACE"] = str(ws)
    message = stage.get("user_message") or ""

    if temporal_enabled():
        def work(put) -> None:
            put({
                "type": "user",
                "text": f"[resume {req.run_id}] {message}".strip(),
                "run_id": req.run_id,
            })
            from harness.temporal.client import (
                resume_or_restart_workflow,
            )

            handle = asyncio.run(resume_or_restart_workflow(req.run_id, ws))
            put({
                "type": "session",
                "run_id": req.run_id,
                "backend": "temporal",
                "resume": True,
                "roster": AGENT_ROSTER,
                "model": default_model(),
                "workspace": str(ws),
            })
            _tail_temporal_events(put, ws, req.run_id, handle)

        return _sse_stream(work)

    def work(put) -> None:
        put({
            "type": "user",
            "text": f"[resume {req.run_id}] {message}".strip(),
            "run_id": req.run_id,
        })
        run_live_pipeline(
            message,
            workspace=ws,
            max_turns=req.max_turns,
            max_tokens=req.max_tokens,
            on_event=put,
            run_id=req.run_id,
            resume=True,
        )

    return _sse_stream(work)


def main() -> None:
    import uvicorn

    host = os.environ.get("HOST", "127.0.0.1")
    port = int(os.environ.get("PORT", "8765"))
    print(f"Agent Live → http://{host}:{port}")
    print(f"Workspace  → {_workspace()}")
    print(f"Model      → {default_model() if _has_creds() else '(no API key)'}")
    print(f"Temporal   → {'on ' + os.environ.get('TEMPORAL_HOST', '') if temporal_enabled() else 'off (in-process pipeline)'}")
    uvicorn.run(app, host=host, port=port, log_level="info")


if __name__ == "__main__":
    main()
