"""Temporal workflow = durable stage machine (replaces in-process loop when enabled).

Activities are referenced by **name** so the workflow sandbox never imports
runners / pathlib side effects.
"""

from __future__ import annotations

from datetime import timedelta
from typing import Any

from temporalio import workflow
from temporalio.common import RetryPolicy

# LLM agent activities can run a long time; do not retry billing pauses as failures.
_AGENT_RETRY = RetryPolicy(maximum_attempts=1)
_SHORT = RetryPolicy(maximum_attempts=3, initial_interval=timedelta(seconds=1))
_AGENT_TIMEOUT = timedelta(hours=2)
_SHORT_TIMEOUT = timedelta(minutes=5)


@workflow.defn(name="AgentPipelineWorkflow")
class AgentPipelineWorkflow:
    """Workflow id should equal run_id."""

    def __init__(self) -> None:
        self._resume_billing = False
        self._phase = "starting"
        self._current_agent: str | None = None
        self._status = "in_progress"

    @workflow.signal
    def resume_after_billing(self) -> None:
        self._resume_billing = True

    @workflow.query
    def snapshot(self) -> dict[str, Any]:
        return {
            "phase": self._phase,
            "current_agent": self._current_agent,
            "status": self._status,
            "awaiting_billing_resume": self._status == "paused_billing",
        }

    async def _act(
        self,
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

    @workflow.run
    async def run(self, inp: dict[str, Any]) -> dict[str, Any]:
        workspace = str(inp["workspace"])
        run_id = str(inp["run_id"])
        max_turns = int(inp.get("max_turns") or 12)
        max_tokens = int(inp.get("max_tokens") or 2500)

        boot = await self._act(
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
                "backend": "temporal",
            }

        message = boot["user_message"]
        completed: list[str] = list(boot["completed"])
        pending: list[str] = list(boot["pending"])
        model = boot.get("model")
        results: dict[str, dict[str, Any]] = {}
        final_bits: list[str] = []
        resume_next = bool(inp.get("resume"))

        while pending:
            agent_id = pending.pop(0)
            self._current_agent = agent_id
            self._phase = f"running:{agent_id}"
            self._status = "in_progress"

            result = await self._act(
                "run_named_agent_activity",
                {
                    "workspace": workspace,
                    "run_id": run_id,
                    "agent_id": agent_id,
                    "user_message": message,
                    "model": model,
                    "max_turns": max_turns,
                    "max_tokens": max_tokens,
                    "resume": resume_next,
                    "completed": completed,
                    "pending": pending,
                },
                timeout=_AGENT_TIMEOUT,
                retry=_AGENT_RETRY,
                heartbeat=timedelta(minutes=10),
            )
            resume_next = False
            results[agent_id] = result
            if result.get("final_text"):
                final_bits.append(result["final_text"])

            if result.get("status") == "paused_billing":
                self._status = "paused_billing"
                self._phase = "awaiting_billing_resume"
                await self._act(
                    "save_stage_activity",
                    {
                        "workspace": workspace,
                        "run_id": run_id,
                        "user_message": message,
                        "completed": completed,
                        "pending": pending,
                        "current_agent": agent_id,
                        "status": "paused_billing",
                        "summary": result.get("final_text") or "",
                    },
                )
                await self._act(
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
                            "backend": "temporal",
                        },
                    },
                )
                await workflow.wait_condition(lambda: self._resume_billing)
                self._resume_billing = False
                self._status = "in_progress"
                pending = [agent_id, *pending]
                resume_next = True
                continue

            if result.get("status") != "completed":
                self._status = "failed"
                summary = result.get("final_text") or result.get("stop_reason") or "failed"
                await self._act(
                    "save_stage_activity",
                    {
                        "workspace": workspace,
                        "run_id": run_id,
                        "user_message": message,
                        "completed": completed,
                        "pending": pending,
                        "current_agent": agent_id,
                        "status": "failed",
                        "summary": summary,
                    },
                )
                await self._act(
                    "emit_pipeline_event",
                    {
                        "workspace": workspace,
                        "run_id": run_id,
                        "event": {
                            "type": "pipeline_done",
                            "run_id": run_id,
                            "agents": sorted(results),
                            "status": "failed",
                            "summary": str(summary)[:4000],
                            "backend": "temporal",
                        },
                    },
                )
                return {
                    "summary": summary,
                    "status": "failed",
                    "run_id": run_id,
                    "agents": {
                        k: {
                            "stop_reason": v.get("stop_reason"),
                            "turns": v.get("turns"),
                            "status": v.get("status"),
                            "tools": len(v.get("tool_calls") or []),
                        }
                        for k, v in results.items()
                    },
                    "backend": "temporal",
                }

            completed.append(agent_id)
            if agent_id == "orchestrator":
                follow = await self._act(
                    "resolve_follow_on_activity",
                    {
                        "workspace": workspace,
                        "user_message": message,
                        "completed": completed,
                    },
                )
                for nxt in follow:
                    if nxt not in completed and nxt not in pending:
                        pending.append(nxt)

            await self._act(
                "save_stage_activity",
                {
                    "workspace": workspace,
                    "run_id": run_id,
                    "user_message": message,
                    "completed": completed,
                    "pending": pending,
                    "current_agent": None,
                    "status": "in_progress" if pending else "completed",
                },
            )

        triggered = sorted(set(results) | set(completed))
        await self._act(
            "mark_idle_agents",
            {"workspace": workspace, "run_id": run_id, "triggered": triggered},
        )

        summary = "\n\n---\n\n".join(b for b in final_bits if b and str(b).strip()) or (
            "Agents finished without a final text reply. Check the live timeline."
        )
        self._status = "completed"
        self._phase = "done"
        self._current_agent = None
        await self._act(
            "save_stage_activity",
            {
                "workspace": workspace,
                "run_id": run_id,
                "user_message": message,
                "completed": completed,
                "pending": [],
                "current_agent": None,
                "status": "completed",
                "summary": summary[:2000],
            },
        )
        await self._act(
            "emit_pipeline_event",
            {
                "workspace": workspace,
                "run_id": run_id,
                "event": {
                    "type": "pipeline_done",
                    "run_id": run_id,
                    "agents": triggered,
                    "status": "completed",
                    "summary": summary[:4000],
                    "backend": "temporal",
                },
            },
        )
        return {
            "summary": summary,
            "status": "completed",
            "run_id": run_id,
            "agents": {
                k: {
                    "stop_reason": v.get("stop_reason"),
                    "turns": v.get("turns"),
                    "status": v.get("status"),
                    "tools": len(v.get("tool_calls") or []),
                }
                for k, v in results.items()
            },
            "backend": "temporal",
        }
