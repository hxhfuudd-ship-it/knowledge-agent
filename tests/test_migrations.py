"""SQLite migration, backup, and rollback contract tests."""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from src.sessions.migrations import (
    LATEST_SCHEMA_VERSION,
    MIGRATIONS,
    Migration,
    MigrationError,
    restore_backup_smoke_test,
    run_migrations,
)
from src.sessions.store import SessionStore


_NOW = "2026-08-14T00:00:00.000Z"


def _create_legacy_database(database_path: Path) -> None:
    with sqlite3.connect(str(database_path)) as connection:
        statements = (
            """
            CREATE TABLE threads (
                id TEXT PRIMARY KEY,
                title TEXT NOT NULL,
                archived INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """,
            """
            CREATE TABLE messages (
                id TEXT PRIMARY KEY,
                thread_id TEXT NOT NULL REFERENCES threads(id) ON DELETE CASCADE,
                run_id TEXT,
                role TEXT NOT NULL,
                content TEXT NOT NULL,
                metadata_json TEXT NOT NULL DEFAULT '{}',
                created_at TEXT NOT NULL
            )
            """,
            """
            CREATE TABLE runs (
                id TEXT PRIMARY KEY,
                thread_id TEXT NOT NULL REFERENCES threads(id) ON DELETE CASCADE,
                trigger_message_id TEXT NOT NULL REFERENCES messages(id) ON DELETE CASCADE,
                retry_of_run_id TEXT REFERENCES runs(id) ON DELETE SET NULL,
                output_message_id TEXT REFERENCES messages(id) ON DELETE SET NULL,
                status TEXT NOT NULL,
                attempt INTEGER NOT NULL DEFAULT 1,
                cancel_requested INTEGER NOT NULL DEFAULT 0,
                error TEXT,
                result_json TEXT NOT NULL DEFAULT '{}',
                created_at TEXT NOT NULL,
                started_at TEXT,
                completed_at TEXT,
                updated_at TEXT NOT NULL
            )
            """,
            """
            CREATE TABLE events (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                run_id TEXT NOT NULL REFERENCES runs(id) ON DELETE CASCADE,
                type TEXT NOT NULL,
                payload_json TEXT NOT NULL DEFAULT '{}',
                created_at TEXT NOT NULL
            )
            """,
            """
            CREATE TABLE approvals (
                id TEXT PRIMARY KEY,
                run_id TEXT NOT NULL REFERENCES runs(id) ON DELETE CASCADE,
                tool_call_id TEXT NOT NULL,
                tool_name TEXT NOT NULL,
                input_json TEXT NOT NULL DEFAULT '{}',
                status TEXT NOT NULL,
                decision_note TEXT,
                created_at TEXT NOT NULL,
                decided_at TEXT,
                UNIQUE(run_id, tool_call_id)
            )
            """,
        )
        for statement in statements:
            connection.execute(statement)
        connection.execute(
            "INSERT INTO threads VALUES (?, ?, 0, ?, ?)",
            ("thr_legacy", "Legacy thread", _NOW, _NOW),
        )
        connection.execute(
            "INSERT INTO messages VALUES (?, ?, NULL, 'user', ?, '{}', ?)",
            ("msg_legacy", "thr_legacy", "legacy prompt", _NOW),
        )
        connection.execute(
            """
            INSERT INTO runs (
                id, thread_id, trigger_message_id, retry_of_run_id, output_message_id,
                status, attempt, cancel_requested, error, result_json,
                created_at, started_at, completed_at, updated_at
            ) VALUES (?, ?, ?, NULL, NULL, 'completed', 1, 0, NULL, '{}', ?, ?, ?, ?)
            """,
            ("run_root", "thr_legacy", "msg_legacy", _NOW, _NOW, _NOW, _NOW),
        )
        connection.execute(
            """
            INSERT INTO runs (
                id, thread_id, trigger_message_id, retry_of_run_id, output_message_id,
                status, attempt, cancel_requested, error, result_json,
                created_at, started_at, completed_at, updated_at
            ) VALUES (?, ?, ?, ?, NULL, 'requires_action', 2, 0, NULL, '{}', ?, ?, NULL, ?)
            """,
            ("run_retry", "thr_legacy", "msg_legacy", "run_root", _NOW, _NOW, _NOW),
        )
        connection.execute(
            "INSERT INTO events (run_id, type, payload_json, created_at) VALUES (?, ?, ?, ?)",
            ("run_retry", "approval.required", '{"tool":"python_exec"}', _NOW),
        )
        connection.execute(
            """
            INSERT INTO approvals (
                id, run_id, tool_call_id, tool_name, input_json,
                status, decision_note, created_at, decided_at
            ) VALUES (?, ?, ?, ?, '{}', 'pending', NULL, ?, NULL)
            """,
            ("apr_legacy", "run_retry", "call_legacy", "python_exec", _NOW),
        )


