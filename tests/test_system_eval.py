"""System benchmarks must exercise durable behavior through AgentHarness."""

from __future__ import annotations

from src.evals.system import (
    SystemBenchmarkCase,
    SystemBenchmarkRunner,
    SystemExpectation,
    load_cases,
)
from src.harness.service import EVENT_SCHEMA_VERSION, HARNESS_VERSION


def _completed_script(response: str = "done", *, trace: dict | None = None) -> dict:
    return {
        "phases": [
            {
                "events": [
                    {
                        "type": "completed",
                        "data": {
                            "response": response,
                            "model": "scripted-runtime",
                            "trace": trace or {},
                        },
                    }
                ]
            }
        ]
    }


def test_completed_case_collects_durable_events_and_available_identity(tmp_path):
    case = SystemBenchmarkCase(
        case_id="completed-identity",
        input="finish",
        script=_completed_script(
            "finished",
            trace={
                "trace_id": "trace_system",
            },
        ),
        expectation=SystemExpectation(
            terminal_state="completed",
            required_events=("run.created", "run.status", "trace.updated", "message.completed", "run.completed"),
            response_contains=("finished",),
            required_identity=("trace_id", "harness_version", "event_schema_version", "snapshot_hash"),
        ),
    )

    result = SystemBenchmarkRunner(workspace_parent=tmp_path).run_case(case)

    assert result.status == "passed"
    assert result.observation.terminal_state == "completed"
    assert result.observation.response == "finished"
    assert [event["type"] for event in result.observation.events] == [
        "run.created",
        "run.status",
        "trace.updated",
        "message.completed",
        "run.completed",
    ]
    assert result.observation.runtime_calls[0]["prompt"] == "finish"
    assert result.observation.runtime_calls[0]["execution_snapshot"]
    assert result.observation.runtime_calls[0]["execution_snapshot_hash"]
    assert result.observation.trace_id == "trace_system"
    assert result.observation.harness_version == HARNESS_VERSION
    assert result.observation.event_schema_version == EVENT_SCHEMA_VERSION
    assert result.observation.snapshot_hash == result.observation.runtime_calls[0]["execution_snapshot_hash"]
    assert len(result.observation.snapshot_hash) == 64
    assert list(tmp_path.iterdir()) == []


def test_unexpected_runtime_failure_is_an_execution_error():
    case = SystemBenchmarkCase(
        case_id="unexpected-runtime-failure",
        input="fail",
        script={"phases": [{"raise": "deterministic failure"}]},
        expectation=SystemExpectation(
            terminal_state="completed",
            required_events=("run.failed",),
        ),
    )

    result = SystemBenchmarkRunner().run_case(case)

    assert result.status == "execution_error"
    assert result.observation.terminal_state == "failed"
    assert result.runner_error == ""
    assert "run.failed" in [event["type"] for event in result.observation.events]


def test_completed_case_separates_quality_failure_from_missing_evidence():
    quality_case = SystemBenchmarkCase(
        case_id="quality-failure",
        input="answer",
        script=_completed_script("actual answer", trace={"trace_id": "trace_quality"}),
        expectation=SystemExpectation(response_contains=("expected answer",)),
    )
    evidence_case = SystemBenchmarkCase(
        case_id="missing-evidence",
        input="answer",
        script=_completed_script("answer"),
        expectation=SystemExpectation(required_identity=("trace_id",)),
    )

    quality_result = SystemBenchmarkRunner().run_case(quality_case)
    evidence_result = SystemBenchmarkRunner().run_case(evidence_case)

    assert quality_result.status == "quality_failure"
    assert quality_result.failures == ["response_contains"]
    assert evidence_result.status == "not_evaluable"
    assert evidence_result.missing_evidence == ["trace_id"]


