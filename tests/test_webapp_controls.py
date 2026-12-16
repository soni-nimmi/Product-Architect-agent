"""Phase 6: run controls, event replay and run-id validation in the web server."""

from __future__ import annotations

import json
from types import SimpleNamespace as NS

import pytest
from fastapi.testclient import TestClient

import webapp
from harness.temporal.events import append_event


@pytest.fixture()
def ws(tmp_path, monkeypatch):
    monkeypatch.setenv("AGENT_WORKSPACE", str(tmp_path))
    return tmp_path


@pytest.fixture()
def client(ws, monkeypatch):
    monkeypatch.setattr(webapp, "temporal_enabled", lambda: False)  # the shell may export TEMPORAL_HOST
    return TestClient(webapp.app)


@pytest.fixture()
def temporal(monkeypatch):
    """Turn Temporal mode on and record the signals the server sends."""
    sent: list[tuple] = []

    async def retry_agent(run_id, agent):
        sent.append(("retry", run_id, agent))

    async def skip_agent(run_id, agent):
        sent.append(("skip", run_id, agent))

    async def stop_run(run_id):
        sent.append(("stop", run_id))

    async def resume_or_restart(run_id, workspace):
        sent.append(("resume", run_id))

    class FakeHandle:
        async def describe(self):
            return NS(status=NS(name="RUNNING"))

    class FakeClient:
        def get_workflow_handle(self, run_id):
            return FakeHandle()

    async def connect_client():
        return FakeClient()

    import harness.temporal.client as tc

    monkeypatch.setattr(webapp, "temporal_enabled", lambda: True)
    monkeypatch.setattr(tc, "retry_agent", retry_agent)
    monkeypatch.setattr(tc, "skip_agent", skip_agent)
    monkeypatch.setattr(tc, "stop_run", stop_run)
    monkeypatch.setattr(tc, "resume_or_restart_workflow", resume_or_restart)
    monkeypatch.setattr(tc, "connect_client", connect_client)
    return sent


# ---- run id validation ------------------------------------------------------

@pytest.mark.parametrize("bad", ["ab", "x" * 65, "a b c d", "..", "a.b.c.d"])
def test_run_routes_reject_bad_run_ids(client, bad):
    assert client.get(f"/api/runs/{bad}").status_code in (400, 404)
    r = client.post(f"/api/runs/{bad}/control", json={"action": "stop"})
    assert r.status_code in (400, 404, 409)


def test_unknown_run_is_404_and_creates_no_folder(client, ws):
    assert client.get("/api/runs/abcd1234").status_code == 404
    assert not (ws / "live" / "runs" / "abcd1234").exists()


def test_chat_and_resume_reject_unsafe_run_ids(client):
    r = client.post("/api/resume", json={"run_id": "../../etc"})
    assert r.status_code == 422
    r = client.post("/api/chat", json={"message": "hi", "run_id": "../x"})
    assert r.status_code == 422


# ---- control endpoint -------------------------------------------------------

def test_control_needs_temporal(client):
    r = client.post("/api/runs/abcd1234/control", json={"action": "stop"})
    assert r.status_code == 409


def test_control_sends_the_right_signal(client, temporal):
    assert client.post("/api/runs/abcd1234/control", json={"action": "retry", "agent": "backend"}).json()["ok"]
    assert client.post("/api/runs/abcd1234/control", json={"action": "skip", "agent": "frontend"}).json()["ok"]
    assert client.post("/api/runs/abcd1234/control", json={"action": "stop"}).json()["ok"]
    assert client.post("/api/runs/abcd1234/control", json={"action": "resume"}).json()["ok"]
    assert temporal == [
        ("retry", "abcd1234", "backend"), ("skip", "abcd1234", "frontend"),
        ("stop", "abcd1234"), ("resume", "abcd1234"),
    ]


def test_retry_and_skip_need_a_known_agent(client, temporal):
    for action in ("retry", "skip"):
        assert client.post("/api/runs/abcd1234/control", json={"action": action}).status_code == 400
        r = client.post("/api/runs/abcd1234/control", json={"action": action, "agent": "nope; rm -rf"})
        assert r.status_code == 400
    assert temporal == []


def test_unknown_action_is_rejected(client, temporal):
    assert client.post("/api/runs/abcd1234/control", json={"action": "terminate"}).status_code == 422


def test_signal_on_a_closed_run_is_409(client, temporal, monkeypatch):
    import harness.temporal.client as tc

    async def closed(run_id, agent):
        raise RuntimeError("workflow execution already completed")

    monkeypatch.setattr(tc, "retry_agent", closed)
    r = client.post("/api/runs/abcd1234/control", json={"action": "retry", "agent": "backend"})
    assert r.status_code == 409


# ---- event stream -----------------------------------------------------------

class ClosedHandle:
    async def describe(self):
        return NS(status=NS(name="COMPLETED"))


