"""Phase 1: the loop is made of steps over one serialisable state."""

from __future__ import annotations

import json
from types import SimpleNamespace as NS

import pytest

from agent_tools import Tool
from harness.checkpoints import CheckpointStore
from harness.coder import run_coder
from harness.loop import run_agent
from harness.steps import (
    AgentState,
    StepEnv,
    advance,
    next_action,
)


def use(id_, name, **inp):
    return NS(type="tool_use", id=id_, name=name, input=inp)


def text(t):
    return NS(type="text", text=t)


def resp(*blocks, stop="tool_use"):
    return NS(content=list(blocks), stop_reason=stop)


def echo_tool(log: list[str] | None = None) -> Tool:
    def handler(inp):
        if log is not None:
            log.append(inp["x"])
        return f"echo:{inp['x']}"

    return Tool("echo", "echo", {"type": "object", "properties": {"x": {"type": "string"}}}, handler)


class Client:
    """Replays canned responses, starting after ``skip`` model calls."""

    def __init__(self, responses, skip=0):
        self.responses = list(responses)[skip:]
        self.messages = self

    def create(self, **kw):
        item = self.responses.pop(0)
        if isinstance(item, BaseException):
            raise item
        return item


SCRIPT = [
    resp(text("plan one"), use("a", "echo", x="1")),
    resp(use("b", "echo", x="2"), use("c", "echo", x="3")),  # two tool calls in one turn
    resp(text("all done"), stop="end_turn"),
]


def fresh_state(max_turns=10):
    return AgentState.start(agent="coder", model="m", system="sys", tools=[echo_tool()],
                            user_message="go", max_turns=max_turns)


def env_for(client, checkpoint=None):
    return StepEnv(client=client, system="sys", tools=[echo_tool()], checkpoint=checkpoint)


def run_to_end(state, env):
    while advance(state, env):
        pass
    return state


# ---- next_action is pure ----------------------------------------------------

def test_next_action_cases():
    s = fresh_state()
    before = json.dumps(s.to_dict(), sort_keys=True)
    assert next_action(s).kind == "model"
    assert json.dumps(s.to_dict(), sort_keys=True) == before  # reads only

    s.messages.append({"role": "assistant", "content": [use("a", "echo", x="1")]})
    act = next_action(s)
    assert act.kind == "tools" and [b.id for b in act.tool_uses] == ["a"]

    s.messages.append({"role": "user", "content": [{"type": "tool_result"}]})
    s.turn = 10
    assert next_action(s).kind == "max_turns"

    s.status = "completed"
    assert next_action(s).kind == "done"


# ---- state to JSON and back -------------------------------------------------

def test_state_roundtrips_through_json_after_every_step():
    state, env = fresh_state(), env_for(Client(SCRIPT))
    seen = [state.to_dict()]
    while advance(state, env):
        seen.append(state.to_dict())
    seen.append(state.to_dict())
    for snap in seen:
        again = AgentState.from_dict(json.loads(json.dumps(snap)))
        assert again.to_dict() == snap


def test_dump_and_load_file(tmp_path):
    state = run_to_end(fresh_state(), env_for(Client(SCRIPT)))
    state.dump(tmp_path / "sub" / "state.json")
    assert AgentState.load(tmp_path / "sub" / "state.json").to_dict() == state.to_dict()


# ---- kill after any step, resume, same result -------------------------------

def _final(state):
    d = state.to_dict()
    return {k: d[k] for k in ("messages", "turn", "calls", "last_text", "status", "stop_reason")}


def test_kill_after_any_step_and_resume_gives_the_same_result():
    log_full: list[str] = []
    full = fresh_state()
    full_env = StepEnv(client=Client(SCRIPT), system="sys", tools=[echo_tool(log_full)])
    steps = 0
    while advance(full, full_env):
        steps += 1
    steps += 1
    expected = _final(full)
    assert expected["status"] == "completed" and expected["turn"] == 3
    assert log_full == ["1", "2", "3"]

    for k in range(steps + 1):  # stop after k steps (0 = before anything runs)
        log: list[str] = []
        state = fresh_state()
        env1 = StepEnv(client=Client(SCRIPT), system="sys", tools=[echo_tool(log)])
        for _ in range(k):
            if not advance(state, env1):
                break
        # "crash": only the JSON survives
        restored = AgentState.from_dict(json.loads(json.dumps(state.to_dict())))
        env2 = StepEnv(client=Client(SCRIPT, skip=restored.turn), system="sys",
                       tools=[echo_tool(log)])
        run_to_end(restored, env2)
        assert _final(restored) == expected, f"differs when stopped after {k} steps"
        assert log == ["1", "2", "3"], f"a tool ran twice or was skipped after {k} steps"