def test_approval_pause_resume_keeps_one_run_and_persists_decision():
    case = next(case for case in load_cases() if case.case_id == "approval-pause-resume")

    result = SystemBenchmarkRunner().run_case(case)

    assert result.status == "passed"
    assert result.observation.recovery["paused_state"] == "requires_action"
    assert result.observation.recovery["same_run"] is True
    assert result.observation.recovery["paused_run_id"] == result.observation.run_id
    assert result.observation.recovery["resumed_run_id"] == result.observation.run_id
    assert [approval["status"] for approval in result.observation.approval_pause] == ["pending"]
    assert [approval["status"] for approval in result.observation.approvals] == ["approved"]
    assert len(result.observation.runtime_calls) == 2
    assert result.observation.runtime_calls[0]["execution_snapshot_hash"]
    assert result.observation.runtime_calls[1]["execution_snapshot_hash"] == (
        result.observation.runtime_calls[0]["execution_snapshot_hash"]
    )
    assert result.observation.runtime_calls[1]["resume_state"] == {"checkpoint": "scripted-checkpoint"}
    assert result.observation.runtime_calls[1]["approval_decisions"]["call_approval"]["status"] == "approved"
    event_types = [event["type"] for event in result.observation.events]
    assert event_types.index("approval.required") < event_types.index("approval.resolved") < event_types.index("run.completed")


def test_queued_cancellation_is_terminal_without_invoking_runtime():
    case = next(case for case in load_cases() if case.case_id == "queued-cancellation")

    result = SystemBenchmarkRunner().run_case(case)

    assert result.status == "passed"
    assert result.observation.terminal_state == "cancelled"
    assert result.observation.runtime_calls == []
    assert result.observation.recovery["cancelled_run_id"] == result.observation.run_id
    assert [event["type"] for event in result.observation.events] == ["run.created", "run.cancelled"]


def test_queued_restart_dispatches_the_same_durable_run():
    case = next(case for case in load_cases() if case.case_id == "queued-restart")

    result = SystemBenchmarkRunner().run_case(case)

    assert result.status == "passed"
    assert result.observation.recovery["recovered_run_ids"] == [result.observation.run_id]
    assert result.observation.recovery["same_run"] is True
    assert len(result.observation.runtime_calls) == 1
    assert result.observation.runtime_calls[0]["thread_id"] == result.observation.thread_id
    assert result.observation.runtime_calls[0]["execution_snapshot_hash"]
    assert result.observation.events[0]["id"] == 1


def test_orphaned_running_recovery_fails_closed_without_runtime_replay():
    case = next(case for case in load_cases() if case.case_id == "orphaned-running-recovery")

    result = SystemBenchmarkRunner().run_case(case)

    assert result.status == "passed"
    assert result.observation.terminal_state == "failed"
    assert result.observation.runtime_calls == []
    assert result.observation.recovery["orphaned_state"] == "running"
    assert result.observation.recovery["recovered_run_ids"] == []
    assert result.observation.recovery["recovered_after_restart"] is True
    assert [event["type"] for event in result.observation.events] == [
        "run.created",
        "run.status",
        "run.failed",
    ]


def test_runtime_capability_mismatch_is_persisted_as_structured_failure():
    case = next(case for case in load_cases() if case.case_id == "capability-mismatch")

    result = SystemBenchmarkRunner().run_case(case)

    assert result.status == "passed"
    assert result.observation.terminal_state == "failed"
    assert result.observation.error_category == "capability_mismatch"
    assert result.observation.runtime_calls[0]["execution_snapshot_hash"]
    assert result.observation.mismatches == [
        {
            "capability_type": "tool",
            "capability_name": "python_exec",
            "component": "implementation",
            "expected": "frozen-fingerprint",
            "actual": "changed-fingerprint",
        }
    ]


def test_snapshot_hash_mismatch_fails_closed_before_runtime_replay():
    case = next(case for case in load_cases() if case.case_id == "snapshot-mismatch")

    result = SystemBenchmarkRunner().run_case(case)

    assert result.status == "passed"
    assert result.observation.terminal_state == "failed"
    assert result.observation.error_category == "capability_mismatch"
    assert result.observation.runtime_calls == []
    assert result.observation.mismatches[0]["capability_type"] == "snapshot"
    assert result.observation.mismatches[0]["component"] == "hash"


def test_default_offline_system_suite_covers_each_lifecycle_case():
    cases = load_cases()

    results = SystemBenchmarkRunner().run_cases(cases)

    assert {case.scenario for case in cases} == {
        "run",
        "approval_resume",
        "cancel_queued",
        "queued_restart",
        "orphaned_running_recovery",
        "snapshot_mismatch",
    }
    assert results["total"] == 8
    assert results["passed"] == 8
    assert results["quality_failure"] == 0
    assert results["execution_error"] == 0
    assert results["not_evaluable"] == 0
