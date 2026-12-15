"""Tools for the agents: read_file, write_file, web_search, ast_outline, ast_edit.

This package contains tools only. The agent loop lives in harness/.
"""

from .base import Tool, ToolError, ToolResult
from .ast_tools import AST_EDIT, AST_OUTLINE
from .read_file import READ_FILE
from .web_search import make_web_search_tool
from .write_file import WRITE_FILE


def default_tools() -> list[Tool]:
    """All three tools with default configuration."""
    return [READ_FILE, WRITE_FILE, make_web_search_tool()]


def coder_tools() -> list[Tool]:
    """Tools for the coder agent: files, Python AST editing, and web search."""
    return [READ_FILE, WRITE_FILE, AST_OUTLINE, AST_EDIT, make_web_search_tool()]


__all__ = [
    "AST_EDIT",
    "AST_OUTLINE",
    "coder_tools",
    "Tool",
    "ToolError",
    "ToolResult",
    "READ_FILE",
    "WRITE_FILE",
    "make_web_search_tool",
    "default_tools",
]
