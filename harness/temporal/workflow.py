"""Temporal workflows for the agent pipeline.

    RunWorkflow            one per user request (workflow id == run_id)
      |- AgentWorkflow     one child per agent
      |  stage 0  orchestrator (route)
      |  stage 1  product-architect-designer
      |  stage 2  web-fetching + data-modeling        at the same time
      |  stage 3  backend + frontend                  at the same time
      |  stage 4  qa + refactoring                    at the same time
      |  stage 5  reconciler
      |  stage 6  coder

RunWorkflow keeps going when an agent fails. It moves to ``needs_attention`` and
waits for the signals ``retry_agent(name)``, ``skip_agent(name)`` or ``stop``.
Agents in the same stage do not cancel each other: the parent waits for all of
them, then asks about the failed ones.

Activities are referenced by **name** so the workflow sandbox never imports
runners / pathlib side effects. ``harness.stage_table`` is a pure module.
"""

from __future__ import annotations

import asyncio
from datetime import timedelta
from typing import Any

from temporalio import workflow
from temporalio.common import RetryPolicy

with workflow.unsafe.imports_passed_through():
    from harness.stage_table import group_stages

# LLM agent activities can run a long time; billing pauses are handled by the child.
_AGENT_RETRY = RetryPolicy(maximum_attempts=1)
_SHORT = RetryPolicy(maximum_attempts=3, initial_interval=timedelta(seconds=1))
_AGENT_TIMEOUT = timedelta(hours=2)
_SHORT_TIMEOUT = timedelta(minutes=5)

BACKEND = "temporal"


def _failed_result(agent_id: str, stop_reason: str, text: str) -> dict[str, Any]:
    return {
        "agent_id": agent_id,
        "status": "failed",
        "stop_reason": stop_reason,
        "turns": 0,
        "final_text": text,
        "error_class": None,
        "artifact_paths": [],
        "tool_calls": [],
        "messages": [],
    }


async def _act(
    name: str,
    arg: Any,
    *,
    timeout: timedelta = _SHORT_TIMEOUT,
    retry: RetryPolicy = _SHORT,
    heartbeat: timedelta | None = None,
) -> Any:
    return await workflow.execute_activity(
        name,
        arg,
        start_to_close_timeout=timeout,
        heartbeat_timeout=heartbeat,
        retry_policy=retry,
    )


@workflow.defn(name="AgentWorkflow")
class AgentWorkflow:
    """Runs one agent. Waits for ``resume`` after a billing pause (costs nothing)."""

    def __init__(self) -> None:
        self._resume = False
        self._stop = False
        self._status = "queued"
        self._attempts = 0

    @workflow.signal
    def resume(self) -> None:
        self._resume = True

    @workflow.signal
    def stop(self) -> None:
        self._stop = True

    @workflow.query
    def progress(self) -> dict[str, Any]:
        return {"status": self._status, "attempts": self._attempts}

    @workflow.run
    async def run(self, inp: dict[str, Any]) -> dict[str, Any]:
        agent_id = str(inp["agent_id"])
        workspace = str(inp["workspace"])
        run_id = str(inp["run_id"])
        resume = bool(inp.get("resume"))
        fresh = bool(inp.get("fresh"))

        while True:
            if self._stop:
                self._status = "stopped"
                return _failed_result(agent_id, "stopped", "Stopped by the user.")
            self._status = "running"
            self._resume = False  # a resume sent before the pause is not a top-up
            self._attempts += 1
            result = await _act(
                "run_named_agent_activity",
                {
                    "workspace": workspace,
                    "run_id": run_id,
                    "agent_id": agent_id,
                    "user_message": inp["user_message"],
                    "model": inp.get("model"),
                    "max_turns": inp.get("max_turns"),
                    "max_tokens": inp.get("max_tokens"),
                    "resume": resume,
                    "fresh": fresh,
                    "input_paths": inp.get("input_paths") or [],
                },
                timeout=_AGENT_TIMEOUT,
                retry=_AGENT_RETRY,
                heartbeat=timedelta(minutes=10),
            )
            fresh = False

            if result.get("status") != "paused_billing":
                self._status = str(result.get("status") or "failed")
                return result

            self._status = "paused_billing"
            await _act(
                "emit_pipeline_event",
                {
                    "workspace": workspace,
                    "run_id": run_id,
                    "event": {
                        "type": "pipeline_paused",
                        "run_id": run_id,
                        "agent": agent_id,
                        "reason": "billing",
                        "message": (
                            "Paused: provider billing/credits exhausted. "
                            "Add credits, then Resume with this run_id."
                        ),
                        "backend": BACKEND,
                    },
                },
            )
            parent = workflow.info().parent
            if parent is not None:
                try:
                    await workflow.get_external_workflow_handle(
                        parent.workflow_id
                    ).signal("child_paused", agent_id)
                except Exception:
                    pass  # parent already closed; the wait below still works
            await workflow.wait_condition(lambda: self._resume or self._stop)
            resume = True  # continue from the saved turn checkpoint


