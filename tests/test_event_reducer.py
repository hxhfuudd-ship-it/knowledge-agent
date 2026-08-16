"""Pure v1 RuntimeEvent-to-store-action reduction."""

import pytest

from src.harness.contracts import RuntimeEvent
from src.harness.event_reducer import (
    AddArtifactAction,
    AppendEventAction,
    CompleteRunAction,
    EventReducer,
    FailRunAction,
    IgnoreAction,
    PauseForApprovalsAction,
)


@pytest.mark.parametrize(
    ("runtime_event", "expected"),
    [
        (
            RuntimeEvent("output_text_delta", {"delta": "a"}),
            (AppendEventAction("message.delta", {"delta": "a"}),),
        ),
        (
            RuntimeEvent("skill_selected", {"skill": "doc_qa"}),
            (AppendEventAction("skill.selected", {"skill": "doc_qa"}),),
        ),
        (
            RuntimeEvent("tool_started", {"tool": "calculator"}),
            (AppendEventAction("tool.started", {"tool": "calculator"}),),
        ),
        (
            RuntimeEvent("tool_completed", {"success": True}),
            (AppendEventAction("tool.completed", {"success": True}),),
        ),
        (
            RuntimeEvent("tool_completed", {"success": False}),
            (AppendEventAction("tool.failed", {"success": False}),),
        ),
        (
            RuntimeEvent("run_step", {"label": "模型推理", "status": "completed"}),
            (
                AppendEventAction(
                    "run.step",
                    {"step": {"id": "reasoning", "label": "模型推理", "status": "completed"}},
                ),
            ),
        ),
        (
            RuntimeEvent("artifact", {"kind": "file", "path": "/tmp/result.csv"}),
            (AddArtifactAction({"kind": "file", "path": "/tmp/result.csv"}),),
        ),
        (
            RuntimeEvent("source", {"title": "Source"}),
            (AppendEventAction("source.added", {"title": "Source"}),),
        ),
    ],
)
def test_reducer_preserves_current_v1_event_mappings(runtime_event, expected):
    assert EventReducer().reduce(runtime_event) == expected


def test_reducer_ignores_identity_only_agent_updates():
    actions = EventReducer().reduce(RuntimeEvent("agent_updated", {"agent": "Knowledge Agent"}))

    assert actions == (IgnoreAction("identity_only_agent_update"),)


def test_reducer_projects_real_agent_handoff_to_run_step():
    actions = EventReducer().reduce(
        RuntimeEvent(
            "agent_updated",
            {
                "from": "Researcher",
                "to": "Writer",
                "handoff_index": 2,
            },
        )
    )

    assert actions == (
        AppendEventAction(
            "run.step",
            {
                "step": {
                    "id": "handoff-2",
                    "label": "切换 Agent：Writer",
                    "detail": "Researcher → Writer",
                    "status": "completed",
                    "handoff": True,
                    "from": "Researcher",
                    "to": "Writer",
                }
            },
        ),
    )


def test_reducer_preserves_approval_pause_payload_defaults():
    assert EventReducer().reduce(RuntimeEvent("approvals_required", {})) == (
        PauseForApprovalsAction(items=[], runtime_state={}),
    )


def test_reducer_emits_trace_before_completion():
    result = {"response": "done", "trace": {"duration_ms": 10}, "model": "test"}

    assert EventReducer().reduce(RuntimeEvent("completed", result)) == (
        AppendEventAction("trace.updated", {"duration_ms": 10}),
        CompleteRunAction(response="done", result=result),
    )


def test_reducer_skips_empty_trace_and_preserves_completion_result():
    result = {"response": None, "trace": {}}

    assert EventReducer().reduce(RuntimeEvent("completed", result)) == (
        CompleteRunAction(response="", result=result),
    )


def test_reducer_preserves_failure_default_and_details():
    details = {"category": "timeout"}

    assert EventReducer().reduce(RuntimeEvent("failed", details)) == (
        FailRunAction(message="Agent runtime failed", details=details),
    )


def test_reducer_wraps_unknown_runtime_events_without_mutating_input():
    data = {"runtime_type": "runtime-provided", "value": 1}

    actions = EventReducer().reduce(RuntimeEvent("custom_event", data))

    assert actions == (
        AppendEventAction(
            "runtime_event",
            {"runtime_type": "runtime-provided", "value": 1},
        ),
    )
    assert data == {"runtime_type": "runtime-provided", "value": 1}