def _columns(database_path: Path, table: str) -> set[str]:
    with sqlite3.connect(str(database_path)) as connection:
        return {str(row[1]) for row in connection.execute("PRAGMA table_info(%s)" % table)}


def test_existing_database_is_backed_up_and_migrated_idempotently(tmp_path: Path) -> None:
    database_path = tmp_path / "agent.db"
    _create_legacy_database(database_path)

    store = SessionStore(str(database_path))
    store.initialize()

    assert store.migration_result is not None
    assert store.migration_result.from_version == 0
    assert store.migration_result.to_version == LATEST_SCHEMA_VERSION
    backup_path = store.migration_result.backup_path
    assert backup_path is not None and backup_path.is_file()
    restore_backup_smoke_test(backup_path)

    with sqlite3.connect(str(database_path)) as connection:
        assert connection.execute("PRAGMA user_version").fetchone()[0] == LATEST_SCHEMA_VERSION
        snapshot_row = connection.execute(
            "SELECT execution_snapshot_json, execution_snapshot_hash FROM runs WHERE id = 'run_retry'"
        ).fetchone()
        assert snapshot_row == ("{}", "")
        assert connection.execute("SELECT schema_version FROM events").fetchone()[0] == 1

    assert {"execution_snapshot_json", "execution_snapshot_hash"} <= _columns(database_path, "runs")
    assert "schema_version" in _columns(database_path, "events")
    assert "execution_snapshot_json" not in _columns(backup_path, "runs")
    assert store.get_execution_snapshot("run_retry") == {"snapshot": {}, "hash": ""}
    assert set(store.list_events("run_retry")[0]) == {"id", "run_id", "type", "payload", "created_at"}
    assert store.list_approvals("run_retry")[0]["risk_level"] == "high"

    backups_before = set(tmp_path.glob("agent.db.pre-migration-*.bak"))
    reopened = SessionStore(str(database_path))
    reopened.initialize()
    assert reopened.migration_result is not None
    assert reopened.migration_result.from_version == LATEST_SCHEMA_VERSION
    assert reopened.migration_result.to_version == LATEST_SCHEMA_VERSION
    assert reopened.migration_result.backup_path is None
    assert set(tmp_path.glob("agent.db.pre-migration-*.bak")) == backups_before


def test_failed_migration_rolls_back_and_leaves_original_usable(tmp_path: Path) -> None:
    database_path = tmp_path / "agent.db"
    _create_legacy_database(database_path)

    def fail_after_schema_change(connection: sqlite3.Connection) -> None:
        connection.execute("ALTER TABLE runs ADD COLUMN should_rollback TEXT")
        raise RuntimeError("forced failure")

    failing_migrations = (
        MIGRATIONS[0],
        Migration(2, "forced_failure", fail_after_schema_change),
    )
    with sqlite3.connect(str(database_path)) as connection:
        with pytest.raises(MigrationError, match="forced failure.*Verified backup"):
            run_migrations(
                connection,
                database_path=database_path,
                existing_file=True,
                migrations=failing_migrations,
            )

        assert connection.execute("PRAGMA user_version").fetchone()[0] == 0
        assert connection.execute("SELECT title FROM threads WHERE id = 'thr_legacy'").fetchone()[0] == "Legacy thread"

    run_columns = _columns(database_path, "runs")
    assert "runtime_state_json" not in run_columns
    assert "should_rollback" not in run_columns
    backups = list(tmp_path.glob("agent.db.pre-migration-v0-to-v2-*.bak"))
    assert len(backups) == 1
    restore_backup_smoke_test(backups[0])


