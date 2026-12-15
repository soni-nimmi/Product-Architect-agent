"""Coder agent: reads PRD/spec files and writes code into the workspace.

    python -m harness.coder reconciled/spec.md [more spec files...]

Needs ANTHROPIC_API_KEY. File access is limited to AGENT_WORKSPACE (default: cwd).
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from typing import Any, Callable

from agent_tools import Tool, assert_has_graphify, tools_for_agent

from .loop import RunResult, run_agent
from .prompts import system_prompt_for

CODER_MODEL_ENV = "CODER_MODEL"
DEFAULT_CODER_MODEL = "claude-sonnet-5-5"


def _default_client() -> Any:
    try:
        import anthropic
    except ImportError:
        raise SystemExit("The coder needs the 'anthropic' package: pip install anthropic") from None
    if not os.environ.get("ANTHROPIC_API_KEY"):
        raise SystemExit("ANTHROPIC_API_KEY is not set.")
    return anthropic.Anthropic()


def run_coder(
    spec_paths: list[str],
    *,
    client: Any | None = None,
    model: str | None = None,
    tools: list[Tool] | None = None,
    max_turns: int = 60,
    on_event: Callable[[dict[str, Any]], None] | None = None,
) -> RunResult:
    if not spec_paths:
        raise ValueError("Give at least one PRD/spec path.")
    listing = "\n".join(f"- {p}" for p in spec_paths)
    task = (
        "Implement the specification in these workspace file(s). Read all of them "
        f"completely before writing any code:\n{listing}\n\n"
        "Write the code and its tests into the workspace, then give your final report."
    )
    chosen = tools or tools_for_agent("coder")
    assert_has_graphify(chosen)
    return run_agent(
        client=client or _default_client(),
        model=model or os.environ.get(CODER_MODEL_ENV) or DEFAULT_CODER_MODEL,
        system=system_prompt_for("coder", "coder-agent.md"),
        tools=chosen,
        user_message=task,
        max_turns=max_turns,
        on_event=on_event,
    )


def _print_event(event: dict[str, Any]) -> None:
    if event["type"] == "tool":
        flag = " (error)" if event["is_error"] else ""
        target = event["input"].get("path") or event["input"].get("query") or ""
        print(f"[{event['turn']}] {event['name']} {target}{flag}", file=sys.stderr)


def main() -> int:
    parser = argparse.ArgumentParser(description="Run the coder agent on PRD/spec files.")
    parser.add_argument("specs", nargs="+", help="spec/PRD paths relative to the workspace")
    parser.add_argument("--max-turns", type=int, default=60)
    args = parser.parse_args()
    result = run_coder(args.specs, max_turns=args.max_turns, on_event=_print_event)
    print(result.final_text)
    print(json.dumps({"stop_reason": result.stop_reason, "turns": result.turns,
                      "tool_calls": len(result.tool_calls)}), file=sys.stderr)
    return 0 if result.stop_reason == "end_turn" else 1


if __name__ == "__main__":
    raise SystemExit(main())
