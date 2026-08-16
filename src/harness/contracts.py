"""Project-owned contracts at the Agent Harness runtime boundary."""

from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import dataclass
from typing import Any, Protocol, cast


ApprovalDecisions = dict[str, dict[str, Any] | str]


@dataclass(frozen=True, slots=True)
class ProjectExecutionContext:
    """Immutable Project revision identity frozen into one execution."""

    project_id: str
    root_fingerprint: str
    revision_id: str
    revision_hash: str
    catalog_hash: str
    engine: str
    table_names: tuple[str, ...]

    def __post_init__(self) -> None:
        # ``frozen=True`` alone does not protect a list supplied at runtime.
        # Normalize once so callers cannot mutate the context after a Run is
        # composed but before its ExecutionSnapshot is persisted.
        object.__setattr__(self, "table_names", tuple(self.table_names))

    def to_snapshot_record(self) -> dict[str, Any]:
        """Return the JSON-ready v2 snapshot record."""

        return {
            "project_id": self.project_id,
            "root_fingerprint": self.root_fingerprint,
            "revision_id": self.revision_id,
            "revision_hash": self.revision_hash,
            "catalog_hash": self.catalog_hash,
            "engine": self.engine,
            "table_names": list(self.table_names),
        }


@dataclass(frozen=True)
class RuntimeEvent:
    """Normalized event emitted by a model/runtime adapter."""

    type: str
    data: dict[str, Any]


class AgentRuntime(Protocol):
    """Legacy streaming runtime contract kept for existing adapters and tests."""

    def stream(
        self,
        *,
        thread_id: str,
        history: list[dict[str, Any]],
        prompt: str,
        approved_tools: set[str],
        resume_state: dict[str, Any] | None = None,
        approval_decisions: ApprovalDecisions | None = None,
        cancel_requested: Callable[[], bool] | None = None,
    ) -> Iterable[RuntimeEvent]:
        """Run one user turn and yield normalized runtime events."""


@dataclass(frozen=True)
class TurnRequest:
    """Provider-neutral input for one managed runtime execution."""

    thread_id: str
    history: list[dict[str, Any]]
    prompt: str
    approved_tools: set[str]
    resume_state: dict[str, Any] | None = None
    approval_decisions: ApprovalDecisions | None = None
    cancel_requested: Callable[[], bool] | None = None
    execution_snapshot: dict[str, Any] | None = None
    execution_snapshot_hash: str | None = None
    # Native managed runtimes may use this adapter to persist Tool
    # intent/effect/settlement.  Legacy ``stream`` runtimes intentionally do
    # not receive it so their public call signature stays backward compatible.
    run_id: str | None = None
    tool_runtime: Any | None = None


class ManagedRuntime(Protocol):
    """Runtime contract consumed by AgentHarness."""

    def execute(self, request: TurnRequest) -> Iterable[RuntimeEvent]:
        """Execute one Turn request and yield normalized runtime events."""


@dataclass(frozen=True)
class LegacyRuntimeAdapter:
    """Adapt an existing ``stream`` runtime to ``ManagedRuntime``."""

    runtime: AgentRuntime

    def execute(self, request: TurnRequest) -> Iterable[RuntimeEvent]:
        return self.runtime.stream(
            thread_id=request.thread_id,
            history=request.history,
            prompt=request.prompt,
            approved_tools=request.approved_tools,
            resume_state=request.resume_state,
            approval_decisions=request.approval_decisions,
            cancel_requested=request.cancel_requested,
        )


def as_managed_runtime(runtime: AgentRuntime | ManagedRuntime) -> ManagedRuntime:
    """Return a native managed runtime or adapt a legacy stream runtime."""

    if callable(getattr(runtime, "execute", None)):
        return cast(ManagedRuntime, runtime)
    return LegacyRuntimeAdapter(cast(AgentRuntime, runtime))


__all__ = [
    "AgentRuntime",
    "ApprovalDecisions",
    "LegacyRuntimeAdapter",
    "ManagedRuntime",
    "ProjectExecutionContext",
    "RuntimeEvent",
    "TurnRequest",
    "as_managed_runtime",
]
