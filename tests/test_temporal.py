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


@pytest.mark.asyncio
async def test_workflow_with_mocked_activities(tmp_path: Path):
    pytest.importorskip("temporalio")
    from concurrent.futures import ThreadPoolExecutor

    from temporalio import activity
    from temporalio.testing import WorkflowEnvironment
    from temporalio.worker import Worker

    from harness.temporal.workflow import AgentPipelineWorkflow

    calls = {"agents": []}
    executor = ThreadPoolExecutor(max_workers=4)

    @activity.defn(name="pipeline_bootstrap")
    def pipeline_bootstrap(payload: dict) -> dict:
        return {
            "ok": True,
            "user_message": payload["user_message"],
            "completed": [],
            "pending": ["orchestrator", "coder"],
            "current_agent": None,
            "model": "m",
            "workspace": payload["workspace"],
            "run_id": payload["run_id"],
        }

    @activity.defn(name="run_named_agent_activity")
    def run_named_agent_activity(payload: dict) -> dict:
        calls["agents"].append(payload["agent_id"])
        return {
            "agent_id": payload["agent_id"],
            "status": "completed",
            "stop_reason": "end_turn",
            "turns": 1,
            "final_text": f"done {payload['agent_id']}",
            "error_class": None,
            "artifact_paths": [],
            "tool_calls": [],
            "messages": [],
        }

    @activity.defn(name="resolve_follow_on_activity")
    def resolve_follow_on_activity(payload: dict) -> list:
        return []

    @activity.defn(name="save_stage_activity")
    def save_stage_activity(payload: dict) -> dict:
        return payload

    @activity.defn(name="emit_pipeline_event")
    def emit_pipeline_event(payload: dict) -> None:
        return None

    @activity.defn(name="mark_idle_agents")
    def mark_idle_agents(payload: dict) -> None:
        return None

    async with await WorkflowEnvironment.start_time_skipping() as env:
        async with Worker(
            env.client,
            task_queue="test-agent-pipeline",
            workflows=[AgentPipelineWorkflow],
            activities=[
                pipeline_bootstrap,
                run_named_agent_activity,
                resolve_follow_on_activity,
                save_stage_activity,
                emit_pipeline_event,
                mark_idle_agents,
            ],
            activity_executor=executor,
        ):
            result = await env.client.execute_workflow(
                AgentPipelineWorkflow.run,
                {
                    "user_message": "build greet",
                    "workspace": str(tmp_path),
                    "run_id": "wftest01",
                    "model": "m",
                    "max_turns": 3,
                    "max_tokens": 500,
                    "resume": False,
                },
                id="wftest01",
                task_queue="test-agent-pipeline",
            )
    executor.shutdown(wait=False)
    assert result["status"] == "completed"
    assert result["backend"] == "temporal"
    assert calls["agents"] == ["orchestrator", "coder"]


@pytest.mark.asyncio
async def test_workflow_billing_pause_and_signal(tmp_path: Path):
    pytest.importorskip("temporalio")
    from concurrent.futures import ThreadPoolExecutor

    from temporalio import activity
    from temporalio.testing import WorkflowEnvironment
    from temporalio.worker import Worker

    from harness.temporal.workflow import AgentPipelineWorkflow

    state = {"n": 0}
    executor = ThreadPoolExecutor(max_workers=4)

    @activity.defn(name="pipeline_bootstrap")
    def pipeline_bootstrap(payload: dict) -> dict:
        return {
            "ok": True,
            "user_message": payload["user_message"],
            "completed": [],
            "pending": ["coder"],
            "current_agent": None,
            "model": "m",
            "workspace": payload["workspace"],
            "run_id": payload["run_id"],
        }

    @activity.defn(name="run_named_agent_activity")
    def run_named_agent_activity(payload: dict) -> dict:
        state["n"] += 1
        if state["n"] == 1:
            return {
                "agent_id": "coder",
                "status": "paused_billing",
                "stop_reason": "paused_billing",
                "turns": 1,
                "final_text": "paused",
                "error_class": "billing",
                "artifact_paths": [],
                "tool_calls": [],
                "messages": [],
            }
        return {
            "agent_id": "coder",
            "status": "completed",
            "stop_reason": "end_turn",
            "turns": 2,
            "final_text": "done",
            "error_class": None,
            "artifact_paths": [],
            "tool_calls": [],
            "messages": [],
        }

    @activity.defn(name="resolve_follow_on_activity")
    def resolve_follow_on_activity(payload: dict) -> list:
        return []

    @activity.defn(name="save_stage_activity")
    def save_stage_activity(payload: dict) -> dict:
        return payload

    @activity.defn(name="emit_pipeline_event")
    def emit_pipeline_event(payload: dict) -> None:
        return None

    @activity.defn(name="mark_idle_agents")
    def mark_idle_agents(payload: dict) -> None:
        return None

    async with await WorkflowEnvironment.start_time_skipping() as env:
        async with Worker(
            env.client,
            task_queue="test-agent-pipeline-billing",
            workflows=[AgentPipelineWorkflow],
            activities=[
                pipeline_bootstrap,
                run_named_agent_activity,
                resolve_follow_on_activity,
                save_stage_activity,
                emit_pipeline_event,
                mark_idle_agents,
            ],
            activity_executor=executor,
        ):
            handle = await env.client.start_workflow(
                AgentPipelineWorkflow.run,
                {
                    "user_message": "build",
                    "workspace": str(tmp_path),
                    "run_id": "bill01",
                    "model": "m",
                    "max_turns": 3,
                    "max_tokens": 500,
                    "resume": False,
                },
                id="bill01",
                task_queue="test-agent-pipeline-billing",
            )
            # Wait until workflow reports paused
            for _ in range(50):
                snap = await handle.query(AgentPipelineWorkflow.snapshot)
                if snap.get("status") == "paused_billing":
                    break
                await env.sleep(0.05)
            assert (await handle.query(AgentPipelineWorkflow.snapshot))["status"] == "paused_billing"
            await handle.signal(AgentPipelineWorkflow.resume_after_billing)
            result = await handle.result()
    executor.shutdown(wait=False)
    assert result["status"] == "completed"
    assert state["n"] == 2
