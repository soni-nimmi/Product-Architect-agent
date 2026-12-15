"""Workspace sandboxing for the file tools."""

from __future__ import annotations

import os
from pathlib import Path

from .base import ToolError

WORKSPACE_ENV = "AGENT_WORKSPACE"


def workspace_root() -> Path:
    """Root directory the file tools may touch (env AGENT_WORKSPACE, else cwd)."""
    return Path(os.environ.get(WORKSPACE_ENV) or Path.cwd()).resolve()


def resolve_in_workspace(path: str) -> Path:
    """Resolve a model-supplied path, rejecting anything outside the workspace.

    Symlinks are resolved before the check, so a link cannot be used to escape.
    """
    root = workspace_root()
    candidate = Path(path)
    if candidate.is_absolute():
        raise ToolError(
            f"Absolute paths are not allowed ('{path}'). "
            "Use a path relative to the workspace root."
        )
    resolved = (root / candidate).resolve()
    if resolved != root and not resolved.is_relative_to(root):
        raise ToolError(f"Path '{path}' is outside the workspace and was rejected.")
    return resolved
