"""Focused live Store contracts for canonical Turns, Items, and sequences."""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from src.harness.event_reducer import AppendEventAction, CompleteRunAction
from src.harness.service import AgentHarness
from src.sessions.store import InvalidState, SessionStore


def _new_store(tmp_path: Path) -> tuple[SessionStore, dict, dict, dict]:
    store = SessionStore(str(tmp_path / "agent.db"))
    thread = store.create_thread("Turn store")
    message, turn, run = store.create_turn_with_message_and_run(thread["id"], "hello")
    return store, thread, message, run


def test_inline_creation_is_atomic_and_keeps_v1_projection(tmp_path: Path) -> None:
    store, thread, message, run = _new_store(tmp_path)
    turn_id = store.get_run_identity(run["id"])["turn_id"]

    assert message["role"] == "user"
    assert store.get_turn(turn_id)["status"] == "queued"
    assert store.list_turn_runs(turn_id)[0]["id"] == run["id"]
    assert [item["type"] for item in store.list_items(turn_id=turn_id)] == ["user_message"]
    assert set(store.list_events(run["id"])[0]) == {"id", "run_id", "type", "payload", "created_at"}
    assert "turn_id" not in store.get_run(run["id"])

    with pytest.raises(InvalidState, match="active run"):
        store.create_message_and_run(thread["id"], "busy")
    assert [item["content"] for item in store.list_messages(thread["id"])] == ["hello"]
    assert len(store.list_turns(thread["id"])) == 1


def test_retry_reuses_turn_and_allocates_canonical_attempt_ordinal(tmp_path: Path) -> None:
    store, thread, message, run = _new_store(tmp_path)
    store.begin_run(run["id"])
    store.fail_run(run["id"], "first failed")
    retry = store.create_run(
        thread["id"],
        message["id"],
        retry_of_run_id=run["id"],
        attempt=99,
    )
    identity = store.get_run_identity(retry["id"])

    assert identity["turn_id"] == store.get_run_identity(run["id"])["turn_id"]
    assert identity["attempt_ordinal"] == 2
    assert identity["legacy_attempt"] == 99
    assert [item["attempt_ordinal"] for item in (
        store.get_run_identity(run["id"]),
        store.get_run_identity(retry["id"]),
    )] == [1, 2]
    assert store.get_turn(identity["turn_id"])["status"] == "queued"


def test_approval_resume_increments_resume_count_not_attempt_ordinal(tmp_path: Path) -> None:
    store, _thread, _message, run = _new_store(tmp_path)
    store.begin_run(run["id"])
    approval = store.pause_for_approval(
        run["id"],
        {"tool_call_id": "call_1", "tool": "python_exec", "input": {"code": "1"}},
    )
    store.decide_approval(approval["id"], "rejected", "no", remember=False)
    identity = store.get_run_identity(run["id"])

    assert identity["attempt_ordinal"] == 1
    assert identity["resume_count"] == 1
    assert identity["legacy_attempt"] == 2
    assert store.get_turn(identity["turn_id"])["status"] == "queued"


def test_live_events_project_items_and_per_run_sequence(tmp_path: Path) -> None:
    store, _thread, _message, run = _new_store(tmp_path)
    store.begin_run(run["id"])
    store.append_event(run["id"], "message.delta", {"delta": "a"})
    store.append_event(run["id"], "message.delta", {"delta": "b"})
    store.append_event(run["id"], "tool.started", {"tool_call_id": "call_1", "tool": "sql_query"})
    store.append_event(
        run["id"],
        "tool.completed",
        {"tool_call_id": "call_1", "tool": "sql_query", "success": True},
    )
    records = store.list_event_records(run["id"])
    items = store.list_items(run_id=run["id"])

    assert [item["sequence"] for item in records] == list(range(1, len(records) + 1))
    assert sum(item["type"] == "agent_message" for item in items) == 1
    tool_items = [item for item in items if item["type"] == "tool_call"]
    assert len(tool_items) == 1
    assert tool_items[0]["external_id"] == "call_1"
    assert tool_items[0]["status"] == "completed"
    assert records[2]["item_id"] == records[3]["item_id"]


def test_new_event_writes_have_one_canonical_row_and_global_cursor_replay(tmp_path: Path) -> None:
    store, _thread, _message, run = _new_store(tmp_path)
    store.begin_run(run["id"])
    store.append_event(run["id"], "tool.started", {"tool_call_id": "call_1", "tool": "sql_query"})

    with sqlite3.connect(store.database_path) as connection:
        raw = connection.execute(
            "SELECT type, schema_version, sequence FROM events WHERE run_id = ? ORDER BY id",
            (run["id"],),
        ).fetchall()

    assert [row[0] for row in raw] == ["run/created", "run/status", "item/started"]
    assert all(row[1] == 2 for row in raw)
    assert [row[2] for row in raw] == [1, 2, 3]
    assert [event["id"] for event in store.list_event_records(run["id"], after_id=2)] == [3]
    # The v1 reader is a pure projection of that same canonical row.
    assert store.list_events(run["id"], after_id=2)[0]["type"] == "tool.started"