@workflow.defn(name="RunWorkflow")
class RunWorkflow:
    """Stage machine. Workflow id should equal run_id."""

    def __init__(self) -> None:
        self._phase = "starting"
        self._status = "in_progress"
        self._stage = 0
        self._children: dict[str, Any] = {}
        self._attempts: dict[str, int] = {}
        self._agent_status: dict[str, str] = {}
        self._failed: dict[str, str] = {}
        self._paused: set[str] = set()
        self._actions: list[tuple[str, str]] = []
        self._stop = False
        self._completed: list[str] = []
        self._pending: list[str] = []
        self._skipped: list[str] = []
        self._ctx: dict[str, Any] = {}

    # ---- signals ----

    @workflow.signal
    async def resume_after_billing(self) -> None:
        """After a top-up: pass ``resume`` to every paused agent at once."""
        for agent_id, handle in list(self._children.items()):
            if agent_id in self._paused:
                try:
                    await handle.signal("resume")
                except Exception:
                    pass
        self._paused.clear()
        if self._status == "paused_billing":
            self._status = "in_progress"

    @workflow.signal
    def child_paused(self, agent_id: str) -> None:
        self._paused.add(agent_id)
        self._status = "paused_billing"

    @workflow.signal
    def retry_agent(self, name: str) -> None:
        self._actions.append(("retry", name))

    @workflow.signal
    def skip_agent(self, name: str) -> None:
        self._actions.append(("skip", name))

    @workflow.signal
    async def stop(self) -> None:
        self._stop = True
        for handle in list(self._children.values()):
            try:
                await handle.signal("stop")
            except Exception:
                pass

    # ---- query ----

    @workflow.query
    def snapshot(self) -> dict[str, Any]:
        current = sorted(self._children)
        return {
            "phase": self._phase,
            "status": self._status,
            "stage": self._stage,
            "current_agent": current[0] if current else None,
            "current_agents": current,
            "agents": dict(self._agent_status),
            "attempts": dict(self._attempts),
            "needs_attention": sorted(self._failed),
            "failure_reasons": dict(self._failed),
            "paused_agents": sorted(self._paused),
            "awaiting_billing_resume": bool(self._paused),
            "completed": list(self._completed),
            "pending": list(self._pending),
            "skipped": list(self._skipped),
        }

    # ---- helpers ----

    async def _emit(self, event: dict[str, Any]) -> None:
        await _act(
            "emit_pipeline_event",
            {
                "workspace": self._ctx["workspace"],
                "run_id": self._ctx["run_id"],
                "event": {**event, "run_id": self._ctx["run_id"], "backend": BACKEND},
            },
        )

    async def _save_stage(self, status: str, summary: str = "", current: str | None = None) -> None:
        await _act(
            "save_stage_activity",
            {
                "workspace": self._ctx["workspace"],
                "run_id": self._ctx["run_id"],
                "user_message": self._ctx["message"],
                "completed": list(self._completed),
                "pending": list(self._pending),
                "current_agent": current,
                "status": status,
                "summary": summary,
            },
        )

    async def _run_agents(
        self, agents: list[str], *, resume: bool, fresh: bool = False
    ) -> dict[str, dict[str, Any]]:
        """Start one child workflow per agent, all at once, and wait for all of them."""
        handles: dict[str, Any] = {}
        for agent_id in agents:
            self._attempts[agent_id] = self._attempts.get(agent_id, 0) + 1
            handle = await workflow.start_child_workflow(
                "AgentWorkflow",
                {
                    "workspace": self._ctx["workspace"],
                    "run_id": self._ctx["run_id"],
                    "agent_id": agent_id,
                    "user_message": self._ctx["message"],
                    "model": self._ctx["model"],
                    "max_turns": self._ctx["max_turns"],
                    "max_tokens": self._ctx["max_tokens"],
                    "resume": resume,
                    "fresh": fresh,
                },
                id=f"{self._ctx['run_id']}:{agent_id}:{self._attempts[agent_id]}",
            )
            handles[agent_id] = handle
            self._children[agent_id] = handle
            self._agent_status[agent_id] = "running"

        gathered = await asyncio.gather(*handles.values(), return_exceptions=True)
        out: dict[str, dict[str, Any]] = {}
        for agent_id, item in zip(handles, gathered):
            self._children.pop(agent_id, None)
            self._paused.discard(agent_id)
            if isinstance(item, BaseException):
                item = _failed_result(agent_id, "child_workflow_error", f"{type(item).__name__}: {item}")
            out[agent_id] = item
            self._agent_status[agent_id] = str(item.get("status") or "failed")
        return out

    async def _on_success(self, agent_id: str, result: dict[str, Any]) -> None:
        if agent_id not in self._completed:
            self._completed.append(agent_id)
        if agent_id in self._pending:
            self._pending.remove(agent_id)
        self._failed.pop(agent_id, None)
        await _act(
            "collect_prd",
            {"workspace": self._ctx["workspace"], "run_id": self._ctx["run_id"], "agent_id": agent_id},
        )
        if agent_id == "orchestrator":
            follow = await _act(
                "resolve_follow_on_activity",
                {
                    "workspace": self._ctx["workspace"],
                    "user_message": self._ctx["message"],
                    "completed": list(self._completed),
                },
            )
            for nxt in follow:
                if nxt not in self._completed and nxt not in self._pending:
                    self._pending.append(nxt)

    @staticmethod
    def _reason(result: dict[str, Any]) -> str:
        return str(result.get("final_text") or result.get("stop_reason") or "failed")[:2000]

    # ---- run ----

    @workflow.run
    async def run(self, inp: dict[str, Any]) -> dict[str, Any]:
        workspace = str(inp["workspace"])
        run_id = str(inp["run_id"])
        self._ctx = {
            "workspace": workspace,
            "run_id": run_id,
            "message": inp["user_message"],
            "model": inp.get("model"),
            "max_turns": int(inp.get("max_turns") or 12),
            "max_tokens": int(inp.get("max_tokens") or 2500),
        }

        boot = await _act(
            "pipeline_bootstrap",
            {
                "workspace": workspace,
                "run_id": run_id,
                "user_message": inp["user_message"],
                "resume": bool(inp.get("resume")),
                "model": inp.get("model"),
            },
        )
        if not boot.get("ok"):
            self._status = "failed"
            return {
                "summary": boot.get("error") or "bootstrap failed",
                "status": "failed",
                "run_id": run_id,
                "agents": {},
                "backend": BACKEND,
            }

        self._ctx["message"] = boot["user_message"]
        self._ctx["model"] = boot.get("model")
        self._completed = list(boot["completed"])
        self._pending = list(boot["pending"])
        results: dict[str, dict[str, Any]] = {}
        final_bits: list[str] = []
        resume_next = bool(inp.get("resume"))

        while self._pending and not self._stop:
            wave = group_stages(self._pending)[0]
            self._stage += 1
            self._phase = f"stage {self._stage}: {' + '.join(wave)}"
            self._status = "in_progress"
            await self._save_stage("in_progress", current=wave[0])

            wave_results = await self._run_agents(wave, resume=resume_next)
            resume_next = False

            for agent_id, result in wave_results.items():
                results[agent_id] = result
                if result.get("status") == "completed":
                    if result.get("final_text"):
                        final_bits.append(result["final_text"])
                    await self._on_success(agent_id, result)
                elif result.get("stop_reason") != "stopped":
                    self._failed[agent_id] = self._reason(result)

            # A failed agent does not end the run. Wait for the user, agent by agent.
            while self._failed and not self._stop:
                self._status = "needs_attention"
                self._phase = "needs_attention"
                await self._save_stage(
                    "needs_attention", summary="; ".join(f"{k}: {v}" for k, v in self._failed.items())
                )
                await self._emit({
                    "type": "pipeline_paused",
                    "reason": "attention",
                    "agents": sorted(self._failed),
                    "failure_reasons": dict(self._failed),
                    "message": (
                        "Needs attention: " + ", ".join(sorted(self._failed))
                        + ". Send retry_agent(name), skip_agent(name) or stop."
                    ),
                })
                await workflow.wait_condition(lambda: bool(self._actions) or self._stop)
                if self._stop:
                    break
                action, name = self._actions.pop(0)
                if name not in self._failed:
                    continue  # stale signal
                self._status = "in_progress"
                if action == "skip":
                    reason = self._failed.pop(name)
                    await _act(
                        "record_skip",
                        {"workspace": workspace, "agent_id": name, "reason": reason},
                    )
                    if name in self._pending:
                        self._pending.remove(name)
                    self._skipped.append(name)
                    self._agent_status[name] = "skipped"
                    await self._emit({"type": "agent_skipped", "agent": name, "reason": reason})
                else:  # retry this agent alone; siblings that finished are not touched
                    plan = await _act(
                        "reopen_agent",
                        {"workspace": workspace, "run_id": run_id, "agent_id": name},
                    )
                    await self._emit({
                        "type": "agent_retry", "agent": name,
                        "continues_saved_state": bool(plan["resume"]),
                    })
                    retried = await self._run_agents(
                        [name], resume=bool(plan["resume"]), fresh=bool(plan["fresh"])
                    )
                    result = retried[name]
                    results[name] = result
                    if result.get("status") == "completed":
                        if result.get("final_text"):
                            final_bits.append(result["final_text"])
                        await self._on_success(name, result)
                    elif result.get("stop_reason") != "stopped":
                        self._failed[name] = self._reason(result)

            await self._save_stage("in_progress" if self._pending else "completed")

        agents_summary = {
            k: {
                "stop_reason": v.get("stop_reason"),
                "turns": v.get("turns"),
                "status": v.get("status"),
                "tools": len(v.get("tool_calls") or []),
            }
            for k, v in results.items()
        }

        if self._stop:
            self._status = "stopped"
            self._phase = "stopped"
            await self._save_stage("stopped", summary="Stopped by the user.")
            await self._emit({
                "type": "pipeline_done", "agents": sorted(results), "status": "stopped",
                "summary": "Stopped by the user.",
            })
            return {
                "summary": "Stopped by the user.",
                "status": "stopped",
                "run_id": run_id,
                "agents": agents_summary,
                "skipped": list(self._skipped),
                "backend": BACKEND,
            }

        triggered = sorted(set(results) | set(self._completed))
        await _act(
            "mark_idle_agents",
            {"workspace": workspace, "run_id": run_id, "triggered": triggered},
        )
        summary = "\n\n---\n\n".join(b for b in final_bits if b and str(b).strip()) or (
            "Agents finished without a final text reply. Check the live timeline."
        )
        self._status = "completed"
        self._phase = "done"
        await self._save_stage("completed", summary=summary[:2000])
        await self._emit({
            "type": "pipeline_done",
            "agents": triggered,
            "status": "completed",
            "summary": summary[:4000],
            "skipped": list(self._skipped),
        })
        return {
            "summary": summary,
            "status": "completed",
            "run_id": run_id,
            "agents": agents_summary,
            "skipped": list(self._skipped),
            "backend": BACKEND,
        }
