"""Shared tool primitives. No agent loop lives here: a Tool is just a
schema + description + handler that a future harness can call."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable


class ToolError(Exception):
    """Expected, model-readable failure (bad input, missing file, ...).

    The message is returned to the model as the tool result with is_error=True,
    so write it as an instruction the model can act on.
    """


@dataclass(frozen=True)
class ToolResult:
    content: str
    is_error: bool = False


@dataclass(frozen=True)
class Tool:
    name: str
    description: str
    input_schema: dict[str, Any]
    handler: Callable[[dict[str, Any]], str]

    def to_api(self) -> dict[str, Any]:
        """The definition to pass in the `tools` list of a Messages API call."""
        return {
            "name": self.name,
            "description": self.description,
            "input_schema": self.input_schema,
        }

    def run(self, tool_input: dict[str, Any]) -> ToolResult:
        """Execute the handler. Never raises: failures become error results."""
        try:
            return ToolResult(self.handler(tool_input))
        except ToolError as exc:
            return ToolResult(str(exc), is_error=True)
        except Exception as exc:  # unexpected: still must not crash the loop
            return ToolResult(
                f"{self.name} failed unexpectedly: {type(exc).__name__}: {exc}",
                is_error=True,
            )


def require_str(tool_input: dict[str, Any], key: str) -> str:
    value = tool_input.get(key)
    if not isinstance(value, str) or not value.strip():
        raise ToolError(f"'{key}' is required and must be a non-empty string.")
    return value
