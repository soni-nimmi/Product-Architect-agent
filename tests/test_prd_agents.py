"""PRD-only specialist agents, ASD-STE100 prompts, and the reconcile stage."""

from __future__ import annotations

import re
from pathlib import Path
from types import SimpleNamespace as NS

import pytest

from agent_tools import (
    KNOWN_AGENTS,
    PRD_OUTPUTS,
    WRITE_SCOPES,
    assert_has_graphify,
    tools_for_agent,
)
from harness.contract import RunContext
from harness.prompts import load_prompt, system_prompt_for
from harness.runners import RUNNERS, run_named_agent
from harness.runners.prd_agent import PRD_SPECS
from harness.stage_logic import resolve_follow_on, with_reconcile

PROMPTS = Path(__file__).resolve().parents[1] / "prompts"

ALL_PROMPT_FILES = {
    "orchestrator": "orchestrator-agent.md",
    "product-architect-designer": "product-architect-designer-agent.md",
    "backend": "backend-agent.md",
    "frontend": "frontend-agent.md",
    "data-modeling": "data-modeling-agent.md",
    "web-fetching": "web-fetching-agent.md",
    "refactoring": "refactoring-agent.md",
    "qa": "qa-agent.md",
    "coder": "coder-agent.md",
}


@pytest.fixture(autouse=True)
def ws(tmp_path, monkeypatch):
    monkeypatch.setenv("AGENT_WORKSPACE", str(tmp_path))
    return tmp_path


def use(id_, name, **inp):
    return NS(type="tool_use", id=id_, name=name, input=inp)


def resp(*blocks, stop="tool_use"):
    return NS(content=list(blocks), stop_reason=stop)


class Scripted:
    def __init__(self, *responses):
        self.responses = list(responses)
        self.messages = self

    def create(self, **kw):
        item = self.responses.pop(0)
        if isinstance(item, BaseException):
            raise item
        return item


# ---- prompts -----------------------------------------------------------------

def test_every_known_agent_has_a_prompt_and_a_runner():
    assert set(ALL_PROMPT_FILES) == set(KNOWN_AGENTS)
    for agent, filename in ALL_PROMPT_FILES.items():
        assert (PROMPTS / filename).is_file(), agent
        assert load_prompt(filename)
        assert agent in RUNNERS, agent


@pytest.mark.parametrize("agent,filename", list(ALL_PROMPT_FILES.items()))
def test_every_prompt_follows_architecture_and_declares_ste(agent, filename):
    text = (PROMPTS / filename).read_text(encoding="utf-8")
    assert "ASD-STE100" in text
    assert "architecture.md" in load_prompt(filename)


@pytest.mark.parametrize("agent", sorted(PRD_OUTPUTS))
def test_specialists_write_a_prd_only(agent):
    prompt = load_prompt(ALL_PROMPT_FILES[agent])
    assert PRD_OUTPUTS[agent] in prompt
    assert re.search(r"Do not (write|change) [a-z ,]*code", prompt)
    assert "PRD only" in prompt


@pytest.mark.parametrize("agent,filename", list(ALL_PROMPT_FILES.items()))
def test_prompt_sentences_stay_within_ste_length(agent, filename):
    body = (PROMPTS / filename).read_text(encoding="utf-8").split("```")[1]
    body = re.sub(r"<[^>]+>", "", body)
    too_long = []
    for line in body.splitlines():
        line = re.sub(r"^\s*(\d+[.)]|[-•])\s*", "", line).strip()
        for sentence in re.split(r"(?<=[.:;?!])\s+", line):
            if len(sentence.split()) > 25:
                too_long.append(sentence[:80])
    assert not too_long


def test_graphify_still_shared_by_every_agent():
    for agent in ALL_PROMPT_FILES:
        assert_has_graphify(tools_for_agent(agent))
        assert "graphify_build" in system_prompt_for(agent, ALL_PROMPT_FILES[agent])


def test_frontend_still_gets_getdesign_skill():
    assert "getdesign" in system_prompt_for("frontend", "frontend-agent.md").lower()


# ---- write scope ------------------------------------------------------------

def _write(agent, path, ws):
    tool = next(t for t in tools_for_agent(agent) if t.name == "write_file")
    return tool.run({"path": path, "content": "x", "overwrite": True})


@pytest.mark.parametrize("agent", sorted(PRD_OUTPUTS))
def test_prd_agents_can_write_only_their_prd(agent, ws):
    assert not _write(agent, PRD_OUTPUTS[agent], ws).is_error
    for bad in ("app/main.py", "sql/schema.sql", "tests/test_x.py", "prds/other-prd.md"):
        result = _write(agent, bad, ws)
        assert result.is_error and "PRDs only" in result.content
        assert not (ws / bad).exists()


def test_scope_rejects_path_escape(ws):
    assert _write("backend", "prds/../app.py", ws).is_error
    assert _write("backend", "../escape.md", ws).is_error


def test_orchestrator_and_reconciler_scopes(ws):
    assert not _write("orchestrator", "live/plan.md", ws).is_error
    assert not _write("orchestrator", "reconciled/spec.md", ws).is_error
    assert _write("orchestrator", "app.py", ws).is_error
    assert not _write("reconciler", "reconciled/spec.md", ws).is_error
    assert _write("reconciler", "live/plan.md", ws).is_error


def test_coder_is_the_only_unscoped_writer(ws):
    assert "coder" not in WRITE_SCOPES
    assert not _write("coder", "app/main.py", ws).is_error


def test_refactoring_has_ast_outline_but_not_ast_edit():
    names = {t.name for t in tools_for_agent("refactoring")}
    assert "ast_outline" in names and "ast_edit" not in names


# ---- runner -----------------------------------------------------------------

