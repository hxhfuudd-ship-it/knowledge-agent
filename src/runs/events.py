"""Stable public event names emitted for durable Runs."""

MESSAGE_DELTA = "message.delta"
SKILL_SELECTED = "skill.selected"
TOOL_STARTED = "tool.started"
TOOL_COMPLETED = "tool.completed"
TOOL_FAILED = "tool.failed"
RUN_STEP = "run.step"
SOURCE_ADDED = "source.added"
TRACE_UPDATED = "trace.updated"

__all__ = [
    "MESSAGE_DELTA",
    "RUN_STEP",
    "SKILL_SELECTED",
    "SOURCE_ADDED",
    "TOOL_COMPLETED",
    "TOOL_FAILED",
    "TOOL_STARTED",
    "TRACE_UPDATED",
]
