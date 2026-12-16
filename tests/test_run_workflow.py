"""Phase 5: RunWorkflow (stages, parallel child workflows, needs_attention, signals).

The whole flow runs with fake activities (no model, no network) on Temporal's
time-skipping test server.
"""

from __future__ import annotations

import asyncio
import threading
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import pytest

from harness.stage_table import CANONICAL_ORDER, STAGES, group_stages

FOLLOW_ON = [
    "product-architect-designer", "web-fetching", "data-modeling", "backend", "frontend",
    "qa", "reconciler", "coder",
]


# ---- stage table (pure) -----------------------------------------------------

def test_group_stages_orders_and_groups():
    got = group_stages(["coder", "frontend", "qa", "backend", "orchestrator", "web-fetching"])
    assert got == [["orchestrator"], ["web-fetching"], ["backend", "frontend"], ["qa"], ["coder"]]


def test_group_stages_unknown_agent_goes_last():
    assert group_stages(["mystery", "coder"]) == [["coder"], ["mystery"]]


def test_stage_table_covers_every_runner():
    from harness.runners import RUNNERS

    assert set(CANONICAL_ORDER) == set(RUNNERS)
    assert len(STAGES) == 7


# ---- fake activities --------------------------------------------------------

def _result(agent: str, status: str = "completed", stop: str = "end_turn", text: str = "") -> dict:
    return {
        "agent_id": agent, "status": status, "stop_reason": stop, "turns": 1,
        "final_text": text or f"done {agent}", "error_class": "billing" if status == "paused_billing" else None,
        "artifact_paths": [], "tool_calls": [], "messages": [],
    }


class Fake:
    """Scripted activities. ``script[agent]`` is a list of statuses, used in order."""

    def __init__(self, pending: list[str], follow_on: list[str], script: dict | None = None):
        self.pending, self.follow_on = pending, follow_on
        self.script = {k: list(v) for k, v in (script or {}).items()}
        self.runs: list[tuple[str, bool, bool]] = []  # agent, resume, fresh
        self.order: list[str] = []
        self.collected: list[str] = []
        self.skipped: list[str] = []
        self.events: list[dict] = []
        self.stages: list[dict] = []
        self.reopened: list[str] = []
        self.reopen_resume = False
        self.barrier = threading.Barrier(2, timeout=15)
        self.parallel_pairs = {"web-fetching", "data-modeling"}
        self.check_parallel = False

    def activities(self):
        from temporalio import activity

        fake = self

        @activity.defn(name="pipeline_bootstrap")
        def pipeline_bootstrap(p: dict) -> dict:
            return {"ok": True, "user_message": p["user_message"], "completed": [],
                    "pending": list(fake.pending), "current_agent": None, "model": "m",
                    "workspace": p["workspace"], "run_id": p["run_id"]}

        @activity.defn(name="run_named_agent_activity")
        def run_named_agent_activity(p: dict) -> dict:
            agent = p["agent_id"]
            fake.runs.append((agent, bool(p.get("resume")), bool(p.get("fresh"))))
            fake.order.append(agent)
            if fake.check_parallel and agent in fake.parallel_pairs:
                fake.barrier.wait()  # both must be running at the same time
            seq = fake.script.get(agent)
            status = seq.pop(0) if seq else "completed"
            stop = {"failed": "max_turns", "paused_billing": "paused_billing"}.get(status, "end_turn")
            return _result(agent, status, stop, text="boom" if status == "failed" else "")

        @activity.defn(name="resolve_follow_on_activity")
        def resolve_follow_on_activity(p: dict) -> list:
            return list(fake.follow_on)

        @activity.defn(name="save_stage_activity")
        def save_stage_activity(p: dict) -> dict:
            fake.stages.append({"status": p["status"], "pending": list(p["pending"]),
                                "completed": list(p["completed"])})
            return p

        @activity.defn(name="emit_pipeline_event")
        def emit_pipeline_event(p: dict) -> None:
            fake.events.append(p["event"])

        @activity.defn(name="mark_idle_agents")
        def mark_idle_agents(p: dict) -> None:
            return None

        @activity.defn(name="reopen_agent")
        def reopen_agent(p: dict) -> dict:
            fake.reopened.append(p["agent_id"])
            return {"resume": fake.reopen_resume, "fresh": not fake.reopen_resume, "from_turn": 0}

        @activity.defn(name="collect_prd")
        def collect_prd(p: dict) -> dict:
            fake.collected.append(p["agent_id"])
            return {"collected": True}

        @activity.defn(name="record_skip")
        def record_skip(p: dict) -> dict:
            fake.skipped.append(p["agent_id"])
            return {"path": "live/skipped-agents.md"}

        return [pipeline_bootstrap, run_named_agent_activity, resolve_follow_on_activity,
                save_stage_activity, emit_pipeline_event, mark_idle_agents, reopen_agent,
                collect_prd, record_skip]