def test_resume_in_the_middle_of_a_tool_batch():
    """The state has the assistant's tool calls but no results yet: next step runs the tools."""
    state = fresh_state()
    state.messages.append({"role": "assistant", "content": [use("a", "echo", x="1")]})
    state.turn = 1
    log: list[str] = []
    env = StepEnv(client=Client([resp(text("fin"), stop="end_turn")]), system="sys",
                  tools=[echo_tool(log)])
    run_to_end(state, env)
    assert log == ["1"] and state.status == "completed" and state.last_text == "fin"


# ---- run_agent is still the same loop ---------------------------------------

def test_run_agent_accepts_a_saved_state_object():
    state = fresh_state()
    advance(state, env_for(Client(SCRIPT)))  # one model turn done
    result = run_agent(client=Client(SCRIPT, skip=state.turn), model="m", system="sys",
                       tools=[echo_tool()], user_message="ignored", state=state)
    assert result.status == "completed" and result.turns == 3 and result.final_text == "all done"
    assert result.tool_calls == [("echo", False)] * 3


def test_state_file_resume_after_a_crash(tmp_path):
    path = tmp_path / "state.json"
    crash = RuntimeError("402 Payment Required: insufficient credits")
    first = run_agent(client=Client([SCRIPT[0], crash]), model="m", system="sys",
                      tools=[echo_tool()], user_message="go", state_file=path)
    assert first.status == "paused_billing"
    saved = json.loads(path.read_text())
    assert saved["status"] == "paused_billing" and saved["turn"] == 1

    second = run_agent(client=Client(SCRIPT, skip=1), model="m", system="sys",
                       tools=[echo_tool()], user_message="go", state_file=path, resume=True)
    assert second.status == "completed" and second.final_text == "all done"
    assert json.loads(path.read_text())["status"] == "completed"


def test_state_file_resume_after_a_non_billing_error(tmp_path):
    path = tmp_path / "state.json"
    boom = ConnectionError("network down")
    first = run_agent(client=Client([SCRIPT[0], boom]), model="m", system="sys",
                      tools=[echo_tool()], user_message="go", state_file=path)
    assert first.status == "failed" and first.stop_reason.startswith("error:")
    second = run_agent(client=Client(SCRIPT, skip=1), model="m", system="sys",
                       tools=[echo_tool()], user_message="go", state_file=path, resume=True)
    assert second.status == "completed"


def test_checkpoint_resume_still_works_with_steps(tmp_path, monkeypatch):
    monkeypatch.setenv("AGENT_WORKSPACE", str(tmp_path))
    store = CheckpointStore(tmp_path, "r1")
    crash = RuntimeError("402 Payment Required: insufficient credits")
    first = run_agent(client=Client([SCRIPT[0], crash]), model="m", system="sys",
                      tools=[echo_tool()], user_message="go", agent="coder", checkpoint=store)
    assert first.status == "paused_billing" and first.turns == 1
    assert store.load_turn("coder")["status"] == "paused_billing"
    second = run_agent(client=Client(SCRIPT, skip=1), model="m", system="sys",
                       tools=[echo_tool()], user_message="go", agent="coder",
                       checkpoint=store, resume=True)
    assert second.status == "completed" and second.turns == 3
    assert [e["tool"] for e in store.read_ledger()] == ["echo"] * 3


def test_coder_cli_state_file(tmp_path, monkeypatch):
    monkeypatch.setenv("AGENT_WORKSPACE", str(tmp_path))
    (tmp_path / "spec.md").write_text("REQ-1")
    path = tmp_path / "s.json"
    crash = RuntimeError("402 Payment Required: insufficient credits")
    first = run_coder(["spec.md"], client=Client([resp(use("t", "read_file", path="spec.md")), crash]),
                      model="m", state_file=path)
    assert first.status == "paused_billing"
    second = run_coder(["spec.md"], client=Client([resp(text("ok"), stop="end_turn")]),
                       model="m", state_file=path, resume=True)
    assert second.status == "completed" and second.final_text == "ok"


def test_a_model_error_puts_its_message_in_the_events():
    events = []
    boom = LookupError("404 model is no longer available")
    result = run_agent(client=Client([boom]), model="m", system="sys", tools=[echo_tool()],
                       user_message="go", on_event=events.append)
    assert result.status == "failed"
    errors = [e for e in events if e["type"] == "error"]
    assert len(errors) == 1 and "no longer available" in errors[0]["message"]
