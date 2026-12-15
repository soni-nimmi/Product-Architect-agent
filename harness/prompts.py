"""Load agent system prompts from prompts/*.md and add always-on skills.

Every agent also gets the shared Graphify tool block appended in code, so
find / graphify_build cannot be omitted from the prompt even if a prompt file
forgets to list them.
"""

from __future__ import annotations

from pathlib import Path

from agent_tools.skills import REPO_ROOT, build_skill_prompt

# Injected into every agent's system prompt (all agents share Graphify access).
GRAPHIFY_SHARED_TOOLS_BLOCK = """\
<shared_tools name="graphify">
Every agent in this system has these knowledge-graph tools. Prefer them over
guessing paths or opening many files to discover structure.

- graphify_build: explicitly build or rebuild the workspace knowledge graph
  (Graphify, https://github.com/Graphify-Labs/graphify) into
  graphify-out/graph.json. Code-only by default. Optional when using find.
- find: query that graph (modes: query, path, explain, def, callers, callees,
  chain, importers, outline, tests). Replaces text/glob find. Always runs when
  called: if the graph is missing it auto-builds first; pass rebuild=true after
  large edits to force a fresh index.
</shared_tools>"""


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
    """Prompt text plus shared Graphify tools, plus any always-on skills.

    Skills are added here, in code, every time, so an agent with required skills
    (the frontend agent's getdesign) can never run without them. Graphify tools
    are likewise appended for every agent.
    """
    root = repo_root or REPO_ROOT
    prompt = load_prompt(prompt_file, root)
    prompt += "\n\n" + GRAPHIFY_SHARED_TOOLS_BLOCK
    if (root / "agents" / agent / "skills.json").is_file():
        prompt += "\n\n" + build_skill_prompt(agent, root, shell_available)
    return prompt
