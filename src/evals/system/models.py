"""Contracts for deterministic, full-Harness system evaluations."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any, Literal


SystemScenario = Literal[
    "run",
    "approval_resume",
    "cancel_queued",
    "queued_restart",
    "orphaned_running_recovery",
    "snapshot_mismatch",
]
SystemResultStatus = Literal["passed", "quality_failure", "execution_error", "not_evaluable"]


@dataclass(frozen=True)
class SystemExpectation:
    """Deterministic facts required for one system case to pass."""

    terminal_state: str = "completed"
    required_events: tuple[str, ...] = ()
    response_contains: tuple[str, ...] = ()
    approval_statuses: tuple[str, ...] = ()
    recovery_kind: str | None = None
    required_identity: tuple[str, ...] = ()
    error_category: str | None = None


@dataclass(frozen=True)
class SystemBenchmarkCase:
    """One isolated ScriptedRuntime case executed by the production Harness."""

    case_id: str
    input: str
    script: dict[str, Any]
    scenario: SystemScenario = "run"
    expectation: SystemExpectation = field(default_factory=SystemExpectation)
    approval_decision: bool = True


@dataclass
class SystemObservation:
    """Durable evidence collected after a system case finishes."""

    thread_id: str = ""
    run_id: str = ""
    terminal_state: str = ""
    response: str = ""
    error: str = ""
    error_category: str | None = None
    mismatches: list[dict[str, Any]] = field(default_factory=list)
    events: list[dict[str, Any]] = field(default_factory=list)
    approvals: list[dict[str, Any]] = field(default_factory=list)
    approval_pause: list[dict[str, Any]] = field(default_factory=list)
    recovery: dict[str, Any] = field(default_factory=dict)
    runtime_calls: list[dict[str, Any]] = field(default_factory=list)
    trace_id: str | None = None
    harness_version: str | None = None
    event_schema_version: str | None = None
    snapshot_hash: str | None = None


@dataclass
class SystemBenchmarkResult:
    """Case result with execution, quality, and evidence failures separated."""

    case_id: str
    scenario: SystemScenario
    status: SystemResultStatus
    passed: bool
    observation: SystemObservation
    checks: dict[str, bool] = field(default_factory=dict)
    failures: list[str] = field(default_factory=list)
    missing_evidence: list[str] = field(default_factory=list)
    latency_ms: float = 0.0
    runner_error: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


__all__ = [
    "SystemBenchmarkCase",
    "SystemBenchmarkResult",
    "SystemExpectation",
    "SystemObservation",
    "SystemResultStatus",
    "SystemScenario",
]
