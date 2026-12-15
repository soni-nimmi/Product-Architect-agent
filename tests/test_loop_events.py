"""Plan → act → observe events from the agent loop."""

from types import SimpleNamespace as NS

from agent_tools import Tool, ToolResult
from harness.loop import run_agent


def use(id_, name, **inp):
    return NS(type="tool_use", id=id_, name=name, input=inp)


def resp(*blocks, stop="tool_use"):
    return NS(content=list(blocks), stop_reason=stop)


class Scripted:
    def __init__(self, *responses):
        self.responses = list(responses)
        self.messages = self

    def create(self, **kw):
        return self.responses.pop(0)


def test_emits_plan_act_observe_for_tool_turn():
    events = []
    echo = Tool(
        name="echo",
        description="x" * 220,
        input_schema={"type": "object", "properties": {"q": {"type": "string"}}, "required": ["q"]},
        handler=lambda inp: f"got {inp['q']}",
    )
    client = Scripted(
        resp(NS(type="text", text="I will echo."), use("1", "echo", q="hi")),
        resp(NS(type="text", text="Done."), stop="end_turn"),
    )
    result = run_agent(
        client=client, model="m", system="s", tools=[echo],
        user_message="go", on_event=events.append, agent="frontend",
    )
    assert result.stop_reason == "end_turn"
    types = [e["type"] for e in events]
    assert types[0] == "agent_start"
    assert "phase" in types and "plan" in types and "act" in types and "observe" in types
    act = next(e for e in events if e["type"] == "act")
    obs = next(e for e in events if e["type"] == "observe")
    assert act["agent"] == "frontend" and act["name"] == "echo"
    assert obs["content"].startswith("got hi") and obs["is_error"] is False
    assert events[-2]["type"] == "agent_end"
    assert events[-1]["type"] == "done"
