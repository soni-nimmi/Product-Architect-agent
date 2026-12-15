from types import SimpleNamespace as NS

import pytest

from agent_tools import READ_FILE, WRITE_FILE, default_tools, make_web_search_tool


@pytest.fixture(autouse=True)
def workspace(tmp_path, monkeypatch):
    monkeypatch.setenv("AGENT_WORKSPACE", str(tmp_path))
    return tmp_path


# ---------- write_file ----------

def test_write_creates_file_and_parents(workspace):
    r = WRITE_FILE.run({"path": "out/prd.md", "content": "# PRD\nline2\n"})
    assert not r.is_error and "Created" in r.content and "2 lines" in r.content
    assert (workspace / "out/prd.md").read_text() == "# PRD\nline2\n"


def test_write_refuses_overwrite_by_default(workspace):
    (workspace / "a.md").write_text("old")
    r = WRITE_FILE.run({"path": "a.md", "content": "new"})
    assert r.is_error and "overwrite=true" in r.content
    assert (workspace / "a.md").read_text() == "old"


def test_write_overwrite(workspace):
    (workspace / "a.md").write_text("old")
    r = WRITE_FILE.run({"path": "a.md", "content": "new", "overwrite": True})
    assert not r.is_error and "Overwrote" in r.content
    assert (workspace / "a.md").read_text() == "new"
    assert [p.name for p in workspace.iterdir()] == ["a.md"]  # no temp files left


@pytest.mark.parametrize("bad", ["../x.md", "/etc/x.md", "a/../../x.md"])
def test_paths_outside_workspace_rejected(bad):
    assert WRITE_FILE.run({"path": bad, "content": "x"}).is_error
    assert READ_FILE.run({"path": bad}).is_error


def test_symlink_escape_rejected(workspace, tmp_path_factory):
    outside = tmp_path_factory.mktemp("outside")
    (outside / "secret.txt").write_text("s")
    (workspace / "link").symlink_to(outside)
    assert READ_FILE.run({"path": "link/secret.txt"}).is_error


def test_write_validation():
    assert WRITE_FILE.run({"content": "x"}).is_error
    assert WRITE_FILE.run({"path": "a.md"}).is_error
    assert WRITE_FILE.run({"path": "a.md", "content": "x", "overwrite": "yes"}).is_error


# ---------- read_file ----------

def test_read_numbers_lines(workspace):
    (workspace / "a.txt").write_text("one\ntwo\nthree\n")
    r = READ_FILE.run({"path": "a.txt"})
    assert r.content == "1\tone\n2\ttwo\n3\tthree"


def test_read_pagination(workspace):
    (workspace / "big.txt").write_text("\n".join(f"l{i}" for i in range(1, 11)))
    r = READ_FILE.run({"path": "big.txt", "offset": 3, "limit": 2})
    assert r.content.startswith("3\tl3\n4\tl4")
    assert "offset=5" in r.content and "of 10" in r.content


def test_read_errors(workspace):
    (workspace / "bin.dat").write_bytes(b"\xff\xfe\x00\x80")
    (workspace / "d").mkdir()
    (workspace / "e.txt").write_text("")
    assert "not UTF-8" in READ_FILE.run({"path": "bin.dat"}).content
    assert READ_FILE.run({"path": "missing.txt"}).is_error
    assert READ_FILE.run({"path": "d"}).is_error
    assert "empty" in READ_FILE.run({"path": "e.txt"}).content
    assert READ_FILE.run({"path": "e.txt", "offset": 0}).is_error


def test_read_offset_past_end(workspace):
    (workspace / "a.txt").write_text("x\n")
    assert READ_FILE.run({"path": "a.txt", "offset": 5}).is_error


def test_roundtrip(workspace):
    WRITE_FILE.run({"path": "p.md", "content": "hello\nworld"})
    assert READ_FILE.run({"path": "p.md"}).content == "1\thello\n2\tworld"


# ---------- web_search (fake client; no network) ----------

def _resp(content, stop="end_turn"):
    return NS(content=content, stop_reason=stop)


class FakeClient:
    def __init__(self, *responses):
        self.responses = list(responses)
        self.calls = []
        self.messages = self

    def create(self, **kwargs):
        self.calls.append(kwargs)
        return self.responses.pop(0)


def _answer():
    return [
        NS(type="server_tool_use", name="web_search", input={"query": "q"}),
        NS(type="web_search_tool_result", content=[
            NS(type="web_search_result", url="https://a.com", title="A"),
            NS(type="web_search_result", url="https://b.com", title="B"),
        ]),
        NS(type="text", text="Answer.", citations=[
            NS(url="https://a.com", title="A Page"),
        ]),
    ]


def test_web_search_formats_answer_and_sources():
    client = FakeClient(_resp(_answer()))
    tool = make_web_search_tool(client=client)
    r = tool.run({"query": "what is x"})
    assert not r.is_error
    assert r.content.startswith("Answer.")
    assert "- [A Page](https://a.com)" in r.content and "- [B](https://b.com)" in r.content
    call = client.calls[0]
    assert call["model"] == "claude-haiku-5-5"
    assert call["tools"][0]["type"] == "web_search_20250305"
    assert call["messages"] == [{"role": "user", "content": "what is x"}]


def test_web_search_domain_filters_and_conflict():
    client = FakeClient(_resp(_answer()))
    tool = make_web_search_tool(client=client)
    tool.run({"query": "q", "allowed_domains": ["a.com"]})
    assert client.calls[0]["tools"][0]["allowed_domains"] == ["a.com"]
    r = tool.run({"query": "q", "allowed_domains": ["a.com"], "blocked_domains": ["b.com"]})
    assert r.is_error and "not both" in r.content


def test_web_search_handles_pause_turn():
    first = _resp([NS(type="server_tool_use", name="web_search", input={})], stop="pause_turn")
    client = FakeClient(first, _resp(_answer()))
    r = make_web_search_tool(client=client).run({"query": "q"})
    assert "Answer." in r.content and len(client.calls) == 2
    assert client.calls[1]["messages"][-1]["role"] == "assistant"


def test_web_search_tool_error_and_empty():
    err = NS(type="web_search_tool_result",
             content=NS(type="web_search_tool_result_error", error_code="unavailable"))
    r = make_web_search_tool(client=FakeClient(_resp([err]))).run({"query": "q"})
    assert r.is_error and "unavailable" in r.content
    r = make_web_search_tool(client=FakeClient(_resp([]))).run({"query": "q"})
    assert not r.is_error and "No results" in r.content


def test_web_search_api_failure_is_error_result():
    class Boom:
        messages = None
        def __init__(self): self.messages = self
        def create(self, **kw): raise RuntimeError("rate limited")
    r = make_web_search_tool(client=Boom()).run({"query": "q"})
    assert r.is_error and "rate limited" in r.content


def test_web_search_without_key(monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    r = make_web_search_tool().run({"query": "q"})
    assert r.is_error  # missing package or missing key: clear error, no crash


# ---------- definitions ----------

def test_api_definitions():
    tools = default_tools()
    assert [t.name for t in tools] == [
        "read_file", "write_file", "find", "graphify_build", "web_search",
    ]
    for t in tools:
        d = t.to_api()
        assert set(d) == {"name", "description", "input_schema"}
        assert len(d["description"]) > 200
        assert d["input_schema"]["type"] == "object"
        required = d["input_schema"].get("required") or []
        if t.name == "graphify_build":
            assert required == []
        else:
            assert "query" in required or "path" in required or "content" in (
                d["input_schema"].get("properties") or {}
            )