def test_newer_database_version_is_rejected_without_mutation(tmp_path: Path) -> None:
    database_path = tmp_path / "agent.db"
    _create_legacy_database(database_path)
    with sqlite3.connect(str(database_path)) as connection:
        connection.execute("PRAGMA user_version = 99")

    store = SessionStore(str(database_path))
    with pytest.raises(MigrationError, match="newer than this application supports"):
        store.initialize()

    with sqlite3.connect(str(database_path)) as connection:
        assert connection.execute("PRAGMA user_version").fetchone()[0] == 99
        assert connection.execute("SELECT COUNT(*) FROM runs").fetchone()[0] == 2
    assert not list(tmp_path.glob("*.bak"))


def test_corrupt_database_surfaces_a_clear_migration_error(tmp_path: Path) -> None:
    database_path = tmp_path / "agent.db"
    database_path.write_bytes(b"not a sqlite database")

    store = SessionStore(str(database_path))
    with pytest.raises(MigrationError, match="SQLite"):
        store.initialize()

    assert database_path.read_bytes() == b"not a sqlite database"


def test_existing_tool_intent_without_item_id_is_backfilled_on_reopen(tmp_path: Path) -> None:
    database_path = tmp_path / "agent.db"
    store = SessionStore(str(database_path))
    thread = store.create_thread("Tool backfill")
    _message, turn, run = store.create_turn_with_message_and_run(thread["id"], "backfill")
    store.begin_run(run["id"])
    intent = store.create_tool_intent(
        run_id=run["id"],
        turn_id=turn["id"],
        tool_call_id="legacy_call",
        tool_name="write_file",
        arguments={"path": "out.txt"},
        capability_hash="snapshot",
        replay_policy="never",
    )
    old_item_id = intent["item_id"]
    with sqlite3.connect(str(database_path)) as connection:
        connection.execute("UPDATE tool_intents SET item_id = NULL WHERE id = ?", (intent["id"],))
        connection.execute("DELETE FROM items WHERE id = ?", (old_item_id,))

    reopened = SessionStore(str(database_path))
    reopened.initialize()
    recovered = reopened.get_tool_intent(intent["id"])
    assert recovered["item_id"]
    item = reopened.get_item(recovered["item_id"])
    assert item["external_id"] == "legacy_call"
    assert item["payload"]["input"] == {"path": "out.txt"}
    assert item["payload"]["capability_hash"] == "snapshot"


def test_legacy_attempt_keys_are_rebuilt_as_stable_logical_keys(tmp_path: Path) -> None:
    database_path = tmp_path / "agent.db"
    store = SessionStore(str(database_path))
    thread = store.create_thread("Logical key migration")
    message, turn, run = store.create_turn_with_message_and_run(thread["id"], "retry me")
    store.begin_run(run["id"])
    first = store.create_tool_intent(
        run_id=run["id"],
        turn_id=turn["id"],
        tool_call_id="provider_call_1",
        tool_name="write_file",
        arguments={"path": "out.txt", "content": "hello"},
        replay_policy="safe",
    )
    store.fail_run(run["id"], "transient failure")
    retry = store.create_run(
        thread["id"],
        message["id"],
        retry_of_run_id=run["id"],
        attempt=2,
    )
    store.begin_run(retry["id"])
    second = store.create_tool_intent(
        run_id=retry["id"],
        turn_id=turn["id"],
        tool_call_id="provider_call_2",
        tool_name="write_file",
        arguments={"path": "out.txt", "content": "hello"},
        replay_policy="safe",
    )

    # Simulate a database opened once by the old compatibility migration,
    # where the new column contained the per-Attempt key.
    with sqlite3.connect(str(database_path)) as connection:
        connection.execute(
            "UPDATE tool_intents SET logical_idempotency_key = idempotency_key WHERE id IN (?, ?)",
            (first["id"], second["id"]),
        )

    reopened = SessionStore(str(database_path))
    reopened.initialize()
    migrated_first = reopened.get_tool_intent(first["id"])
    migrated_second = reopened.get_tool_intent(second["id"])
    assert migrated_first["logical_idempotency_key"] == migrated_second["logical_idempotency_key"]
    assert migrated_first["logical_idempotency_key"].startswith("tool-logical:")
    assert migrated_first["logical_idempotency_key"] != migrated_first["idempotency_key"]
