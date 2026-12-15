"""Tools for the PRD agent: read_file, write_file, web_search.

This package contains tools only. The agent loop / harness is built separately.
"""

from .base import Tool, ToolError, ToolResult
from .read_file import READ_FILE
from .web_search import make_web_search_tool
from .write_file import WRITE_FILE


def default_tools() -> list[Tool]:
    """All three tools with default configuration."""
    return [READ_FILE, WRITE_FILE, make_web_search_tool()]


__all__ = [
    "Tool",
    "ToolError",
    "ToolResult",
    "READ_FILE",
    "WRITE_FILE",
    "make_web_search_tool",
    "default_tools",
]
