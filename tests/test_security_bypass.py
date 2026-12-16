"""Regression tests for the path / TLS bypass findings from the mgraph scan."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from agent_tools.workspace import resolve_in_workspace
from agent_tools.write_file import make_scoped_write_file
from harness.checkpoints import CheckpointStore


def test_checkpoint_store_rejects_path_traversal_run_id(tmp_path):
    with pytest.raises(ValueError, match="run_id"):
        CheckpointStore(tmp_path, "../../../tmp/escaped")
    with pytest.raises(ValueError, match="run_id"):
        CheckpointStore(tmp_path, "has.dot")
    with pytest.raises(ValueError, match="run_id"):
        CheckpointStore(tmp_path, "")
    store = CheckpointStore(tmp_path, "r1")  # short CLI / test ids are still allowed
    assert store.run_id == "r1"
    store = CheckpointStore(tmp_path, "safe_run_01")
    assert store.root.is_relative_to((tmp_path / "live" / "runs").resolve())


def test_checkpoint_store_rejects_path_traversal_agent_id(tmp_path):
    store = CheckpointStore(tmp_path, "safe_run_01")
    with pytest.raises(ValueError, match="agent_id"):
        store.turn_path("../escape")
    with pytest.raises(ValueError, match="agent_id"):
        store.turn_path("orch/estrator")
    path = store.turn_path("orchestrator")
    assert path.is_relative_to(store.turns_dir.resolve())
    assert path.name == "orchestrator.json"


def test_workspace_rejects_dotdot(tmp_path, monkeypatch):
    monkeypatch.setenv("AGENT_WORKSPACE", str(tmp_path))
    from agent_tools.base import ToolError

    with pytest.raises(ToolError):
        resolve_in_workspace("../outside.txt")


def test_scoped_write_stays_inside_allowed_folder(tmp_path, monkeypatch):
    monkeypatch.setenv("AGENT_WORKSPACE", str(tmp_path))
    (tmp_path / "prds").mkdir()
    tool = make_scoped_write_file(("prds/",))
    tool.handler({"path": "prds/ok.md", "content": "x", "overwrite": False})
    assert (tmp_path / "prds" / "ok.md").is_file()
    from agent_tools.base import ToolError

    with pytest.raises(ToolError, match="may not write"):
        tool.handler({"path": "live/secret.md", "content": "x", "overwrite": False})


def test_default_client_has_no_ssl_verify_bypass():
    """The env-based SSL-disable escape hatch must not exist."""
    import harness.llm_client as lc
    import ast

    tree = ast.parse(Path(lc.__file__).read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if isinstance(node, ast.keyword) and node.arg == "verify":
            # No Client(verify=...) call of any kind.
            pytest.fail("llm_client must not pass a verify= kwarg (SSL bypass)")
    src = Path(lc.__file__).read_text(encoding="utf-8")
    assert "OPENROUTER_SSL_VERIFY" not in src
    assert "httpx" not in src  # was only imported to build verify=False clients

