"""ExecutionSnapshot persistence contracts for SessionStore."""

from __future__ import annotations

from pathlib import Path

import pytest

from src.sessions.store import InvalidState, SessionStore, StoreNotFound


def _thread_and_message(store: SessionStore) -> tuple[dict, dict]:
    thread = store.create_thread("Snapshot test")
    message = store.create_message(thread["id"], "user", "Analyze this")
    return thread, message


def test_create_run_persists_snapshot_without_changing_v1_run_projection(tmp_path: Path) -> None:
    store = SessionStore(str(tmp_path / "agent.db"))
    thread, message = _thread_and_message(store)
    snapshot = {
        "harness_version": "1",
        "instructions": {"content": "internal instructions"},
        "tools": [{"name": "python_exec", "policy": {"approval": "required"}}],
    }

    run = store.create_run(
        thread["id"],
        message["id"],
        execution_snapshot=snapshot,
        execution_snapshot_hash="sha256:original",
    )

    assert "execution_snapshot" not in run
    assert "execution_snapshot_hash" not in run
    assert "execution_snapshot" not in store.list_runs(thread["id"])[0]
    assert "execution_snapshot_hash" not in store.list_runs(thread["id"])[0]
    assert store.get_execution_snapshot(run["id"]) == {
        "snapshot": snapshot,
        "hash": "sha256:original",
    }

    snapshot["instructions"]["content"] = "mutated after insert"
    assert store.get_execution_snapshot(run["id"])["snapshot"]["instructions"]["content"] == "internal instructions"


def test_retry_creation_can_copy_the_source_snapshot(tmp_path: Path) -> None:
    store = SessionStore(str(tmp_path / "agent.db"))
    thread, message = _thread_and_message(store)
    snapshot = {"provider": "openai", "model": "gpt-test"}
    original = store.create_run(
        thread["id"],
        message["id"],
        execution_snapshot=snapshot,
        execution_snapshot_hash="sha256:same",
    )
    store.cancel_run(original["id"])

    persisted = store.get_execution_snapshot(original["id"])
    retry = store.create_run(
        thread["id"],
        message["id"],
        retry_of_run_id=original["id"],
        attempt=2,
        execution_snapshot=persisted["snapshot"],
        execution_snapshot_hash=persisted["hash"],
    )

    assert retry["retry_of_run_id"] == original["id"]
    assert retry["attempt"] == 2
    assert store.get_execution_snapshot(retry["id"]) == persisted


def test_inline_message_and_snapshot_run_are_atomic(tmp_path: Path) -> None:
    store = SessionStore(str(tmp_path / "agent.db"))
    thread = store.create_thread("Inline snapshot")

    message, run = store.create_message_and_run(
        thread["id"],
        "first prompt",
        execution_snapshot={"model": "fake-model"},
        execution_snapshot_hash="sha256:inline",
    )
    assert message["content"] == "first prompt"
    assert store.get_execution_snapshot(run["id"]) == {
        "snapshot": {"model": "fake-model"},
        "hash": "sha256:inline",
    }

    with pytest.raises(InvalidState, match="active run"):
        store.create_message_and_run(
            thread["id"],
            "must roll back",
            execution_snapshot={"model": "must-not-persist"},
            execution_snapshot_hash="sha256:rollback",
        )

    assert [item["content"] for item in store.list_messages(thread["id"])] == ["first prompt"]
    assert len(store.list_runs(thread["id"])) == 1


def test_get_execution_snapshot_raises_for_unknown_run(tmp_path: Path) -> None:
    store = SessionStore(str(tmp_path / "agent.db"))
    with pytest.raises(StoreNotFound, match="Run not found"):
        store.get_execution_snapshot("run_missing")
