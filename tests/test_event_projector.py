from src.harness.event_projector import (
    CANONICAL_EVENT_SCHEMA_VERSION,
    CanonicalEvent,
    canonicalize_legacy_event,
    project_v1_event,
)


def _event(event_type: str, payload: dict, *, item_id: str | None = None) -> CanonicalEvent:
    return CanonicalEvent(
        id=41,
        sequence=3,
        schema_version=CANONICAL_EVENT_SCHEMA_VERSION,
        type=event_type,
        thread_id="thr_1",
        turn_id="turn_1",
        run_id="run_1",
        item_id=item_id,
        created_at="2026-08-14T00:00:00.000Z",
        payload=payload,
    )


def test_tool_event_is_persisted_canonically_and_projects_to_exact_v1_shape():
    original = {"tool_call_id": "call_1", "tool": "python_exec", "input": {"code": "1+1"}}
    event_type, payload = canonicalize_legacy_event("tool.started", original)

    assert event_type == "item/started"
    assert payload == {**original, "item_type": "tool_call", "status": "in_progress"}
    assert project_v1_event(_event(event_type, payload, item_id="item_1")) == {
        "id": 41,
        "run_id": "run_1",
        "type": "tool.started",
        "payload": original,
        "created_at": "2026-08-14T00:00:00.000Z",
    }


def test_typed_item_completion_projects_by_item_type():
    canonical = _event(
        "item/completed",
        {
            "item_type": "agent_message",
            "status": "completed",
            "message": {"id": "msg_1", "content": "done"},
        },
        item_id="item_1",
    )

    assert project_v1_event(canonical)["type"] == "message.completed"
    assert project_v1_event(canonical)["payload"] == {
        "message": {"id": "msg_1", "content": "done"}
    }


def test_compatibility_event_keeps_unknown_runtime_payload_observable():
    original = {"runtime_type": "provider.experimental", "value": 3}
    event_type, payload = canonicalize_legacy_event("runtime_event", original)

    assert event_type == "runtime/compatibilityEvent"
    assert project_v1_event(_event(event_type, payload)) == {
        "id": 41,
        "run_id": "run_1",
        "type": "runtime_event",
        "payload": original,
        "created_at": "2026-08-14T00:00:00.000Z",
    }


def test_run_step_remains_a_v1_run_step_without_a_second_persisted_event():
    original = {"step": {"id": "handoff-1", "status": "completed"}}
    event_type, payload = canonicalize_legacy_event("run.step", original)

    assert event_type == "runtime/compatibilityEvent"
    assert project_v1_event(_event(event_type, payload))["type"] == "run.step"
    assert project_v1_event(_event(event_type, payload))["payload"] == original
