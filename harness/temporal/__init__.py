"""Temporal workflow + activities wrapping durable agent runners.

Import workflow from ``harness.temporal.workflow`` directly in the worker to
avoid pulling client helpers into the sandbox validation path.
"""

from __future__ import annotations

from typing import Any

__all__ = [
    "AgentPipelineWorkflow",
    "TASK_QUEUE",
    "connect_client",
    "resume_pipeline_workflow",
    "start_pipeline_workflow",
    "temporal_enabled",
]


def __getattr__(name: str) -> Any:
    if name == "AgentPipelineWorkflow":
        from .workflow import AgentPipelineWorkflow

        return AgentPipelineWorkflow
    if name in (
        "TASK_QUEUE",
        "connect_client",
        "resume_pipeline_workflow",
        "start_pipeline_workflow",
        "temporal_enabled",
    ):
        from . import client

        return getattr(client, name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
