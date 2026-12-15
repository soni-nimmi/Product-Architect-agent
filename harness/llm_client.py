"""Shared Anthropic / OpenRouter client for agent runners and the live web UI."""

from __future__ import annotations

import os
from typing import Any

DEFAULT_CODER_MODEL = "claude-sonnet-5-5"
DEFAULT_OPENROUTER_MODEL = "deepseek/deepseek-v4-pro"
OPENROUTER_GLM_MODEL = "z-ai/glm-5.3"
OPENROUTER_BASE_URL = "https://openrouter.ai/api"


def default_client() -> Any:
    try:
        import anthropic
    except ImportError as exc:
        raise RuntimeError("Install anthropic: pip install anthropic") from exc

    if os.environ.get("ANTHROPIC_API_KEY"):
        return anthropic.Anthropic()

    openrouter_key = os.environ.get("OPENROUTER_API_KEY")
    if openrouter_key:
        kwargs: dict[str, Any] = {
            "api_key": openrouter_key,
            "base_url": os.environ.get("OPENROUTER_BASE_URL", OPENROUTER_BASE_URL),
        }
        if os.environ.get("OPENROUTER_SSL_VERIFY", "1").strip() in ("0", "false", "False"):
            try:
                import httpx2 as httpx_mod
            except ImportError:
                import httpx as httpx_mod
            kwargs["http_client"] = httpx_mod.Client(verify=False)
        return anthropic.Anthropic(**kwargs)

    raise RuntimeError(
        "Set ANTHROPIC_API_KEY, or OPENROUTER_API_KEY for the Anthropic-compatible OpenRouter API."
    )


def default_model() -> str:
    if os.environ.get("CODER_MODEL"):
        return os.environ["CODER_MODEL"]
    if os.environ.get("ANTHROPIC_API_KEY"):
        return DEFAULT_CODER_MODEL
    if os.environ.get("OPENROUTER_API_KEY"):
        return os.environ.get("OPENROUTER_MODEL") or DEFAULT_OPENROUTER_MODEL
    return DEFAULT_CODER_MODEL
