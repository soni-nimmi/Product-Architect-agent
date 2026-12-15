"""read_file tool."""

from __future__ import annotations

from typing import Any

from .base import Tool, ToolError, require_str
from .workspace import resolve_for_read

DEFAULT_LIMIT = 2000
MAX_FILE_BYTES = 10 * 1024 * 1024
MAX_LINE_CHARS = 2000
MAX_OUTPUT_CHARS = 60_000

DESCRIPTION = (
    "Read a text file from the workspace and return its contents with line numbers.\n\n"
    "Use it to load what the user provided (briefs, notes, interview transcripts, "
    "existing PRDs or specs as .md, .txt, .json, .csv, .yaml, ...) and to re-read a "
    "file before you rewrite it.\n\n"
    "Behavior:\n"
    "- `path` is relative to the workspace root. Absolute paths and paths that escape "
    "the workspace are rejected.\n"
    "- Paths starting with 'skill:<name>/' read from a loaded skill's own folder "
    "(read-only), e.g. 'skill:impeccable/reference/craft-floor.md'. Use these to open "
    "the reference files a skill points to.\n"
    "- Returns up to `limit` lines (default 2000) starting at line `offset` (1-based, "
    "default 1). If the file is longer, the output ends with a note giving the offset "
    "to continue from. Call again with that offset; do not assume you have seen the "
    "whole file.\n"
    "- Each line is prefixed with its line number and a tab. The prefix is not part of "
    "the file: strip it when you copy text into write_file.\n"
    "- Very long lines are truncated and marked.\n\n"
    "Limits: text only (UTF-8). Binary formats such as PDF, DOCX or images return an "
    "error; ask the user for a text export instead. It cannot list directories or "
    "fetch URLs (use web_search for the web). It is read-only and never changes any file."
)

INPUT_SCHEMA = {
    "type": "object",
    "properties": {
        "path": {
            "type": "string",
            "description": "File path relative to the workspace root, e.g. 'inputs/brief.md'.",
        },
        "offset": {
            "type": "integer",
            "minimum": 1,
            "description": "1-based line number to start from. Default 1.",
        },
        "limit": {
            "type": "integer",
            "minimum": 1,
            "description": f"Maximum number of lines to return. Default {DEFAULT_LIMIT}.",
        },
    },
    "required": ["path"],
    "additionalProperties": False,
}


def _positive_int(tool_input: dict[str, Any], key: str, default: int) -> int:
    value = tool_input.get(key, default)
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise ToolError(f"'{key}' must be an integer >= 1.")
    return value


def _read_file(tool_input: dict[str, Any]) -> str:
    raw_path = require_str(tool_input, "path")
    offset = _positive_int(tool_input, "offset", 1)
    limit = _positive_int(tool_input, "limit", DEFAULT_LIMIT)

    path = resolve_for_read(raw_path)
    if not path.exists():
        raise ToolError(f"File not found: '{raw_path}'.")
    if path.is_dir():
        raise ToolError(f"'{raw_path}' is a directory, not a file.")
    size = path.stat().st_size
    if size > MAX_FILE_BYTES:
        raise ToolError(
            f"'{raw_path}' is {size:,} bytes, over the {MAX_FILE_BYTES:,}-byte limit."
        )

    out: list[str] = []
    out_chars = 0
    total = 0
    last_shown = offset - 1
    truncated_by_chars = False
    try:
        with path.open("r", encoding="utf-8") as fh:
            for total, line in enumerate(fh, start=1):
                if total < offset or truncated_by_chars or total >= offset + limit:
                    continue
                text = line.rstrip("\r\n")
                if len(text) > MAX_LINE_CHARS:
                    text = text[:MAX_LINE_CHARS] + " …[line truncated]"
                rendered = f"{total}\t{text}"
                if out_chars + len(rendered) > MAX_OUTPUT_CHARS:
                    truncated_by_chars = True
                    continue
                out.append(rendered)
                out_chars += len(rendered) + 1
                last_shown = total
    except UnicodeDecodeError:
        raise ToolError(
            f"'{raw_path}' is not UTF-8 text (binary file?). "
            "Ask the user for a plain-text export."
        ) from None

    if total == 0:
        return f"'{raw_path}' is empty."
    if offset > total:
        raise ToolError(f"offset {offset} is past the end of the file ({total} lines).")

    result = "\n".join(out)
    if last_shown < total:
        result += (
            f"\n\n[Showing lines {offset}-{last_shown} of {total}. "
            f"Call read_file again with offset={last_shown + 1} to continue.]"
        )
    return result


READ_FILE = Tool(
    name="read_file",
    description=DESCRIPTION,
    input_schema=INPUT_SCHEMA,
    handler=_read_file,
)
