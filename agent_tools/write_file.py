"""write_file tool."""

from __future__ import annotations

import os
import tempfile
from pathlib import Path
from typing import Any


from .base import Tool, ToolError, require_str
from .workspace import resolve_in_workspace, workspace_root

MAX_CONTENT_BYTES = 1024 * 1024

DESCRIPTION = (
    "Create a text file in the workspace, or completely replace an existing one.\n\n"
    "Use it to save deliverables: a PRD (Markdown preferred), user stories, "
    "requirements lists, research notes.\n\n"
    "Behavior:\n"
    "- `content` is written exactly as given and becomes the WHOLE file. It is not an "
    "append or a patch, so it must be complete.\n"
    "- By default it refuses to overwrite an existing file. To revise a file: "
    "read_file it first, then call write_file with the full updated content and "
    "overwrite=true. Do not overwrite a file you have not read.\n"
    "- Missing parent directories are created.\n"
    "- `path` is relative to the workspace root. Absolute paths and paths that escape "
    "the workspace are rejected.\n"
    "- The write is atomic: a failure never leaves a half-written file.\n"
    "- Do not include line-number prefixes from read_file in `content`.\n\n"
    f"Limits: text only (UTF-8), up to {MAX_CONTENT_BYTES:,} bytes per call. It cannot "
    "delete, move or copy files."
)

INPUT_SCHEMA = {
    "type": "object",
    "properties": {
        "path": {
            "type": "string",
            "description": "Destination path relative to the workspace root, e.g. 'output/prd.md'.",
        },
        "content": {
            "type": "string",
            "description": "The complete file contents.",
        },
        "overwrite": {
            "type": "boolean",
            "description": "Set true to replace an existing file. Default false.",
        },
    },
    "required": ["path", "content"],
    "additionalProperties": False,
}


def atomic_write(path: Path, data: bytes) -> None:
    """Write bytes to path atomically (temp file + rename), creating parent dirs."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(dir=path.parent, prefix=".write_", suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
        os.replace(tmp_name, path)
    except BaseException:
        if os.path.exists(tmp_name):
            os.unlink(tmp_name)
        raise


def _write_file(tool_input: dict[str, Any]) -> str:
    raw_path = require_str(tool_input, "path")
    content = tool_input.get("content")
    if not isinstance(content, str):
        raise ToolError("'content' is required and must be a string.")
    overwrite = tool_input.get("overwrite", False)
    if not isinstance(overwrite, bool):
        raise ToolError("'overwrite' must be a boolean.")

    data = content.encode("utf-8")
    if len(data) > MAX_CONTENT_BYTES:
        raise ToolError(
            f"Content is {len(data):,} bytes, over the {MAX_CONTENT_BYTES:,}-byte limit. "
            "Split it across several files."
        )

    path = resolve_in_workspace(raw_path)
    if path.is_dir():
        raise ToolError(f"'{raw_path}' is a directory.")
    existed = path.exists()
    if existed and not overwrite:
        raise ToolError(
            f"'{raw_path}' already exists. Use read_file to review it, then call "
            "write_file again with overwrite=true to replace it, or choose a new path."
        )

    atomic_write(path, data)

    lines = content.count("\n") + (1 if content and not content.endswith("\n") else 0)
    verb = "Overwrote" if existed else "Created"
    return f"{verb} '{raw_path}' ({lines} lines, {len(data):,} bytes)."


def make_scoped_write_file(allowed: tuple[str, ...]) -> Tool:
    """write_file limited to exact paths, or folders when the entry ends with '/'.

    PRD-only agents get this tool so the code, not only the prompt, stops them
    from writing anything except their own PRD.
    """
    allowed = tuple(a.replace("\\", "/") for a in allowed)

    def handler(tool_input: dict[str, Any]) -> str:
        raw_path = require_str(tool_input, "path")
        resolved = resolve_in_workspace(raw_path)
        # Match against the realpath of each allowed entry. That closes a
        # case-only bypass on case-insensitive volumes (PRDS vs prds) without
        # letting a differently cased sibling folder through on case-sensitive ones.
        root = Path(os.path.realpath(workspace_root()))
        ok = False
        for a in allowed:
            target = Path(os.path.realpath(root / a.rstrip("/")))
            if a.endswith("/"):
                if resolved == target or resolved.is_relative_to(target):
                    ok = True
                    break
            elif resolved == target:
                ok = True
                break
        if not ok:
            raise ToolError(
                f"You may not write '{raw_path}'. This agent writes PRDs only. "
                f"Allowed paths: {', '.join(allowed)}. Write the requirement in your PRD "
                "and let the Coder agent build it."
            )
        return _write_file(tool_input)

    return Tool(
        name="write_file",
        description=DESCRIPTION + f"\n\nScope for this agent: {', '.join(allowed)} only.",
        input_schema=INPUT_SCHEMA,
        handler=handler,
    )


WRITE_FILE = Tool(
    name="write_file",
    description=DESCRIPTION,
    input_schema=INPUT_SCHEMA,
    handler=_write_file,
)
