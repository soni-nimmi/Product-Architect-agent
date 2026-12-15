"""Tools for the agents: read_file, write_file, web_search, find (graphify),
graphify_build, ast_outline, ast_edit.

This package contains tools only. The agent loop lives in harness/.
"""

from .base import Tool, ToolError, ToolResult
from .ast_tools import AST_EDIT, AST_OUTLINE
from .graphify_tools import FIND, GRAPHIFY_BUILD
from .read_file import READ_FILE
from .web_search import make_web_search_tool
from .write_file import WRITE_FILE


def default_tools() -> list[Tool]:
    """Core tools: files, knowledge-graph find, and web search."""
    return [READ_FILE, WRITE_FILE, FIND, GRAPHIFY_BUILD, make_web_search_tool()]


def coder_tools() -> list[Tool]:
    """Tools for the coder agent: files, graph find, Python AST editing, web search."""
    return [
        READ_FILE,
        WRITE_FILE,
        FIND,
        GRAPHIFY_BUILD,
        AST_OUTLINE,
        AST_EDIT,
        make_web_search_tool(),
    ]


__all__ = [
    "AST_EDIT",
    "AST_OUTLINE",
    "FIND",
    "GRAPHIFY_BUILD",
    "coder_tools",
    "Tool",
    "ToolError",
    "ToolResult",
    "READ_FILE",
    "WRITE_FILE",
    "make_web_search_tool",
    "default_tools",
]
