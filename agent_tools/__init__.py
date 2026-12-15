"""Tools for the agents: read_file, write_file, web_search, find (graphify),
graphify_build, ast_outline, ast_edit.

This package contains tools only. The agent loop lives in harness/.

Graphify tools (`find`, `graphify_build`) are shared: every agent gets them via
`shared_tools()` / `tools_for_agent()`. Do not ship an agent tool list without them.
"""

from .base import Tool, ToolError, ToolResult
from .ast_tools import AST_EDIT, AST_OUTLINE
from .graphify_tools import FIND, GRAPHIFY_BUILD
from .read_file import READ_FILE
from .web_search import make_web_search_tool
from .write_file import WRITE_FILE

# Agents that already have (or will have) a prompt under prompts/.
KNOWN_AGENTS = (
    "orchestrator",
    "product-architect-designer",
    "backend",
    "frontend",
    "data-modeling",
    "web-fetching",
    "refactoring",
    "qa",
    "coder",
)


def shared_tools() -> list[Tool]:
    """Tools every agent must have: Graphify knowledge-graph build + find."""
    return [FIND, GRAPHIFY_BUILD]


def default_tools() -> list[Tool]:
    """Core tools for most agents: files, Graphify find/build, web search."""
    return [READ_FILE, WRITE_FILE, *shared_tools(), make_web_search_tool()]


def coder_tools() -> list[Tool]:
    """Coder agent: default tools plus Python AST outline/edit."""
    return [
        READ_FILE,
        WRITE_FILE,
        *shared_tools(),
        AST_OUTLINE,
        AST_EDIT,
        make_web_search_tool(),
    ]


def tools_for_agent(agent: str) -> list[Tool]:
    """Tool list for a named agent. Always includes find + graphify_build.

    Unknown agents get default_tools() so Graphify is never omitted by accident.
    """
    name = (agent or "").strip().lower().replace("_", "-")
    if name == "coder":
        return coder_tools()
    return default_tools()


def assert_has_graphify(tools: list[Tool]) -> None:
    """Raise if a tool list was built without Graphify access."""
    names = {t.name for t in tools}
    missing = {"find", "graphify_build"} - names
    if missing:
        raise ValueError(f"Agent tool list missing Graphify tools: {sorted(missing)}")


__all__ = [
    "AST_EDIT",
    "AST_OUTLINE",
    "FIND",
    "GRAPHIFY_BUILD",
    "KNOWN_AGENTS",
    "assert_has_graphify",
    "coder_tools",
    "shared_tools",
    "tools_for_agent",
    "Tool",
    "ToolError",
    "ToolResult",
    "READ_FILE",
    "WRITE_FILE",
    "make_web_search_tool",
    "default_tools",
]

