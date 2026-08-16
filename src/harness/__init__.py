"""Project-owned Agent Harness contracts and orchestration."""

# Keep this package initializer free of AgentHarness/service imports.
# ``src.agent.runtime`` imports ``src.harness.contracts``; eagerly importing
# the service here would create a cycle back into the runtime module.  The
# provider-neutral Tool boundary is safe to expose directly.

from .tool_runtime import (
    ReplayAssessment,
    ReplayDecision,
    ReplayPolicy,
    ToolEffectStatus,
    ToolIntent,
    ToolOutcome,
    ToolRuntime,
    assess_replay,
    logical_idempotency_key,
    normalize_replay_verifier_result,
)

__all__ = [
    "ReplayAssessment",
    "ReplayDecision",
    "ReplayPolicy",
    "ToolEffectStatus",
    "ToolIntent",
    "ToolOutcome",
    "ToolRuntime",
    "assess_replay",
    "logical_idempotency_key",
    "normalize_replay_verifier_result",
]
