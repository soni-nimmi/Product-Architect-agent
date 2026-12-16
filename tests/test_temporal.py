"""Temporal contract serialization, events log, and workflow (time-skipping env)."""

from __future__ import annotations

from pathlib import Path

import pytest

from harness.contract import AgentResult, RunContext
from harness.stage_logic import resolve_follow_on, wants_code
from harness.temporal.events import append_event, read_events_since


def test_run_context_roundtrip(tmp_path: Path):
    ctx = RunContext(
        run_id="abc123",
        workspace=tmp_path,
        agent_id="coder",
        user_message="hi",
        model="m",
        max_turns=5,
        resume=True,
        input_paths=["live/prd.md"],
    )
    restored = RunContext.from_dict(ctx.to_dict())
    assert restored.run_id == "abc123"
    assert restored.workspace == tmp_path
    assert restored.resume is True
    assert restored.input_paths == ["live/prd.md"]


def test_agent_result_roundtrip():
    res = AgentResult(
        agent_id="coder",
        status="paused_billing",
        stop_reason="paused_billing",
        turns=2,
        final_text="paused",
        error_class="billing",
        tool_calls=[("write_file", False)],
    )
    data = res.to_dict()
    back = AgentResult.from_dict(data)
    assert back.status == "paused_billing"
    assert back.error_class == "billing"
    assert back.tool_calls == [("write_file", False)]


def test_events_jsonl_offset(tmp_path: Path):
    append_event(tmp_path, "run1", {"type": "a", "n": 1})
    append_event(tmp_path, "run1", {"type": "b", "n": 2})
    events, off = read_events_since(tmp_path, "run1", 0)
    assert [e["type"] for e in events] == ["a", "b"]
    more, off2 = read_events_since(tmp_path, "run1", off)
    assert more == []
    append_event(tmp_path, "run1", {"type": "c", "n": 3})
    more, _ = read_events_since(tmp_path, "run1", off2)
    assert [e["type"] for e in more] == ["c"]


def test_resolve_follow_on_from_plan(tmp_path: Path, monkeypatch):
    (tmp_path / "live").mkdir(parents=True)
    (tmp_path / "live" / "plan.md").write_text(
        "## Agents\n- backend\n- frontend\n- qa\n",
        encoding="utf-8",
    )
    follow = resolve_follow_on(tmp_path, "build api", ["orchestrator"])
    assert "backend" in follow and "frontend" in follow and "qa" in follow
    assert wants_code("build a greet function")


def test_activity_converts_agent_crash_to_failed_result(tmp_path: Path, monkeypatch):
    """An exception inside a runner must come back as a result, not kill the workflow."""
    pytest.importorskip("temporalio")
    from temporalio.testing import ActivityEnvironment

    import harness.temporal.activities as acts

    def boom(*_a, **_k):
        raise RuntimeError("Install anthropic: pip install anthropic")

    monkeypatch.setattr(acts, "run_named_agent", boom)
    payload = {
        "workspace": str(tmp_path),
        "run_id": "crash01",
        "agent_id": "orchestrator",
        "user_message": "hi",
        "pending": [],
        "completed": [],
    }
    out = ActivityEnvironment().run(acts.run_named_agent_activity, payload)
    assert out["status"] == "failed"
    assert "Install anthropic" in out["final_text"]
    events, _ = read_events_since(tmp_path, "crash01", 0)
    assert any(e["type"] == "error" for e in events)


def test_activity_billing_crash_becomes_paused(tmp_path: Path, monkeypatch):
    pytest.importorskip("temporalio")
    from temporalio.testing import ActivityEnvironment

    import harness.temporal.activities as acts

    def boom(*_a, **_k):
        raise RuntimeError("402 Payment Required: insufficient credits")

    monkeypatch.setattr(acts, "run_named_agent", boom)
    payload = {
        "workspace": str(tmp_path),
        "run_id": "crash02",
        "agent_id": "coder",
        "user_message": "hi",
    }
    out = ActivityEnvironment().run(acts.run_named_agent_activity, payload)
    assert out["status"] == "paused_billing"
    assert out["error_class"] == "billing"
