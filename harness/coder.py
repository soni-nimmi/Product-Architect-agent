"""Coder agent: reads PRD/spec files and writes code into the workspace.

    python -m harness.coder reconciled/spec.md [more spec files...]
    python -m harness.coder prds/*.md --run-id abc123          # save a checkpoint each turn
    python -m harness.coder prds/*.md --run-id abc123 --resume  # continue after a crash
    python -m harness.coder prds/*.md --state-file s.json [--resume]  # one JSON file, no run store
    python -m harness.coder --run-id abc123 --summary           # show stage, PRDs, tool ledger

Needs ANTHROPIC_API_KEY or OPENROUTER_API_KEY. File access is limited to AGENT_WORKSPACE.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from typing import Any, Callable

from agent_tools import Tool, assert_has_graphify, tools_for_agent

from pathlib import Path

from .checkpoints import CheckpointStore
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
    run_id: str | None = None,
    resume: bool = False,
    workspace: Path | str | None = None,
    state_file: Path | str | None = None,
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
    checkpoint = None
    if run_id:
        root = Path(workspace or os.environ.get("AGENT_WORKSPACE") or Path.cwd())
        checkpoint = CheckpointStore(root, run_id)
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
        checkpoint=checkpoint,
        resume=resume,
        state_file=state_file,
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
    parser.add_argument("specs", nargs="*", help="spec/PRD paths relative to the workspace")
    parser.add_argument("--max-turns", type=int, default=60)
    parser.add_argument("--max-tokens", type=int, default=int(os.environ.get("CODER_MAX_TOKENS", "8192")))
    parser.add_argument("--run-id", help="save turn checkpoints and a tool ledger under this run id")
    parser.add_argument("--resume", action="store_true", help="continue from the saved checkpoint or state file")
    parser.add_argument("--state-file", help="write the agent state to this JSON file after every step; with --resume, continue from it")
    parser.add_argument("--summary", action="store_true", help="print the run summary and exit")
    args = parser.parse_args()
    if args.resume and not (args.run_id or args.state_file):
        parser.error("--resume needs --run-id or --state-file")
    if args.summary:
        if not args.run_id:
            parser.error("--summary needs --run-id")
        root = Path(os.environ.get("AGENT_WORKSPACE") or Path.cwd())
        print(json.dumps(CheckpointStore(root, args.run_id).summary(), indent=2))
        return 0
    if not args.specs:
        parser.error("give at least one spec path")
    result = run_coder(
        args.specs,
        max_turns=args.max_turns,
        max_tokens=args.max_tokens,
        on_event=_print_event,
        run_id=args.run_id,
        resume=args.resume,
        state_file=args.state_file,
    )
    print(result.final_text)
    print(json.dumps({"stop_reason": result.stop_reason, "turns": result.turns,
                      "tool_calls": len(result.tool_calls)}), file=sys.stderr)
    return 0 if result.stop_reason == "end_turn" else 1


if __name__ == "__main__":
    raise SystemExit(main())