def test_terminal_projection_creates_agent_item_and_turn_status(tmp_path: Path) -> None:
    store, _thread, _message, run = _new_store(tmp_path)
    store.begin_run(run["id"])
    store.cancel_run(run["id"])
    turn_id = store.get_run_identity(run["id"])["turn_id"]
    items = store.list_items(turn_id=turn_id)

    assert store.get_turn(turn_id)["status"] == "cancelled"
    assert any(item["type"] == "agent_message" for item in items)


def test_canonical_replay_paginates_beyond_five_thousand_events(tmp_path: Path) -> None:
    store, _thread, _message, run = _new_store(tmp_path)
    turn_id = store.get_run_identity(run["id"])["turn_id"]
    with sqlite3.connect(store.database_path) as connection:
        connection.executemany(
            """
            INSERT INTO events (
                run_id, type, payload_json, created_at, schema_version,
                sequence, turn_id
            ) VALUES (?, 'runtime/compatibilityEvent', ?, ?, 2, ?, ?)
            """,
            [
                (
                    run["id"],
                    '{"compatibility_type":"runtime_event","compatibility_payload":{"n":%d}}' % index,
                    "2026-08-14T00:00:00.000Z",
                    index + 2,
                    turn_id,
                )
                for index in range(5_001)
            ],
        )

    first = store.list_event_records(run["id"], after_id=0, limit=5_000)
    second = store.list_event_records(run["id"], after_id=first[-1]["id"], limit=5_000)
    assert len(first) == 5_000
    assert len(second) == 2  # the durable run.created row plus the final page
    assert first[-1]["sequence"] == 5_000
    assert second[-1]["sequence"] == 5_002
    assert first[-1]["id"] < second[0]["id"]


def test_run_bundle_projects_complete_event_history_beyond_first_page(tmp_path: Path) -> None:
    store, _thread, _message, run = _new_store(tmp_path)
    turn_id = store.get_run_identity(run["id"])["turn_id"]
    # Seed a long compatibility stream directly to keep this regression test
    # fast; the final domain events are written through the canonical Store
    # path and must still appear in the v1 bundle projection.
    with sqlite3.connect(store.database_path) as connection:
        connection.executemany(
            """
            INSERT INTO events (
                run_id, type, payload_json, created_at, schema_version,
                sequence, turn_id
            ) VALUES (?, 'runtime/compatibilityEvent', ?, ?, 2, ?, ?)
            """,
            [
                (
                    run["id"],
                    '{"compatibility_type":"runtime_event","compatibility_payload":{"n":%d}}' % index,
                    "2026-08-14T00:00:00.000Z",
                    index + 2,
                    turn_id,
                )
                for index in range(5_001)
            ],
        )

    store.append_event(
        run["id"],
        "tool.completed",
        {"tool_call_id": "late-tool", "tool": "sql_query", "success": True},
    )
    store.append_event(
        run["id"],
        "source.added",
        {"id": "late-source", "citation": "rules.md#late"},
    )

    bundle = store.get_run_bundle(run["id"])
    assert any(item.get("tool_call_id") == "late-tool" for item in bundle["tool_calls"])
    assert any(item.get("id") == "late-source" for item in bundle["sources"])


def test_store_transition_uses_canonical_cas_and_terminal_runs_cannot_reopen(tmp_path: Path) -> None:
    store, _thread, _message, run = _new_store(tmp_path)

    started = store.transition_run(run["id"], "in_progress", expected="queued")
    assert started["status"] == "running"
    completed = store.transition_run(run["id"], "completed", expected="in_progress")
    assert completed["status"] == "completed"

    with pytest.raises(InvalidState, match="precondition|immutable|finished"):
        store.transition_run(run["id"], "failed", expected="completed")


def test_reducer_action_batch_is_atomic_for_trace_and_terminal_item(tmp_path: Path) -> None:
    store, _thread, _message, run = _new_store(tmp_path)
    store.begin_run(run["id"])

    terminal = store.apply_reducer_actions(
        run["id"],
        (
            AppendEventAction("trace.updated", {"trace_id": "trace_1"}),
            CompleteRunAction(response="done", result={"response": "done"}),
        ),
        identity={"harness_version": "test"},
    )
    assert terminal is True
    assert store.get_run(run["id"])["status"] == "completed"
    assert [event["type"] for event in store.list_events(run["id"])[-3:]] == [
        "trace.updated",
        "message.completed",
        "run.completed",
    ]

    store2, _thread2, _message2, run2 = _new_store(tmp_path / "rollback")
    store2.begin_run(run2["id"])
    with pytest.raises(TypeError, match="Unsupported reducer action"):
        store2.apply_reducer_actions(
            run2["id"],
            (AppendEventAction("trace.updated", {"trace_id": "should-rollback"}), object()),
        )
    assert store2.get_run(run2["id"])["status"] == "running"
    assert not any(event["type"] == "trace.updated" for event in store2.list_events(run2["id"]))


def test_effect_unknown_recovery_is_not_automatically_retryable(tmp_path: Path) -> None:
    store, _thread, _message, run = _new_store(tmp_path)
    store.begin_run(run["id"])
    recovered = store.fail_run(
        run["id"],
        "外部效果未知",
        {"category": "effect_unknown"},
    )
    assert recovered["status"] == "failed"  # v1 compatibility projection

    harness = AgentHarness(store, executor=None)
    try:
        with pytest.raises(InvalidState, match="reconciliation"):
            harness.retry(run["id"])
    finally:
        harness.shutdown()