def _ctx(ws, agent):
    return RunContext(run_id="r1", workspace=ws, agent_id=agent, user_message="build x")


@pytest.mark.parametrize("agent", sorted(PRD_OUTPUTS))
def test_runner_completes_when_prd_is_written(agent, ws):
    out = PRD_OUTPUTS[agent]
    client = Scripted(
        resp(use("t1", "write_file", path=out, content="# PRD\n")),
        resp(NS(type="text", text="done"), stop="end_turn"),
    )
    result = run_named_agent(agent, _ctx(ws, agent), client=client)
    assert result.status == "completed"
    assert result.artifact_paths == [out]
    assert (ws / out).read_text() == "# PRD\n"


def test_runner_fails_when_prd_missing(ws):
    client = Scripted(resp(NS(type="text", text="I will skip it"), stop="end_turn"))
    result = run_named_agent("backend", _ctx(ws, "backend"), client=client)
    assert result.status == "failed" and result.stop_reason == "missing_prd"
    assert result.error_class == "validation"


def test_runner_refuses_to_write_code_even_if_the_model_tries(ws):
    client = Scripted(
        resp(use("t1", "write_file", path="app/main.py", content="print(1)")),
        resp(use("t2", "write_file", path="prds/backend-prd.md", content="# PRD")),
        resp(NS(type="text", text="done"), stop="end_turn"),
    )
    result = run_named_agent("backend", _ctx(ws, "backend"), client=client)
    assert not (ws / "app" / "main.py").exists()
    assert result.tool_calls[0] == ("write_file", True)
    assert result.status == "completed"


def test_downstream_agents_read_upstream_prds(ws):
    (ws / "prds").mkdir()
    (ws / "prds" / "product-prd.md").write_text("p")
    (ws / "prds" / "data-prd.md").write_text("d")
    from harness.runners.prd_agent import prd_inputs

    inputs = prd_inputs(_ctx(ws, "backend"), PRD_SPECS["backend"])
    assert "prds/product-prd.md" in inputs and "prds/data-prd.md" in inputs
    assert "prds/frontend-prd.md" not in inputs


# ---- stage order ------------------------------------------------------------

def test_with_reconcile_orders_prd_agents_then_reconciler_then_coder():
    got = with_reconcile(["coder", "qa", "backend", "web-fetching", "product-architect-designer"])
    assert got == [
        "product-architect-designer", "web-fetching", "backend", "qa", "reconciler", "coder",
    ]


def test_single_prd_skips_the_reconciler():
    assert with_reconcile(["product-architect-designer", "coder"]) == [
        "product-architect-designer", "coder",
    ]
    assert with_reconcile(["coder"]) == ["coder"]


def test_no_coder_means_no_reconciler():
    assert with_reconcile(["backend", "frontend"]) == ["backend", "frontend"]


def test_plan_with_new_agents_is_resolved(ws):
    (ws / "live").mkdir()
    (ws / "live" / "plan.md").write_text(
        "## Agents\n- product-architect-designer\n- web-fetching\n- backend\n- refactoring\n- coder\n"
    )
    out = resolve_follow_on(ws, "build x", completed=["orchestrator"])
    assert out == [
        "product-architect-designer", "web-fetching", "backend", "refactoring",
        "reconciler", "coder",
    ]


def test_coder_reads_reconciled_spec_and_all_prds(ws, monkeypatch):
    (ws / "prds").mkdir()
    (ws / "prds" / "product-prd.md").write_text("p")
    (ws / "prds" / "test-prd.md").write_text("t")
    (ws / "reconciled").mkdir()
    (ws / "reconciled" / "spec.md").write_text("s")
    client = Scripted(resp(NS(type="text", text="ok"), stop="end_turn"))
    result = run_named_agent("coder", _ctx(ws, "coder"), client=client)
    assert result.artifact_paths == [
        "reconciled/spec.md", "prds/product-prd.md", "prds/test-prd.md",
    ]


# ---- ledger, summary, CLI resume -------------------------------------------

def test_tool_ledger_and_summary(ws):
    from harness.checkpoints import CheckpointStore

    out = PRD_OUTPUTS["backend"]
    client = Scripted(
        resp(use("t1", "write_file", path="app/x.py", content="no")),
        resp(use("t2", "write_file", path=out, content="# PRD")),
        resp(NS(type="text", text="done"), stop="end_turn"),
    )
    run_named_agent("backend", _ctx(ws, "backend"), client=client)
    store = CheckpointStore(ws, "r1")
    ledger = store.read_ledger()
    assert [(e["tool"], e["is_error"]) for e in ledger] == [
        ("write_file", True), ("write_file", False),
    ]
    assert ledger[1]["path"] == out and len(ledger[1]["input_sha256"]) == 16
    summary = store.summary()
    assert summary["tool_calls"] == 2 and summary["tool_errors"] == 1
    assert summary["prds"] == [out]


def test_coder_cli_resume_after_billing_pause(ws, capsys, monkeypatch):
    from harness.checkpoints import CheckpointStore
    from harness.coder import run_coder

    (ws / "spec.md").write_text("REQ-1")
    broke = Scripted(
        resp(use("t1", "read_file", path="spec.md")),
        RuntimeError("402 Payment Required: insufficient credits"),
    )
    first = run_coder(["spec.md"], client=broke, model="m", run_id="cli1")
    assert first.status == "paused_billing"
    assert CheckpointStore(ws, "cli1").load_turn("coder")["status"] == "paused_billing"

    funded = Scripted(resp(NS(type="text", text="finished"), stop="end_turn"))
    second = run_coder(["spec.md"], client=funded, model="m", run_id="cli1", resume=True)
    assert second.status == "completed" and second.final_text == "finished"
