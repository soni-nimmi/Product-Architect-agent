"""Live multi-agent pipeline for the demo UI.

Runs a short chain so the UI can show agents lighting up and the
plan → act → observe loop on real tool calls:

  1. orchestrator  — reads the request, writes a short plan
  2. product-architect-designer — writes a mini PRD (when useful)
  3. coder — implements against that PRD (for build/code asks)

Every event is forwarded via on_event with an `agent` field.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any, Callable

from agent_tools import assert_has_graphify, tools_for_agent

from .llm_client import default_client, default_model
from .loop import RunResult, run_agent
from .prompts import system_prompt_for

EventFn = Callable[[dict[str, Any]], None]

AGENT_ROSTER = [
    {"id": "orchestrator", "label": "Orchestrator", "role": "Reconcile & route"},
    {"id": "product-architect-designer", "label": "Product Architect", "role": "Brief & UX"},
    {"id": "backend", "label": "Backend", "role": "APIs & services"},
    {"id": "frontend", "label": "Frontend", "role": "UI & UX"},
    {"id": "coder", "label": "Coder", "role": "Write code"},
    {"id": "qa", "label": "QA", "role": "Tests"},
]


def _wants_code(text: str) -> bool:
    t = text.lower()
    # Negations first — "do not write code" should not start the coder.
    if re.search(r"\b(do not|don't|dont|no need to)\b.{0,40}\b(code|implement|build)\b", t):
        return False
    keys = (
        "build", "implement", "write code", "write a function", "create a function",
        "python", "function", "api", "endpoint", "script", "write tests",
        "hello", "greet",
    )
    return any(k in t for k in keys)


def _emit(on_event: EventFn | None, event: dict[str, Any]) -> None:
    if on_event:
        on_event(event)


def run_live_pipeline(
    user_message: str,
    *,
    workspace: Path,
    client: Any | None = None,
    model: str | None = None,
    max_turns: int = 12,
    max_tokens: int = 2500,
    on_event: EventFn | None = None,
) -> dict[str, Any]:
    """Execute the demo agent chain; returns a summary for the chat bubble."""
    workspace = Path(workspace)
    workspace.mkdir(parents=True, exist_ok=True)
    # Ship canonical conventions into the app workspace so agents always see them.
    arch_src = Path(__file__).resolve().parent.parent / "architecture.md"
    arch_dst = workspace / "architecture.md"
    if arch_src.is_file() and (not arch_dst.is_file() or arch_dst.read_bytes() != arch_src.read_bytes()):
        arch_dst.write_bytes(arch_src.read_bytes())
    api = client or default_client()
    model_name = model or default_model()

    _emit(on_event, {
        "type": "session",
        "roster": AGENT_ROSTER,
        "model": model_name,
        "workspace": str(workspace),
    })

    results: dict[str, RunResult] = {}
    final_bits: list[str] = []

    # ---- 1. Orchestrator ----
    orch_task = (
        "The user sent this request for our multi-agent coding system:\n\n"
        f"{user_message}\n\n"
        "Your job in this live demo:\n"
        "1. Use find or read_file if helpful to see what already exists in the workspace.\n"
        "2. Read `architecture.md` if present (repository conventions: Celery+Redis tasks, "
        "module layout, no ORM) and respect it as a hard constraint.\n"
        "3. Write a short routing plan to `live/plan.md` with sections:\n"
        "   ## Goal\n   ## Agents (bullet list of which agents should run and why)\n"
        "   ## Next step\n"
        "4. End with a one-paragraph summary for the user.\n"
        "Do not write application code yourself."
    )
    tools = tools_for_agent("orchestrator")
    assert_has_graphify(tools)
    results["orchestrator"] = run_agent(
        client=api, model=model_name,
        system=system_prompt_for("orchestrator", "orchestrator-agent.md"),
        tools=tools, user_message=orch_task,
        max_turns=max_turns, max_tokens=max_tokens,
        on_event=on_event, agent="orchestrator",
    )
    if results["orchestrator"].final_text:
        final_bits.append(results["orchestrator"].final_text)

    run_architect = _wants_code(user_message)
    run_coder = _wants_code(user_message)

    # Peek at plan.md for agent names if present
    plan_path = workspace / "live" / "plan.md"
    if plan_path.is_file():
        plan = plan_path.read_text(encoding="utf-8").lower()
        if "architect" in plan or "product" in plan:
            run_architect = True
        if "coder" in plan or "implement" in plan or "code" in plan:
            run_coder = True

    # ---- 2. Product Architect (mini PRD) ----
    if run_architect:
        arch_task = (
            "The user request:\n\n"
            f"{user_message}\n\n"
            "Write a compact MVP PRD to `live/prd.md` with:\n"
            "- Summary (3 sentences)\n"
            "- REQ-1 … REQ-N with acceptance criteria\n"
            "- Non-goals\n"
            "- Architecture notes that follow repository `architecture.md` "
            "(Celery+Redis for async tasks, no ORM, module table)\n"
            "Keep it small enough that the Coder agent can implement in a few files. "
            "Use write_file. Do not write production application source code."
        )
        tools = tools_for_agent("product-architect-designer")
        assert_has_graphify(tools)
        results["product-architect-designer"] = run_agent(
            client=api, model=model_name,
            system=system_prompt_for(
                "product-architect-designer", "product-architect-designer-agent.md"
            ),
            tools=tools, user_message=arch_task,
            max_turns=max_turns, max_tokens=max_tokens,
            on_event=on_event, agent="product-architect-designer",
        )
        if results["product-architect-designer"].final_text:
            final_bits.append(results["product-architect-designer"].final_text)

    # ---- 3. Coder ----
    if run_coder:
        prd = "live/prd.md" if (workspace / "live" / "prd.md").is_file() else None
        if prd is None:
            # Synthesize a tiny PRD so the coder still has a contract
            (workspace / "live").mkdir(parents=True, exist_ok=True)
            (workspace / "live" / "prd.md").write_text(
                "# Auto PRD\n\n## REQ-1\n"
                f"Implement the user's request as a small, testable Python module.\n\n"
                f"User request:\n> {user_message}\n",
                encoding="utf-8",
            )
            prd = "live/prd.md"
        coder_task = (
            "Implement the specification completely, including tests.\n"
            f"Read `{prd}` and repository `architecture.md` first (follow its module layout, "
            "no ORM, Celery+Redis for tasks). Prefer find for discovery. Write code under the "
            "workspace root (not inside prompts/). Tag implementations with requirement IDs.\n\n"
            f"Original user request for context:\n{user_message}"
        )
        tools = tools_for_agent("coder")
        assert_has_graphify(tools)
        results["coder"] = run_agent(
            client=api, model=model_name,
            system=system_prompt_for("coder", "coder-agent.md"),
            tools=tools, user_message=coder_task,
            max_turns=max_turns, max_tokens=max_tokens,
            on_event=on_event, agent="coder",
        )
        if results["coder"].final_text:
            final_bits.append(results["coder"].final_text)

    # Mark other roster agents as idle (so the UI can show them greyed)
    triggered = set(results)
    for entry in AGENT_ROSTER:
        if entry["id"] not in triggered:
            _emit(on_event, {
                "type": "agent_idle",
                "agent": entry["id"],
                "reason": "Not selected for this request",
            })

    summary = "\n\n---\n\n".join(b for b in final_bits if b.strip()) or (
        "Agents finished without a final text reply. Check the live timeline."
    )
    _emit(on_event, {
        "type": "pipeline_done",
        "agents": sorted(results),
        "summary": summary[:4000],
    })
    return {
        "summary": summary,
        "agents": {k: {"stop_reason": v.stop_reason, "turns": v.turns,
                       "tools": len(v.tool_calls)} for k, v in results.items()},
    }
