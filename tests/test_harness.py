import ast
from types import SimpleNamespace as NS

import pytest

from agent_tools import assert_has_graphify, tools_for_agent
from harness import load_prompt, run_agent, system_prompt_for
from harness.coder import run_coder


@pytest.fixture(autouse=True)
def ws(tmp_path, monkeypatch):
    monkeypatch.setenv("AGENT_WORKSPACE", str(tmp_path))
    return tmp_path


def use(id_, name, **inp):
    return NS(type="tool_use", id=id_, name=name, input=inp)


def resp(*blocks, stop="tool_use"):
    return NS(content=list(blocks), stop_reason=stop)


class Scripted:
    """Fake Anthropic client that replays canned responses and records requests."""
    def __init__(self, *responses):
        self.responses, self.requests = list(responses), []
        self.messages = self

    def create(self, **kw):
        self.requests.append({**kw, "messages": list(kw["messages"])})
        return self.responses.pop(0)


def test_coder_end_to_end_reads_prd_writes_and_ast_edits_code(ws):
    (ws / "prd.md").write_text("REQ-1: greet(name) returns 'Hello, <name>'.\n")
    client = Scripted(
        resp(use("t1", "read_file", path="prd.md")),
        resp(use("t2", "write_file", path="app.py",
                 content='def greet(name):\n    return name\n')),
        resp(use("t3", "ast_edit", path="app.py", operation="replace", symbol="greet",
                 code='def greet(name):\n    """Implements REQ-1."""\n    return f"Hello, {name}"')),
        resp(use("t4", "ast_outline", path="app.py"), use("t5", "nope")),
        resp(NS(type="text", text="Done: REQ-1 implemented in app.py."), stop="end_turn"),
    )
    result = run_coder(["prd.md"], client=client, model="m", tools=tools_for_agent("coder"))

    assert result.stop_reason == "end_turn" and result.turns == 5
    assert result.final_text.startswith("Done")
    code = (ws / "app.py").read_text()
    assert 'return f"Hello, {name}"' in code and "REQ-1" in code
    ast.parse(code)
    assert result.tool_calls == [("read_file", False), ("write_file", False),
                                 ("ast_edit", False), ("ast_outline", False), ("nope", True)]

    # tool results are fed back with matching ids, and errors are flagged
    last_user = client.requests[-1]["messages"][-1]["content"]
    assert [r["tool_use_id"] for r in last_user] == ["t4", "t5"]
    assert last_user[1]["is_error"] and "Unknown tool" in last_user[1]["content"]
    assert "app.py" in last_user[0]["content"] and "def greet" in last_user[0]["content"]
    # first request carries the system prompt, coder tools, and the spec path
    first = client.requests[0]
    tool_names = {t["name"] for t in first["tools"]}
    assert "Coder" in first["system"] and len(first["tools"]) == len(tools_for_agent("coder"))
    assert {"read_file", "find", "graphify_build", "ast_edit"}.issubset(tool_names)
    assert "graphify" in first["system"].lower() and "shared_tools" in first["system"]
    assert "prd.md" in first["messages"][0]["content"]


def test_tool_failure_does_not_crash_the_loop(ws):
    client = Scripted(
        resp(use("a", "read_file", path="missing.md")),
        resp(NS(type="text", text="gap reported"), stop="end_turn"),
    )
    r = run_agent(client=client, model="m", system="s", tools=tools_for_agent("coder"),
                  user_message="go")
    assert r.stop_reason == "end_turn" and r.tool_calls == [("read_file", True)]


def test_max_turns_stops_a_runaway_agent(ws):
    client = Scripted(*[resp(use(f"t{i}", "read_file", path="x")) for i in range(5)])
    r = run_agent(client=client, model="m", system="s", tools=tools_for_agent("coder"),
                  user_message="go", max_turns=3)
    assert r.stop_reason == "max_turns" and r.turns == 3 and len(client.requests) == 3


def test_max_tokens_and_events(ws):
    events = []
    client = Scripted(resp(NS(type="text", text="cut off"), stop="max_tokens"))
    r = run_agent(client=client, model="m", system="s", tools=[], user_message="go",
                  on_event=events.append)
    assert r.stop_reason == "max_tokens" and r.final_text == "cut off"
    assert events[-1]["type"] == "done"


def test_run_coder_requires_specs():
    with pytest.raises(ValueError):
        run_coder([], client=Scripted())


# ---- prompts ----

@pytest.mark.parametrize("name,needle", [
    ("orchestrator-agent.md", "Orchestrator and Reconciler"),
    ("coder-agent.md", "You are the Coder"),
    ("backend-agent.md", "Backend Engineer"),
    ("product-architect-designer-agent.md", "Product Architect"),
])
def test_prompt_files_load(name, needle):
    text = load_prompt(name)
    assert needle in text and "```" not in text and "# " not in text.splitlines()[0]


def test_system_prompt_adds_skills_only_when_manifest_exists():
    assert "required_skills" not in system_prompt_for("coder", "coder-agent.md")


@pytest.mark.parametrize("agent,prompt", [
    ("coder", "coder-agent.md"),
    ("orchestrator", "orchestrator-agent.md"),
    ("backend", "backend-agent.md"),
    ("product-architect-designer", "product-architect-designer-agent.md"),
])
def test_every_agent_prompt_gets_graphify_shared_block(agent, prompt):
    text = system_prompt_for(agent, prompt)
    assert '<shared_tools name="graphify">' in text
    assert "find" in text and "graphify_build" in text
