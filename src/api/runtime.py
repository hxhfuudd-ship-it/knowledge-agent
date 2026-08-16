"""Compatibility imports for the canonical Agent runtime.

New code must import from :mod:`src.agent.runtime`.
"""

from ..agent.runtime import (
    AgentRuntime,
    OpenAIAgentsRuntime,
    RuntimeEvent,
    _artifact_from_tool_call,
    _configured_sdk_model,
    _sources_from_tool_call,
    runtime_failure_details,
)

__all__ = ["AgentRuntime", "OpenAIAgentsRuntime", "RuntimeEvent", "runtime_failure_details"]
