"""Always-on skills for an agent.

An agent's manifest (agents/<agent>/skills.json) lists skills that MUST be loaded
on every run. This module reads the manifest, loads each skill's SKILL.md, makes
the skill's folder readable through read_file ('skill:<name>/...'), and renders
a prompt block for the agent's system prompt.

Because the skill text is injected by code, not left to the model's discretion,
the agent cannot run without it: a missing skill (for example an uninitialised
git submodule) raises SkillError instead of silently running without it.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

from .workspace import SKILL_PREFIX, register_skill_root

REPO_ROOT = Path(__file__).resolve().parent.parent
PLACEHOLDER = "${CLAUDE_SKILL_DIR}"


class SkillError(Exception):
    """A required skill is missing or malformed. The agent must not run."""


@dataclass(frozen=True)
class Skill:
    name: str
    description: str
    directory: Path
    body: str  # SKILL.md without frontmatter


def _parse_skill_md(text: str) -> tuple[dict[str, str], str]:
    """Split '---' frontmatter from the body. Flat 'key: value' pairs only."""
    if not text.startswith("---"):
        return {}, text
    _, _, rest = text.partition("---")
    front, sep, body = rest.partition("\n---")
    if not sep:
        return {}, text
    meta: dict[str, str] = {}
    for line in front.strip().splitlines():
        key, colon, value = line.partition(":")
        if colon and not line.startswith((" ", "\t")):
            meta[key.strip()] = value.strip().strip('"').strip("'")
    return meta, body.lstrip("\n")


def load_required_skills(agent: str, repo_root: Path | None = None) -> list[Skill]:
    """Load every skill in agents/<agent>/skills.json marked always_load."""
    root = (repo_root or REPO_ROOT).resolve()
    manifest = root / "agents" / agent / "skills.json"
    if not manifest.is_file():
        raise SkillError(f"No skills manifest for agent '{agent}' at {manifest}.")
    try:
        entries = json.loads(manifest.read_text(encoding="utf-8"))["required_skills"]
    except (ValueError, KeyError, TypeError) as exc:
        raise SkillError(f"Bad skills manifest {manifest}: {exc}") from None

    skills: list[Skill] = []
    for entry in entries:
        if not entry.get("always_load", True):
            continue
        name, rel = entry.get("name"), entry.get("path")
        if not name or not rel:
            raise SkillError(f"Manifest entry needs 'name' and 'path': {entry}")
        directory = (root / rel).resolve()
        if not directory.is_relative_to(root):
            raise SkillError(f"Skill '{name}' path escapes the repository: {rel}")
        skill_md = directory / "SKILL.md"
        if not skill_md.is_file():
            hint = (
                " The impeccable submodule looks uninitialised: run "
                "'git submodule update --init --depth 1 vendor/impeccable'."
                if "vendor/" in rel
                else ""
            )
            raise SkillError(f"Required skill '{name}' not found at {skill_md}.{hint}")
        meta, body = _parse_skill_md(skill_md.read_text(encoding="utf-8"))
        register_skill_root(name, directory)
        skills.append(Skill(name, meta.get("description", ""), directory, body))
    return skills


def build_skill_prompt(
    agent: str, repo_root: Path | None = None, shell_available: bool = False
) -> str:
    """Prompt block to append to the agent's system prompt on EVERY run."""
    skills = load_required_skills(agent, repo_root)
    if not skills:
        return ""
    parts = [
        "<required_skills>",
        "The skills below are always active for this agent. Follow each skill's "
        "instructions on every task in its domain; they are not optional. A skill's "
        "reference files are opened with read_file using the 'skill:<name>/...' path "
        "shown below (read-only).",
    ]
    if not shell_available:
        parts.append(
            "No shell tool is available in this environment. Where a skill says to run "
            "one of its scripts, treat that script as unavailable and follow the "
            "skill's own fallback instructions for that case."
        )
    for s in skills:
        body = s.body.replace(PLACEHOLDER, f"{SKILL_PREFIX}{s.name}")
        parts.append(
            f'<skill name="{s.name}" root="{SKILL_PREFIX}{s.name}">\n'
            f"Description: {s.description}\n\n{body.strip()}\n</skill>"
        )
    parts.append("</required_skills>")
    return "\n\n".join(parts)
