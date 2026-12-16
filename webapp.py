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
import threading
import time
from pathlib import Path

from fastapi import FastAPI, HTTPException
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


class ChatRequest(BaseModel):
    message: str = Field(min_length=1, max_length=8000)
    max_turns: int = Field(default=10, ge=2, le=30)
    max_tokens: int = Field(default=2500, ge=500, le=8000)
    run_id: str | None = Field(default=None, max_length=64)


class ResumeRequest(BaseModel):
    run_id: str = Field(min_length=4, max_length=64)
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


@app.get("/api/runs/{run_id}")
def run_status(run_id: str) -> dict:
    store = CheckpointStore(_workspace(), run_id)
    stage = store.load_stage()
    if stage is None:
        raise HTTPException(404, f"Unknown run_id={run_id}")
    out: dict = {"run_id": run_id, "stage": stage, "temporal": temporal_enabled()}
    if temporal_enabled():
        try:
            from harness.temporal.client import query_pipeline_snapshot

            out["workflow"] = asyncio.run(query_pipeline_snapshot(run_id))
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
            item = events.get()
            if item is None:
                yield "event: close\ndata: {}\n\n"
                break
            yield f"data: {json.dumps(item, default=str)}\n\n"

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


def _tail_temporal_events(put, workspace: Path, run_id: str, handle) -> None:
    """Stream events.jsonl to the UI until the workflow closes.

    A billing pause keeps the workflow open (waiting on the resume signal), so the
    stream also ends on `pipeline_paused`; the UI's Resume button opens a new stream.
    """
    offset = 0
    deadline = time.time() + 60 * 60 * 3  # 3h safety
    last_check = 0.0
    while time.time() < deadline:
        batch, offset = read_events_since(workspace, run_id, offset)
        for ev in batch:
            put(ev)
            if ev.get("type") == "pipeline_paused":
                return
        now = time.time()
        if now - last_check >= 1.0:
            last_check = now
            try:
                status_name = _workflow_status(handle)
            except Exception as exc:
                put({"type": "error", "message": f"Lost contact with Temporal: {exc}"})
                return
            if status_name in _CLOSED_STATUSES:
                batch, offset = read_events_since(workspace, run_id, offset)
                for ev in batch:
                    put(ev)
                if status_name != "COMPLETED" and not any(
                    e.get("type") == "pipeline_done" for e in batch
                ):
                    put({
                        "type": "error",
                        "message": f"Workflow ended with status {status_name}. "
                                   "Check the worker log / Temporal UI (http://localhost:8088).",
                    })
                return
        time.sleep(0.15)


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
            from harness.temporal.client import resume_pipeline_workflow

            handle = asyncio.run(resume_pipeline_workflow(req.run_id))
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
