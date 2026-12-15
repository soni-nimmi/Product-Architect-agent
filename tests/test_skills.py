import json
from pathlib import Path

import pytest

from agent_tools import READ_FILE, WRITE_FILE
from agent_tools.skills import REPO_ROOT, SkillError, build_skill_prompt, load_required_skills

SKILL_MD = '''---
name: demo
description: "Does demo things."
version: 1
---

Body text. Run "${CLAUDE_SKILL_DIR}/scripts/x". See reference/a.md.
'''


@pytest.fixture
def repo(tmp_path, monkeypatch):
    ws = tmp_path / "workspace"
    ws.mkdir()
    monkeypatch.setenv("AGENT_WORKSPACE", str(ws))
    root = tmp_path / "repo"
    (root / "agents/frontend").mkdir(parents=True)
    skill = root / "vendor/demo"
    (skill / "reference").mkdir(parents=True)
    (skill / "SKILL.md").write_text(SKILL_MD)
    (skill / "reference/a.md").write_text("ref a\n")
    (root / "agents/frontend/skills.json").write_text(json.dumps({
        "required_skills": [{"name": "demo", "path": "vendor/demo", "always_load": True}]
    }))
    (tmp_path / "secret.txt").write_text("nope")
    return root


def test_prompt_contains_skill_and_rewrites_placeholder(repo):
    prompt = build_skill_prompt("frontend", repo)
    assert '<skill name="demo" root="skill:demo">' in prompt
    assert "Does demo things." in prompt
    assert 'Run "skill:demo/scripts/x"' in prompt
    assert "${CLAUDE_SKILL_DIR}" not in prompt and "version: 1" not in prompt
    assert "No shell tool is available" in prompt
    assert "No shell tool" not in build_skill_prompt("frontend", repo, shell_available=True)


def test_skill_files_readable_but_not_writable(repo):
    load_required_skills("frontend", repo)
    r = READ_FILE.run({"path": "skill:demo/reference/a.md"})
    assert not r.is_error and r.content == "1\tref a"
    assert WRITE_FILE.run({"path": "skill:demo/reference/a.md", "content": "x", "overwrite": True}).is_error


@pytest.mark.parametrize("bad", [
    "skill:demo/../../secret.txt", "skill:demo/", "skill:nope/SKILL.md", "skill:demo//etc/passwd",
])
def test_skill_path_escape_rejected(repo, bad):
    load_required_skills("frontend", repo)
    assert READ_FILE.run({"path": bad}).is_error


def test_missing_skill_fails_hard(repo):
    (repo / "vendor/demo/SKILL.md").unlink()
    with pytest.raises(SkillError, match="not found"):
        build_skill_prompt("frontend", repo)


def test_missing_manifest_and_bad_path(repo):
    with pytest.raises(SkillError, match="No skills manifest"):
        build_skill_prompt("backend", repo)
    (repo / "agents/frontend/skills.json").write_text(json.dumps({
        "required_skills": [{"name": "x", "path": "../outside"}]}))
    with pytest.raises(SkillError, match="escapes"):
        build_skill_prompt("frontend", repo)


# ---- the real impeccable submodule wired to the frontend agent ----

IMPECCABLE = REPO_ROOT / "vendor/impeccable/plugin/skills/impeccable/SKILL.md"


@pytest.mark.skipif(not IMPECCABLE.is_file(), reason="submodule not initialised")
def test_frontend_agent_always_gets_impeccable():
    prompt = build_skill_prompt("frontend")
    assert '<skill name="impeccable" root="skill:impeccable">' in prompt
    assert "craft-floor.md" in prompt
    assert "${CLAUDE_SKILL_DIR}" not in prompt
    r = READ_FILE.run({"path": "skill:impeccable/reference/craft-floor.md", "limit": 5})
    assert not r.is_error and r.content.strip()