@asynccontextmanager
async def running(fake: Fake, tmp_path: Path, run_id: str):
    from temporalio.testing import WorkflowEnvironment
    from temporalio.worker import Worker

    from harness.temporal.workflow import AgentWorkflow, RunWorkflow

    executor = ThreadPoolExecutor(max_workers=8)
    async with await WorkflowEnvironment.start_time_skipping() as env:
        queue = f"q-{run_id}"
        async with Worker(
            env.client, task_queue=queue, workflows=[RunWorkflow, AgentWorkflow],
            activities=fake.activities(), activity_executor=executor,
        ):
            handle = await env.client.start_workflow(
                RunWorkflow.run,
                {"user_message": "build", "workspace": str(tmp_path), "run_id": run_id,
                 "model": "m", "max_turns": 3, "max_tokens": 500, "resume": False},
                id=run_id, task_queue=queue,
            )
            yield handle
    executor.shutdown(wait=False)


async def wait_for(handle, predicate, tries: int = 200) -> dict[str, Any]:
    from harness.temporal.workflow import RunWorkflow

    for _ in range(tries):
        snap = await handle.query(RunWorkflow.snapshot)
        if predicate(snap):
            return snap
        await asyncio.sleep(0.05)
    raise AssertionError(f"condition not reached; last snapshot: {snap}")


# ---- tests ------------------------------------------------------------------

@pytest.mark.asyncio
async def test_full_flow_runs_in_stages_with_parallel_agents(tmp_path):
    fake = Fake(["orchestrator"], FOLLOW_ON)
    fake.check_parallel = True  # web-fetching + data-modeling must overlap, or the barrier breaks
    async with running(fake, tmp_path, "flow01") as handle:
        result = await handle.result()

    assert result["status"] == "completed" and result["backend"] == "temporal"
    assert fake.order[0] == "orchestrator"
    assert fake.order[1] == "product-architect-designer"
    assert set(fake.order[2:4]) == {"web-fetching", "data-modeling"}
    assert set(fake.order[4:6]) == {"backend", "frontend"}
    assert fake.order[6:] == ["qa", "reconciler", "coder"]
    assert sorted(fake.collected) == sorted(["orchestrator", *FOLLOW_ON])
    assert fake.stages[-1]["status"] == "completed" and fake.stages[-1]["pending"] == []
    assert any(e["type"] == "pipeline_done" and e["status"] == "completed" for e in fake.events)


