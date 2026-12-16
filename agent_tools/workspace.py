"""Workspace sandboxing for the file tools."""

from __future__ import annotations

import os
from pathlib import Path

from .base import ToolError

WORKSPACE_ENV = "AGENT_WORKSPACE"
SKILL_PREFIX = "skill:"

# name -> absolute skill folder. Filled by agent_tools.skills when a skill is loaded.
_SKILL_ROOTS: dict[str, Path] = {}


def workspace_root() -> Path:
    """Root directory the file tools may touch (env AGENT_WORKSPACE, else cwd)."""
    return Path(os.environ.get(WORKSPACE_ENV) or Path.cwd()).resolve()


def register_skill_root(name: str, path: Path) -> None:
    """Make a skill folder readable (never writable) as 'skill:<name>/...'."""
    _SKILL_ROOTS[name] = Path(path).resolve()


def _inside(root: Path, candidate: Path, original: str) -> Path:
    # realpath collapses symlinks and the on-disk casing (important on
    # case-insensitive volumes, where resolve() alone can disagree with itself).
    root_real = Path(os.path.realpath(root))
    resolved = Path(os.path.realpath(root / candidate))
    if resolved != root_real and not resolved.is_relative_to(root_real):
        raise ToolError(f"Path '{original}' is outside its allowed folder and was rejected.")
    return resolved


def resolve_in_workspace(path: str) -> Path:
    """Resolve a model-supplied path for reading AND writing: workspace only."""
    if path.startswith(SKILL_PREFIX):
        raise ToolError(f"'{path}' is a read-only skill path; write inside the workspace instead.")
    candidate = Path(path)
    if candidate.is_absolute():
        raise ToolError(
            f"Absolute paths are not allowed ('{path}'). "
            "Use a path relative to the workspace root."
        )
    return _inside(workspace_root(), candidate, path)


def resolve_for_read(path: str) -> Path:
    """Like resolve_in_workspace, but also accepts 'skill:<name>/<file>' (read-only)."""
    if not path.startswith(SKILL_PREFIX):
        return resolve_in_workspace(path)
    name, _, rest = path[len(SKILL_PREFIX):].partition("/")
    root = _SKILL_ROOTS.get(name)
    if root is None:
        known = ", ".join(sorted(_SKILL_ROOTS)) or "none loaded"
        raise ToolError(f"Unknown skill '{name}' (available: {known}).")
    if not rest:
        raise ToolError(f"Give a file inside the skill, e.g. 'skill:{name}/SKILL.md'.")
    if Path(rest).is_absolute():
        raise ToolError(f"Absolute paths are not allowed ('{path}').")
    return _inside(root, Path(rest), path)
