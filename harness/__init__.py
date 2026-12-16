"""Minimal runtime for running agents with tools.

Heavy imports (pipeline, runners) are lazy so Temporal's workflow sandbox can
load ``harness.temporal.workflow`` without executing pathlib.resolve at import.
"""

from __future__ import annotations

from typing import Any

__all__ = [
    "AGENT_ROSTER",
    "AgentResult",
    "CheckpointStore",
    "PromptError",
    "RunContext",
    "RunResult",
    "classify_exception",
    "default_client",
    "default_model",
    "load_prompt",
    "new_run_id",
    "run_agent",
    "run_live_pipeline",
    "system_prompt_for",
]


def __getattr__(name: str) -> Any:
    if name in ("RunResult", "run_agent"):
        from .loop import RunResult, run_agent

        return RunResult if name == "RunResult" else run_agent
    if name in ("AgentResult", "RunContext", "classify_exception"):
        from . import contract

        return getattr(contract, name)
    if name in ("CheckpointStore", "new_run_id"):
        from . import checkpoints

        return getattr(checkpoints, name)
    if name in ("default_client", "default_model"):
        from . import llm_client

        return getattr(llm_client, name)
    if name in ("PromptError", "load_prompt", "system_prompt_for"):
        from . import prompts

        return getattr(prompts, name)
    if name in ("AGENT_ROSTER", "run_live_pipeline"):
        from . import pipeline

        return getattr(pipeline, name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