@pytest.mark.asyncio
async def test_failed_agent_needs_attention_and_retry_runs_it_alone(tmp_path):
    from harness.temporal.workflow import RunWorkflow

    fake = Fake(["orchestrator"], FOLLOW_ON, script={"backend": ["failed", "completed"]})
    async with running(fake, tmp_path, "retry01") as handle:
        snap = await wait_for(handle, lambda s: s["status"] == "needs_attention")
        assert snap["needs_attention"] == ["backend"]
        assert snap["agents"]["frontend"] == "completed"  # the sibling was not cancelled
        assert "qa" not in fake.order  # the next stage waits for the user
        assert any(e.get("reason") == "attention" for e in fake.events)

        await handle.signal(RunWorkflow.retry_agent, "backend")
        result = await handle.result()

    assert result["status"] == "completed"
    assert fake.reopened == ["backend"]
    assert [r for r in fake.runs if r[0] == "backend"] == [
        ("backend", False, False), ("backend", False, True),  # retry starts fresh (turn was finished)
    ]
    assert [r for r in fake.runs if r[0] == "frontend"] == [("frontend", False, False)]
    assert fake.order.index("qa") > fake.order.index("backend", fake.order.index("backend") + 1)


@pytest.mark.asyncio
async def test_retry_continues_saved_state_when_it_can(tmp_path):
    from harness.temporal.workflow import RunWorkflow

    fake = Fake(["orchestrator"], ["backend"], script={"backend": ["failed", "completed"]})
    fake.reopen_resume = True
    async with running(fake, tmp_path, "retry02") as handle:
        await wait_for(handle, lambda s: s["status"] == "needs_attention")
        await handle.signal(RunWorkflow.retry_agent, "backend")
        await handle.result()
    assert [r for r in fake.runs if r[0] == "backend"][-1] == ("backend", True, False)


@pytest.mark.asyncio
async def test_skip_failed_agent_continues_and_records_it(tmp_path):
    from harness.temporal.workflow import RunWorkflow

    fake = Fake(["orchestrator"], FOLLOW_ON, script={"backend": ["failed"]})
    async with running(fake, tmp_path, "skip01") as handle:
        await wait_for(handle, lambda s: s["status"] == "needs_attention")
        await handle.signal(RunWorkflow.skip_agent, "backend")
        result = await handle.result()

    assert result["status"] == "completed" and result["skipped"] == ["backend"]
    assert fake.skipped == ["backend"]
    assert fake.order.count("backend") == 1
    assert "coder" in fake.order
    assert any(e["type"] == "agent_skipped" and e["agent"] == "backend" for e in fake.events)


@pytest.mark.asyncio
async def test_stop_while_needs_attention(tmp_path):
    from harness.temporal.workflow import RunWorkflow

    fake = Fake(["orchestrator"], FOLLOW_ON, script={"backend": ["failed"]})
    async with running(fake, tmp_path, "stop01") as handle:
        await wait_for(handle, lambda s: s["status"] == "needs_attention")
        await handle.signal(RunWorkflow.stop)
        result = await handle.result()

    assert result["status"] == "stopped"
    assert "coder" not in fake.order
    assert fake.stages[-1]["status"] == "stopped"


@pytest.mark.asyncio
async def test_billing_pause_in_child_then_resume_signal(tmp_path):
    from harness.temporal.workflow import RunWorkflow

    fake = Fake(["coder"], [], script={"coder": ["paused_billing", "completed"]})
    async with running(fake, tmp_path, "bill01") as handle:
        snap = await wait_for(handle, lambda s: s["awaiting_billing_resume"])
        assert snap["status"] == "paused_billing" and snap["paused_agents"] == ["coder"]
        await handle.signal(RunWorkflow.resume_after_billing)
        result = await handle.result()

    assert result["status"] == "completed"
    assert fake.runs == [("coder", False, False), ("coder", True, False)]  # resumed from checkpoint
    assert any(e["type"] == "pipeline_paused" and e["reason"] == "billing" for e in fake.events)


@pytest.mark.asyncio
async def test_one_resume_signal_unpauses_every_paused_agent(tmp_path):
    from harness.temporal.workflow import RunWorkflow

    fake = Fake(
        ["orchestrator"], ["web-fetching", "data-modeling"],
        script={"web-fetching": ["paused_billing", "completed"],
                "data-modeling": ["paused_billing", "completed"]},
    )
    async with running(fake, tmp_path, "bill02") as handle:
        snap = await wait_for(handle, lambda s: len(s["paused_agents"]) == 2)
        assert snap["paused_agents"] == ["data-modeling", "web-fetching"]
        await handle.signal(RunWorkflow.resume_after_billing)
        result = await handle.result()

    assert result["status"] == "completed"
    for agent in ("web-fetching", "data-modeling"):
        assert [r for r in fake.runs if r[0] == agent] == [(agent, False, False), (agent, True, False)]


