"""Tests for graphify_build and find (knowledge-graph discovery)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from agent_tools import (
    FIND,
    GRAPHIFY_BUILD,
    KNOWN_AGENTS,
    assert_has_graphify,
    coder_tools,
    default_tools,
    shared_tools,
    tools_for_agent,
)
from agent_tools.base import ToolError
from agent_tools import graphify_tools as gt


@pytest.fixture
def ws(tmp_path, monkeypatch):
    monkeypatch.setenv("AGENT_WORKSPACE", str(tmp_path))
    (tmp_path / "a.py").write_text("def hello():\n    return 1\n")
    (tmp_path / "b.py").write_text("from a import hello\n\ndef main():\n    return hello()\n")
    return tmp_path


def test_tool_sets_include_find_and_build():
    names = {t.name for t in coder_tools()}
    assert {"find", "graphify_build", "read_file", "ast_edit"}.issubset(names)
    assert {t.name for t in default_tools()} >= {"find", "graphify_build", "read_file"}
    assert {t.name for t in shared_tools()} == {"find", "graphify_build"}


def test_every_known_agent_gets_graphify():
    for agent in KNOWN_AGENTS:
        tools = tools_for_agent(agent)
        assert_has_graphify(tools)
        names = {t.name for t in tools}
        assert "find" in names and "graphify_build" in names


def test_assert_has_graphify_rejects_incomplete_lists():
    with pytest.raises(ValueError, match="find"):
        assert_has_graphify(default_tools()[0:1])


def test_find_rejects_bad_mode(ws):
    # Pretend the graph exists so we fail on mode, not missing graph.
    graph = ws / "graphify-out" / "graph.json"
    graph.parent.mkdir()
    graph.write_text("{}")
    r = FIND.run({"query": "x", "mode": "grep"})
    assert r.is_error and "mode" in r.content.lower()


@pytest.mark.skipif(not gt._module_available(), reason="graphifyy not installed")
def test_find_auto_builds_when_graph_missing(ws):
    assert not (ws / "graphify-out" / "graph.json").exists()
    found = FIND.run({"query": "hello", "mode": "def"})
    assert not found.is_error, found.content
    assert (ws / "graphify-out" / "graph.json").is_file()
    assert "auto-built" in found.content.lower()
    assert "hello" in found.content.lower() or "a.py" in found.content


@pytest.mark.skipif(not gt._module_available(), reason="graphifyy not installed")
def test_build_and_find_roundtrip(ws):
    built = GRAPHIFY_BUILD.run({"code_only": True})
    assert not built.is_error, built.content
    assert (ws / "graphify-out" / "graph.json").is_file()
    assert "Knowledge graph ready" in built.content

    found = FIND.run({"query": "hello", "mode": "def"})
    assert not found.is_error, found.content
    assert "hello" in found.content.lower() or "a.py" in found.content
    # Existing graph: no auto-build banner on a normal find.
    assert "auto-built" not in found.content.lower()

    callers = FIND.run({"query": "hello", "mode": "callers"})
    assert not callers.is_error, callers.content

    q = FIND.run({"query": "what calls hello", "mode": "query", "depth": 2, "budget": 1500})
    assert not q.is_error, q.content
    assert q.content.strip()

    rebuilt = FIND.run({"query": "hello", "mode": "def", "rebuild": True})
    assert not rebuilt.is_error, rebuilt.content
    assert "rebuilt" in rebuilt.content.lower()


@pytest.mark.skipif(not gt._module_available(), reason="graphifyy not installed")
def test_build_force_rebuilds(ws):
    assert not GRAPHIFY_BUILD.run({}).is_error
    stamp = (ws / "graphify-out" / "graph.json").read_bytes()
    (ws / "c.py").write_text("def extra():\n    pass\n")
    again = GRAPHIFY_BUILD.run({"force": True})
    assert not again.is_error, again.content
    assert (ws / "graphify-out" / "graph.json").is_file()
    # Graph file should still be valid JSON after force rebuild.
    json.loads((ws / "graphify-out" / "graph.json").read_text())
    assert stamp  # previous build produced content


def test_path_mode_needs_target(ws, monkeypatch):
    monkeypatch.setattr(gt, "_module_available", lambda: True)
    monkeypatch.setattr(gt, "_ensure_graph", lambda rebuild=False: (Path("/tmp/x"), False))

    with pytest.raises(ToolError, match="target"):
        gt._find({"query": "A", "mode": "path"})
