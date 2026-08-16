"""Canonical Run/Attempt lifecycle state machine.

The Harness owns a Run's lifecycle, while persistence and transport layers may
still expose the older v1 status names.  This module is intentionally pure:
it has no database, runtime, or HTTP dependencies and can be used by those
layers for validation and compatibility projection.

Canonical lifecycle::

    queued -> in_progress -> waiting_for_approval -> in_progress
                       |              |             |
                       v              v             v
                 cancelling       cancelled      completed/failed
                       |
                       v
                  interrupted

``interrupted`` is deliberately terminal for the execution attempt.  It means
an external effect may have happened and must be reconciled before a separately
created retry is allowed; it is not silently reopened by this state machine.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from enum import Enum
from types import MappingProxyType
from typing import Any, Final


class RunStatus(str, Enum):
    """Canonical durable status for one Run/Attempt."""

    QUEUED = "queued"
    IN_PROGRESS = "in_progress"
    WAITING_FOR_APPROVAL = "waiting_for_approval"
    CANCELLING = "cancelling"
    INTERRUPTED = "interrupted"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"


CANONICAL_RUN_STATUSES: Final[frozenset[str]] = frozenset(item.value for item in RunStatus)
TERMINAL_RUN_STATUSES: Final[frozenset[str]] = frozenset(
    {
        RunStatus.INTERRUPTED.value,
        RunStatus.COMPLETED.value,
        RunStatus.FAILED.value,
        RunStatus.CANCELLED.value,
    }
)

# A frozenset per source makes the transition contract immutable and easy to
# consume from conformance tests or a future persistence compare-and-set.
ALLOWED_RUN_TRANSITIONS: Final = MappingProxyType(
    {
        RunStatus.QUEUED.value: frozenset({RunStatus.IN_PROGRESS.value, RunStatus.CANCELLED.value}),
        RunStatus.IN_PROGRESS.value: frozenset(
            {
                RunStatus.WAITING_FOR_APPROVAL.value,
                RunStatus.CANCELLING.value,
                RunStatus.INTERRUPTED.value,
                RunStatus.COMPLETED.value,
                RunStatus.FAILED.value,
            }
        ),
        RunStatus.WAITING_FOR_APPROVAL.value: frozenset(
            {
                RunStatus.IN_PROGRESS.value,
                RunStatus.CANCELLED.value,
                RunStatus.FAILED.value,
            }
        ),
        RunStatus.CANCELLING.value: frozenset(
            {RunStatus.CANCELLED.value, RunStatus.INTERRUPTED.value}
        ),
        RunStatus.INTERRUPTED.value: frozenset(),
        RunStatus.COMPLETED.value: frozenset(),
        RunStatus.FAILED.value: frozenset(),
        RunStatus.CANCELLED.value: frozenset(),
    }
)


class RunStateError(ValueError):
    """Base error for invalid lifecycle input."""


class UnknownRunStatusError(RunStateError):
    """Raised when a persisted or requested status is not recognized."""


class InvalidRunTransitionError(RunStateError):
    """Raised when a Run attempts a transition outside the contract."""


class TerminalRunMutationError(InvalidRunTransitionError):
    """Raised when a terminal Run is reopened or changed to another status."""


# Common external spellings accepted while v1 callers are being migrated.
_STATUS_ALIASES: Final[dict[str, str]] = {
    "queued": RunStatus.QUEUED.value,
    "running": RunStatus.IN_PROGRESS.value,
    "in_progress": RunStatus.IN_PROGRESS.value,
    "in-progress": RunStatus.IN_PROGRESS.value,
    "requires_action": RunStatus.WAITING_FOR_APPROVAL.value,
    "waiting_approval": RunStatus.WAITING_FOR_APPROVAL.value,
    "waiting_for_permission": RunStatus.WAITING_FOR_APPROVAL.value,
    "waiting_for_approval": RunStatus.WAITING_FOR_APPROVAL.value,
    "cancelling": RunStatus.CANCELLING.value,
    "canceling": RunStatus.CANCELLING.value,
    "interrupted": RunStatus.INTERRUPTED.value,
    "completed": RunStatus.COMPLETED.value,
    "failed": RunStatus.FAILED.value,
    "cancelled": RunStatus.CANCELLED.value,
    "canceled": RunStatus.CANCELLED.value,
}

_EFFECT_UNKNOWN_CATEGORIES: Final[frozenset[str]] = frozenset(
    {
        "effect_unknown",
        "effect-unknown",
        "unknown_effect",
        "unknown-effect",
        "external_effect_unknown",
        "external-effect-unknown",
        "unknown_external_effect",
        "unknown-external-effect",
        "needs_reconciliation",
        "needs-reconciliation",
        "reconciliation_required",
        "reconciliation-required",
    }
)


def normalize_run_status(status: RunStatus | str) -> RunStatus:
    """Normalize a canonical or compatibility status to :class:`RunStatus`."""

    if isinstance(status, RunStatus):
        return status
    if not isinstance(status, str):
        raise UnknownRunStatusError("Run status must be a string, got %r" % (type(status).__name__,))
    normalized = status.strip().lower()
    value = _STATUS_ALIASES.get(normalized)
    if value is None:
        raise UnknownRunStatusError("Unknown Run status: %s" % status)
    return RunStatus(value)


def is_terminal_status(status: RunStatus | str) -> bool:
    """Return whether ``status`` is terminal for this execution attempt."""

    return normalize_run_status(status).value in TERMINAL_RUN_STATUSES


def allowed_run_transitions(status: RunStatus | str) -> frozenset[str]:
    """Return the immutable set of next canonical statuses for ``status``."""

    return ALLOWED_RUN_TRANSITIONS[normalize_run_status(status).value]


def can_transition(source: RunStatus | str | None, target: RunStatus | str) -> bool:
    """Return whether a state change is valid.

    Repeating the same state is valid and supports idempotent status writes;
    terminal immutability validation still prevents reopening a terminal Run.
    """

    target_status = normalize_run_status(target)
    if source is None:
        return target_status is RunStatus.QUEUED
    source_status = normalize_run_status(source)
    return source_status == target_status or target_status.value in allowed_run_transitions(source_status)


def validate_transition(source: RunStatus | str | None, target: RunStatus | str) -> RunStatus:
    """Validate and return ``target`` as a canonical status.

    Raises :class:`TerminalRunMutationError` for any attempted change after a
    terminal state, and :class:`InvalidRunTransitionError` otherwise.
    """

    target_status = normalize_run_status(target)
    if source is None:
        if target_status is RunStatus.QUEUED:
            return target_status
        raise InvalidRunTransitionError("A new Run must start in queued, not %s" % target_status.value)
    source_status = normalize_run_status(source)
    if source_status == target_status:
        return target_status
    if is_terminal_status(source_status):
        raise TerminalRunMutationError(
            "Terminal Run status %r is immutable; cannot transition to %r"
            % (source_status.value, target_status.value)
        )
    if target_status.value not in allowed_run_transitions(source_status):
        raise InvalidRunTransitionError(
            "Invalid Run transition: %s -> %s" % (source_status.value, target_status.value)
        )
    return target_status


def _truthy(value: Any) -> bool:
    """Interpret persisted boolean-ish values without treating ``'false'`` as true."""

    if isinstance(value, str):
        return value.strip().lower() in {"1", "true", "yes", "on"}
    return bool(value)


def _contains_effect_unknown(value: Any) -> bool:
    """Find an explicit unknown-external-effect marker in persisted details."""

    if isinstance(value, Mapping):
        for key, child in value.items():
            key_name = str(key).strip().lower().replace(" ", "_")
            if key_name in {
                "effect_unknown",
                "external_effect_unknown",
                "needs_reconciliation",
                "reconciliation_required",
            } and _truthy(child):
                return True
            if key_name in {"category", "code", "reason", "failure_category", "error_category"}:
                if isinstance(child, str):
                    token = child.strip().lower().replace(" ", "_")
                    if token in _EFFECT_UNKNOWN_CATEGORIES:
                        return True
            if _contains_effect_unknown(child):
                return True
    elif isinstance(value, (list, tuple, set, frozenset)):
        return any(_contains_effect_unknown(child) for child in value)
    elif isinstance(value, str):
        token = value.strip().lower().replace(" ", "_")
        return token in _EFFECT_UNKNOWN_CATEGORIES
    return False


def project_v1_run_status(
    persisted: Mapping[str, Any] | RunStatus | str,
    *,
    cancel_requested: bool | None = None,
    result: Mapping[str, Any] | None = None,
    error: Mapping[str, Any] | str | None = None,
) -> RunStatus:
    """Project a v1 persisted Run row into the canonical lifecycle status.

    ``persisted`` may be a row-shaped mapping or a bare v1 status.  The
    ``running`` + ``cancel_requested`` combination is projected to
    ``cancelling``.  A failed Run with an explicit unknown-effect/reconciliation
    marker is projected to ``interrupted`` so recovery never replays a possibly
    side-effecting Tool call.
    """

    if isinstance(persisted, Mapping):
        raw_status = persisted.get("status")
        if cancel_requested is None:
            cancel_requested = _truthy(persisted.get("cancel_requested", False))
        if result is None and isinstance(persisted.get("result"), Mapping):
            result = persisted["result"]
        if error is None:
            error = persisted.get("error")
        details: Any = persisted
    else:
        raw_status = persisted.value if isinstance(persisted, RunStatus) else persisted
        details = {}

    status = normalize_run_status(raw_status)
    if status is RunStatus.IN_PROGRESS and _truthy(cancel_requested):
        return RunStatus.CANCELLING
    if status is RunStatus.FAILED and _contains_effect_unknown((result, error, details)):
        return RunStatus.INTERRUPTED
    return status


# Explicit alias used by callers that describe this operation as a projection.
canonical_status_from_v1 = project_v1_run_status


def validate_terminal_immutability(
    previous: Mapping[str, Any] | RunStatus | str,
    candidate: Mapping[str, Any] | RunStatus | str,
) -> None:
    """Validate that a terminal Run is not reopened or changed in status.

    This function intentionally checks lifecycle status only.  Timestamp or
    audit-field updates are persistence concerns; callers should use a
    compare-and-set on the status plus their own immutable-column policy.
    """

    previous_status = (
        project_v1_run_status(previous) if isinstance(previous, Mapping) else normalize_run_status(previous)
    )
    candidate_status = (
        project_v1_run_status(candidate) if isinstance(candidate, Mapping) else normalize_run_status(candidate)
    )
    if previous_status == candidate_status:
        return
    if is_terminal_status(previous_status):
        raise TerminalRunMutationError(
            "Terminal Run status %r is immutable; candidate status is %r"
            % (previous_status.value, candidate_status.value)
        )


@dataclass(frozen=True, slots=True)
class RunState:
    """Small immutable value object for pure lifecycle operations."""

    status: RunStatus

    def __post_init__(self) -> None:
        object.__setattr__(self, "status", normalize_run_status(self.status))

    @classmethod
    def from_v1(cls, persisted: Mapping[str, Any] | RunStatus | str) -> "RunState":
        return cls(project_v1_run_status(persisted))

    @property
    def is_terminal(self) -> bool:
        return is_terminal_status(self.status)

    def can_transition_to(self, target: RunStatus | str) -> bool:
        return can_transition(self.status, target)

    def transition_to(self, target: RunStatus | str) -> "RunState":
        return RunState(validate_transition(self.status, target))


__all__ = [
    "ALLOWED_RUN_TRANSITIONS",
    "CANONICAL_RUN_STATUSES",
    "InvalidRunTransitionError",
    "RunState",
    "RunStateError",
    "RunStatus",
    "TERMINAL_RUN_STATUSES",
    "TerminalRunMutationError",
    "UnknownRunStatusError",
    "allowed_run_transitions",
    "can_transition",
    "canonical_status_from_v1",
    "is_terminal_status",
    "normalize_run_status",
    "project_v1_run_status",
    "validate_terminal_immutability",
    "validate_transition",
]
