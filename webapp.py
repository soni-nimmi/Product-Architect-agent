"""Live multi-agent demo UI.

    export OPENROUTER_API_KEY=...   # or ANTHROPIC_API_KEY
    export AGENT_WORKSPACE=...      # optional; default demos/live_ui_workspace
    python webapp.py

Opens a ChatGPT-style page that streams agent triggers, tools, and the
plan → act → observe loop over Server-Sent Events. Supports pause/resume
by run_id when a provider billing error stops a run.
"""

from __future__ import annotations

import json
import os
import queue
import threading
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from harness.checkpoints import CheckpointStore, new_run_id
from harness.llm_client import default_model
from harness.pipeline import AGENT_ROSTER, run_live_pipeline

ROOT = Path(__file__).resolve().parent
WEB = ROOT / "web"
DEFAULT_WS = ROOT / "demos" / "live_ui_workspace"

app = FastAPI(title="Agent Live", version="0.2.0")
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
    }


@app.get("/api/runs/{run_id}")
def run_status(run_id: str) -> dict:
    store = CheckpointStore(_workspace(), run_id)
    stage = store.load_stage()
    if stage is None:
        raise HTTPException(404, f"Unknown run_id={run_id}")
    return {"run_id": run_id, "stage": stage}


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
    uvicorn.run(app, host=host, port=port, log_level="info")


if __name__ == "__main__":
    main()
