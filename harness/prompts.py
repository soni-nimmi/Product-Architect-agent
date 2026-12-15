"""Load agent system prompts from prompts/*.md and add always-on skills."""

from __future__ import annotations

from pathlib import Path

from agent_tools.skills import REPO_ROOT, build_skill_prompt


class PromptError(Exception):
    pass


def load_prompt(filename: str, repo_root: Path | None = None) -> str:
    """Return the text inside the ``` fence of prompts/<filename>."""
    path = (repo_root or REPO_ROOT) / "prompts" / filename
    if not path.is_file():
        raise PromptError(f"Prompt file not found: {path}")
    lines = path.read_text(encoding="utf-8").splitlines()
    fences = [i for i, line in enumerate(lines) if line.strip() == "```"]
    if len(fences) < 2:
        raise PromptError(f"{path} has no ``` fenced prompt block.")
    return "\n".join(lines[fences[0] + 1 : fences[-1]]).strip()


def system_prompt_for(
    agent: str, prompt_file: str, repo_root: Path | None = None, shell_available: bool = False
) -> str:
    """Prompt text plus, if agents/<agent>/skills.json exists, its required skills.

    Skills are added here, in code, every time, so an agent with required skills
    (the frontend agent's impeccable) can never run without them.
    """
    root = repo_root or REPO_ROOT
    prompt = load_prompt(prompt_file, root)
    if (root / "agents" / agent / "skills.json").is_file():
        prompt += "\n\n" + build_skill_prompt(agent, root, shell_available)
    return prompt
