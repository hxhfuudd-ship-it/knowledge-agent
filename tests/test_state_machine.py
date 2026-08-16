"""Conformance tests for the canonical Run/Attempt lifecycle."""

import pytest

from src.harness.state_machine import (
    ALLOWED_RUN_TRANSITIONS,
    CANONICAL_RUN_STATUSES,
    InvalidRunTransitionError,
    RunState,
    RunStatus,
    TERMINAL_RUN_STATUSES,
    TerminalRunMutationError,
    UnknownRunStatusError,
    can_transition,
    is_terminal_status,
    project_v1_run_status,
    validate_terminal_immutability,
    validate_transition,
)


def test_canonical_statuses_and_transition_table_match_the_harness_contract():
    assert CANONICAL_RUN_STATUSES == {
        "queued",
        "in_progress",
        "waiting_for_approval",
        "cancelling",
        "interrupted",
        "completed",
        "failed",
        "cancelled",
    }
    assert TERMINAL_RUN_STATUSES == {"interrupted", "completed", "failed", "cancelled"}
    assert ALLOWED_RUN_TRANSITIONS == {
        "queued": frozenset({"in_progress", "cancelled"}),
        "in_progress": frozenset(
            {"waiting_for_approval", "cancelling", "interrupted", "completed", "failed"}
        ),
        "waiting_for_approval": frozenset({"in_progress", "cancelled", "failed"}),
        "cancelling": frozenset({"cancelled", "interrupted"}),
        "interrupted": frozenset(),
        "completed": frozenset(),
        "failed": frozenset(),
        "cancelled": frozenset(),
    }


@pytest.mark.parametrize(
    ("v1", "expected"),
    [
        ("queued", RunStatus.QUEUED),
        ("running", RunStatus.IN_PROGRESS),
        ("requires_action", RunStatus.WAITING_FOR_APPROVAL),
        ("completed", RunStatus.COMPLETED),
        ("failed", RunStatus.FAILED),
        ("cancelled", RunStatus.CANCELLED),
    ],
)
def test_v1_statuses_project_to_canonical_statuses(v1, expected):
    assert project_v1_run_status(v1) is expected


def test_running_with_cancel_request_projects_to_cancelling():
    assert project_v1_run_status({"status": "running", "cancel_requested": 1}) is RunStatus.CANCELLING
    assert project_v1_run_status({"status": "running", "cancel_requested": "false"}) is RunStatus.IN_PROGRESS


@pytest.mark.parametrize(
    "details",
    [
        {"result": {"category": "effect_unknown"}},
        {"error": {"code": "external-effect-unknown"}},
        {"result": {"details": {"needs_reconciliation": True}}},
    ],
)
def test_failed_unknown_external_effect_projects_to_interrupted(details):
    assert project_v1_run_status({"status": "failed", **details}) is RunStatus.INTERRUPTED


def test_unknown_status_is_not_silently_defaulted():
    with pytest.raises(UnknownRunStatusError):
        project_v1_run_status("something_new")


@pytest.mark.parametrize(
    ("source", "target"),
    [
        ("queued", "in_progress"),
        ("queued", "cancelled"),
        ("in_progress", "waiting_for_approval"),
        ("in_progress", "cancelling"),
        ("in_progress", "interrupted"),
        ("in_progress", "completed"),
        ("in_progress", "failed"),
        ("waiting_for_approval", "in_progress"),
        ("waiting_for_approval", "cancelled"),
        ("waiting_for_approval", "failed"),
        ("cancelling", "cancelled"),
        ("cancelling", "interrupted"),
    ],
)
def test_allowed_transitions(source, target):
    assert can_transition(source, target)
    assert validate_transition(source, target) is RunStatus(target)


@pytest.mark.parametrize(
    ("source", "target"),
    [
        ("queued", "completed"),
        ("queued", "failed"),
        ("in_progress", "queued"),
        ("waiting_for_approval", "completed"),
        ("cancelling", "completed"),
        ("interrupted", "in_progress"),
    ],
)
def test_invalid_transitions_are_rejected(source, target):
    assert not can_transition(source, target)
    with pytest.raises(InvalidRunTransitionError):
        validate_transition(source, target)


@pytest.mark.parametrize("status", sorted(TERMINAL_RUN_STATUSES))
def test_terminal_statuses_are_immutable(status):
    assert is_terminal_status(status)
    with pytest.raises(TerminalRunMutationError):
        validate_transition(status, "in_progress")
    validate_terminal_immutability(status, status)


def test_repeated_same_state_transition_is_idempotent():
    assert can_transition("completed", "completed")
    assert validate_transition("completed", "completed") is RunStatus.COMPLETED


def test_new_runs_have_only_one_valid_initial_transition():
    assert can_transition(None, "queued")
    assert validate_transition(None, "queued") is RunStatus.QUEUED
    with pytest.raises(InvalidRunTransitionError):
        validate_transition(None, "in_progress")


def test_run_state_is_an_immutable_value_object():
    state = RunState.from_v1({"status": "requires_action"})
    assert state.status is RunStatus.WAITING_FOR_APPROVAL
    assert state.can_transition_to("in_progress")
    assert state.transition_to("in_progress") == RunState(RunStatus.IN_PROGRESS)
    with pytest.raises(AttributeError):
        state.status = RunStatus.COMPLETED


def test_terminal_immutability_accepts_compatibility_aliases_when_the_projected_state_is_unchanged():
    validate_terminal_immutability(
        {"status": "completed"},
        {"status": "completed", "updated_at": "2026-08-14T00:00:00Z"},
    )


def test_terminal_immutability_rejects_reopening_a_persisted_terminal_run():
    with pytest.raises(TerminalRunMutationError):
        validate_terminal_immutability({"status": "cancelled"}, {"status": "running"})