@pytest.mark.asyncio
async def test_stop_signal_reaches_a_paused_child(tmp_path):
    from harness.temporal.workflow import RunWorkflow

    fake = Fake(["coder"], [], script={"coder": ["paused_billing"]})
    async with running(fake, tmp_path, "stop02") as handle:
        await wait_for(handle, lambda s: s["awaiting_billing_resume"])
        await handle.signal(RunWorkflow.stop)
        result = await handle.result()
    assert result["status"] == "stopped"


# ---- real activities (no model) ---------------------------------------------

def test_reopen_agent_continues_or_clears(tmp_path):
    from temporalio.testing import ActivityEnvironment

    import harness.temporal.activities as acts
    from harness.checkpoints import CheckpointStore

    store = CheckpointStore(tmp_path, "r1")
    payload = {"workspace": str(tmp_path), "run_id": "r1", "agent_id": "backend"}

    # no saved turn: start fresh
    assert ActivityEnvironment().run(acts.reopen_agent, payload) == {
        "resume": False, "fresh": True, "from_turn": 0}

    for status, expect_resume in (("paused_billing", True), ("in_progress", True),
                                  ("failed", False), ("completed", False)):
        store.save_turn(agent_id="backend", turn=3, messages=[], model="m",
                        system_prompt_hash="h", tool_names=[], status=status)
        out = ActivityEnvironment().run(acts.reopen_agent, payload)
        assert out["resume"] is expect_resume, status
        assert (store.load_turn("backend") is not None) is expect_resume  # finished turns are cleared


def test_collect_prd_versions_each_snapshot(tmp_path):
    from temporalio.testing import ActivityEnvironment

    import harness.temporal.activities as acts

    (tmp_path / "prds").mkdir()
    (tmp_path / "prds" / "backend-prd.md").write_text("v1")
    payload = {"workspace": str(tmp_path), "run_id": "r1", "agent_id": "backend"}
    first = ActivityEnvironment().run(acts.collect_prd, payload)
    (tmp_path / "prds" / "backend-prd.md").write_text("v2")
    second = ActivityEnvironment().run(acts.collect_prd, payload)

    assert first["version"] == 1 and second["version"] == 2
    assert (tmp_path / first["artifact"]).read_text() == "v1"
    assert (tmp_path / second["artifact"]).read_text() == "v2"
    # an agent with no PRD (the coder) collects nothing
    assert ActivityEnvironment().run(acts.collect_prd, {**payload, "agent_id": "coder"})["collected"] is False


def test_record_skip_is_idempotent_and_reaches_the_reconciler(tmp_path):
    from temporalio.testing import ActivityEnvironment

    import harness.temporal.activities as acts

    payload = {"workspace": str(tmp_path), "agent_id": "backend", "reason": "max_turns"}
    for _ in range(2):
        ActivityEnvironment().run(acts.record_skip, payload)
    text = (tmp_path / "live" / "skipped-agents.md").read_text()
    assert text.count("- backend:") == 1

    from harness.contract import RunContext
    from harness.runners.orchestrator import run_reconciler

    class Capture:
        messages = None

        def __init__(self):
            self.messages = self
            self.task = None

        def create(self, **kw):
            from types import SimpleNamespace as NS
            self.task = kw["messages"][0]["content"]
            return NS(content=[NS(type="text", text="ok")], stop_reason="end_turn")

    client = Capture()
    run_reconciler(RunContext(run_id="r1", workspace=tmp_path, agent_id="reconciler",
                              user_message="x"), client=client)
    assert "skipped-agents.md" in str(client.task)
