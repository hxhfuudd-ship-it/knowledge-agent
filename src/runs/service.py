"""Compatibility alias for the canonical Agent Harness."""

from ..harness.service import AgentHarness

RunService = AgentHarness

__all__ = ["AgentHarness", "RunService"]