class RunningThenClosed:
    def __init__(self, closes_after: int):
        self.calls, self.closes_after = 0, closes_after

    async def describe(self):
        self.calls += 1
        return NS(status=NS(name="COMPLETED" if self.calls > self.closes_after else "RUNNING"))


def collect(ws, handle, offset=0):
    got: list[dict] = []
    webapp._tail_temporal_events(got.append, ws, "run00001", handle, offset=offset)
    return got


def test_tail_stays_open_through_a_pause_and_ends_when_the_workflow_closes(ws):
    append_event(ws, "run00001", {"type": "agent_start", "agent": "backend"})
    append_event(ws, "run00001", {"type": "pipeline_paused", "reason": "billing", "backend": "temporal"})
    append_event(ws, "run00001", {"type": "pipeline_done", "status": "completed"})
    got = collect(ws, RunningThenClosed(closes_after=1))
    assert [e["type"] for e in got] == ["agent_start", "pipeline_paused", "pipeline_done"]


def test_tail_gives_the_last_event_of_a_batch_an_offset_id(ws):
    for i in range(3):
        append_event(ws, "run00001", {"type": "plan", "n": i})
    got = collect(ws, ClosedHandle())
    assert "_sid" not in got[0] and "_sid" not in got[1]
    size = (ws / "live" / "runs" / "run00001" / "events.jsonl").stat().st_size
    assert got[-1]["_sid"] == size


def test_reconnect_from_an_offset_misses_nothing_and_repeats_nothing(ws):
    append_event(ws, "run00001", {"type": "plan", "n": 0})
    append_event(ws, "run00001", {"type": "plan", "n": 1})
    first = collect(ws, ClosedHandle())
    seen_id = first[-1]["_sid"]
    append_event(ws, "run00001", {"type": "plan", "n": 2})
    append_event(ws, "run00001", {"type": "pipeline_done", "status": "completed"})
    second = collect(ws, ClosedHandle(), offset=seen_id)
    assert [e.get("n") for e in second[:1]] == [2]
    assert [e["type"] for e in second] == ["plan", "pipeline_done"]


def test_tail_reports_a_workflow_that_ended_without_pipeline_done(ws):
    class Failed:
        async def describe(self):
            return NS(status=NS(name="FAILED"))

    append_event(ws, "run00001", {"type": "agent_start", "agent": "backend"})
    got = collect(ws, Failed())
    assert got[-1]["type"] == "error" and "FAILED" in got[-1]["message"]


def test_sse_writes_id_lines_and_hides_the_internal_field():
    out = []

    def fake_work(put):
        put({"type": "plan", "text": "a"})
        put({"type": "plan", "text": "b", "_sid": 42})

    resp = webapp._sse_stream(fake_work)
    import asyncio

    async def read():
        return [chunk async for chunk in resp.body_iterator]

    text = "".join(c if isinstance(c, str) else c.decode() for c in asyncio.run(read()))
    assert "id: 42\ndata: " in text and "_sid" not in text
    assert text.startswith("data: ") and text.rstrip().endswith("data: {}")


def test_events_endpoint_needs_temporal_and_a_known_run(client, ws, temporal):
    assert client.get("/api/runs/nosuch01/events").status_code == 404
    assert client.get("/api/runs/..%2Fx/events").status_code in (400, 404)


def test_events_endpoint_without_temporal_is_409(client):
    assert client.get("/api/runs/abcd1234/events").status_code == 409


def test_run_status_links_to_the_temporal_ui(client, ws, temporal, monkeypatch):
    from harness.checkpoints import CheckpointStore

    CheckpointStore(ws, "abcd1234").save_stage({"user_message": "x", "status": "in_progress",
                                                "completed_agents": [], "pending_agents": []})

    async def snapshot(run_id):
        return {"status": "in_progress", "attempts": {"backend": 2}, "agents": {"backend": "running"}}

    import harness.temporal.client as tc

    monkeypatch.setattr(tc, "query_pipeline_snapshot", snapshot)
    body = client.get("/api/runs/abcd1234").json()
    assert body["temporal_ui"].endswith("/workflows/abcd1234")
    assert body["agent_links"]["backend"].endswith("/workflows/abcd1234:backend:2")


def test_snapshot_query_without_a_worker_times_out_with_a_clear_message(monkeypatch):
    import asyncio

    import harness.temporal.client as tc

    class Handle:
        async def query(self, *_a, **_k):
            await asyncio.sleep(30)  # no worker: the query never answers

    class FakeClient:
        def get_workflow_handle(self, _id):
            return Handle()

    async def connect():
        return FakeClient()

    monkeypatch.setattr(tc, "connect_client", connect)
    with pytest.raises(RuntimeError, match="No worker answered"):
        asyncio.run(tc.query_pipeline_snapshot("abcd1234", timeout=0.05))
