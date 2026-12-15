"""Coder agent: reads PRD/spec files and writes code into the workspace.

    python -m harness.coder reconciled/spec.md [more spec files...]

Needs ANTHROPIC_API_KEY or OPENROUTER_API_KEY. File access is limited to AGENT_WORKSPACE.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from typing import Any, Callable

from agent_tools import Tool, assert_has_graphify, tools_for_agent

from .llm_client import default_client, default_model
from .loop import RunResult, run_agent
from .prompts import system_prompt_for


def run_coder(
    spec_paths: list[str],
    *,
    client: Any | None = None,
    model: str | None = None,
    tools: list[Tool] | None = None,
    max_turns: int = 60,
    max_tokens: int = 8192,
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
        client=client or default_client(),
        model=model or default_model(),
        system=system_prompt_for("coder", "coder-agent.md"),
        tools=chosen,
        user_message=task,
        max_turns=max_turns,
        max_tokens=max_tokens,
        on_event=on_event,
        agent="coder",
    )


def _print_event(event: dict[str, Any]) -> None:
    kind = event.get("type")
    if kind == "act":
        target = (event.get("input") or {}).get("path") or (event.get("input") or {}).get("query") or ""
        print(f"[{event.get('turn')}] act {event.get('name')} {target}", file=sys.stderr)
    elif kind == "tool":
        flag = " (error)" if event.get("is_error") else ""
        target = (event.get("input") or {}).get("path") or (event.get("input") or {}).get("query") or ""
        print(f"[{event.get('turn')}] {event.get('name')} {target}{flag}", file=sys.stderr)


def main() -> int:
    parser = argparse.ArgumentParser(description="Run the coder agent on PRD/spec files.")
    parser.add_argument("specs", nargs="+", help="spec/PRD paths relative to the workspace")
    parser.add_argument("--max-turns", type=int, default=60)
    parser.add_argument("--max-tokens", type=int, default=int(os.environ.get("CODER_MAX_TOKENS", "8192")))
    args = parser.parse_args()
    result = run_coder(
        args.specs,
        max_turns=args.max_turns,
        max_tokens=args.max_tokens,
        on_event=_print_event,
    )
    print(result.final_text)
    print(json.dumps({"stop_reason": result.stop_reason, "turns": result.turns,
                      "tool_calls": len(result.tool_calls)}), file=sys.stderr)
    return 0 if result.stop_reason == "end_turn" else 1


if __name__ == "__main__":
    raise SystemExit(main())
