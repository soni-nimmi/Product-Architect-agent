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
# Prefer the project's usual OpenRouter stack when ANTHROPIC_API_KEY is unset.
DEFAULT_OPENROUTER_MODEL = "deepseek/deepseek-v4-pro"
OPENROUTER_GLM_MODEL = "z-ai/glm-5.3"
OPENROUTER_BASE_URL = "https://openrouter.ai/api"


def _default_client() -> Any:
    try:
        import anthropic
    except ImportError:
        raise SystemExit("The coder needs the 'anthropic' package: pip install anthropic") from None

    if os.environ.get("ANTHROPIC_API_KEY"):
        return anthropic.Anthropic()

    # OpenRouter exposes an Anthropic-compatible Messages API (same tool_use loop).
    openrouter_key = os.environ.get("OPENROUTER_API_KEY")
    if openrouter_key:
        kwargs: dict[str, Any] = {
            "api_key": openrouter_key,
            "base_url": os.environ.get("OPENROUTER_BASE_URL", OPENROUTER_BASE_URL),
        }
        # Optional insecure SSL (some local setups). Prefer httpx2 when the SDK needs it.
        if os.environ.get("OPENROUTER_SSL_VERIFY", "1").strip() in ("0", "false", "False"):
            try:
                import httpx2 as httpx_mod
            except ImportError:
                import httpx as httpx_mod
            kwargs["http_client"] = httpx_mod.Client(verify=False)
        return anthropic.Anthropic(**kwargs)

    raise SystemExit(
        "Set ANTHROPIC_API_KEY, or OPENROUTER_API_KEY for the Anthropic-compatible OpenRouter API."
    )


def _default_model() -> str:
    if os.environ.get(CODER_MODEL_ENV):
        return os.environ[CODER_MODEL_ENV]
    if os.environ.get("ANTHROPIC_API_KEY"):
        return DEFAULT_CODER_MODEL
    if os.environ.get("OPENROUTER_API_KEY"):
        return os.environ.get("OPENROUTER_MODEL") or DEFAULT_OPENROUTER_MODEL
    return DEFAULT_CODER_MODEL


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
        client=client or _default_client(),
        model=model or _default_model(),
        system=system_prompt_for("coder", "coder-agent.md"),
        tools=chosen,
        user_message=task,
        max_turns=max_turns,
        max_tokens=max_tokens,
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
