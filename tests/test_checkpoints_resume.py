"""Turn + stage checkpoints and billing pause/resume."""

from __future__ import annotations

from types import SimpleNamespace as NS

import pytest

from agent_tools import Tool
from harness.checkpoints import CheckpointStore, new_run_id
from harness.contract import classify_exception
from harness.loop import run_agent
from harness.pipeline import run_live_pipeline
from harness.runners import RUNNERS


def use(id_, name, **inp):
    return NS(type="tool_use", id=id_, name=name, input=inp)


def resp(*blocks, stop="tool_use"):
    return NS(content=list(blocks), stop_reason=stop)


class Scripted:
    def __init__(self, *responses):
        self.responses = list(responses)
        self.messages = self
        self.requests = []

    def create(self, **kw):
        self.requests.append(kw)
        if not self.responses:
            raise RuntimeError("402 Payment Required: insufficient credits")
        item = self.responses.pop(0)
        if isinstance(item, BaseException):
            raise item
        return item


class BillingError(Exception):
    status_code = 402

    def __str__(self) -> str:
        return "402 Payment Required: insufficient credits"


@pytest.fixture(autouse=True)
def ws(tmp_path, monkeypatch):
    monkeypatch.setenv("AGENT_WORKSPACE", str(tmp_path))
    return tmp_path


def test_classify_billing():
    assert classify_exception(BillingError()) == "billing"
    assert classify_exception(RuntimeError("rate limit exceeded")) == "rate_limit"


def test_turn_checkpoint_and_resume_after_billing(ws):
    echo = Tool(
        name="echo",
        description="x" * 220,
        input_schema={"type": "object", "properties": {"q": {"type": "string"}}, "required": ["q"]},
        handler=lambda inp: f"got {inp['q']}",
    )
    store = CheckpointStore(ws, new_run_id())
    client = Scripted(
        resp(NS(type="text", text="echoing"), use("1", "echo", q="hi")),
        BillingError(),
    )
    first = run_agent(
        client=client, model="m", system="s", tools=[echo],
        user_message="go", agent="coder", checkpoint=store,
    )
    assert first.status == "paused_billing"
    assert first.error_class == "billing"
    saved = store.load_turn("coder")
    assert saved is not None
    assert saved["status"] == "paused_billing"
    assert len(saved["messages"]) >= 2  # user + assistant(+tools)

    # Resume: next LLM call succeeds.
    client.responses = [resp(NS(type="text", text="all done"), stop="end_turn")]
    second = run_agent(
        client=client, model="m", system="s", tools=[echo],
        user_message="go", agent="coder", checkpoint=store, resume=True,
    )
    assert second.status == "completed"
    assert second.stop_reason == "end_turn"
    assert second.final_text == "all done"
    # Resumed run should have more than the initial user message in the request.
    assert len(client.requests[-1]["messages"]) >= 3


def test_all_runners_registered():
    for agent in (
        "orchestrator",
        "product-architect-designer",
        "data-modeling",
        "backend",
        "frontend",
        "coder",
        "qa",
    ):
        assert agent in RUNNERS


def test_pipeline_stage_checkpoint_skips_completed_orchestrator(ws):
    """After orchestrator completes, a billing pause mid-coder resumes without re-running orch."""

    def orch_ok(*_a, **_k):
        from harness.contract import AgentResult
        (ws / "live").mkdir(parents=True, exist_ok=True)
        (ws / "live" / "plan.md").write_text(
            "## Goal\ngreet\n## Agents\n- coder\n## Next step\nimplement\n",
            encoding="utf-8",
        )
        return AgentResult(
            agent_id="orchestrator", status="completed", stop_reason="end_turn",
            turns=1, final_text="plan ready",
        )

    calls = {"coder": 0}

    def coder_pause_then_ok(ctx, **_k):
        from harness.contract import AgentResult
        calls["coder"] += 1
        if calls["coder"] == 1:
            return AgentResult(
                agent_id="coder", status="paused_billing", stop_reason="paused_billing",
                turns=2, error_class="billing", final_text="paused",
            )
        return AgentResult(
            agent_id="coder", status="completed", stop_reason="end_turn",
            turns=3, final_text="coded",
        )

    monkey_runners = {
        "orchestrator": orch_ok,
        "coder": coder_pause_then_ok,
    }
    import harness.pipeline as pipe
    import harness.runners as runners_mod

    original = dict(runners_mod.RUNNERS)
    try:
        runners_mod.RUNNERS.clear()
        runners_mod.RUNNERS.update(monkey_runners)
        pipe.RUNNERS.clear()
        pipe.RUNNERS.update(monkey_runners)

        events = []
        out = run_live_pipeline(
            "build greet",
            workspace=ws,
            client=object(),
            model="m",
            on_event=events.append,
            run_id="testrun01",
        )
        assert out["status"] == "paused_billing"
        assert out["run_id"] == "testrun01"
        store = CheckpointStore(ws, "testrun01")
        stage = store.load_stage()
        assert stage["status"] == "paused_billing"
        assert "orchestrator" in stage["completed_agents"]
        assert stage["current_agent"] == "coder"

        orch_calls = {"n": 0}

        def orch_should_not_run(*_a, **_k):
            orch_calls["n"] += 1
            return orch_ok()

        runners_mod.RUNNERS["orchestrator"] = orch_should_not_run
        pipe.RUNNERS["orchestrator"] = orch_should_not_run

        out2 = run_live_pipeline(
            "build greet",
            workspace=ws,
            client=object(),
            model="m",
            on_event=events.append,
            run_id="testrun01",
            resume=True,
        )
        assert out2["status"] == "completed"
        assert orch_calls["n"] == 0
        assert calls["coder"] == 2
    finally:
        runners_mod.RUNNERS.clear()
        runners_mod.RUNNERS.update(original)
        pipe.RUNNERS.clear()
        pipe.RUNNERS.update(original)
