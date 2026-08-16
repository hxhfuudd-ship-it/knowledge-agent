"""Focused contracts for the v3 Turn/Item migration and legacy backfill."""

from __future__ import annotations

import shutil
import sqlite3
from pathlib import Path

import pytest

from src.sessions.migrations import LATEST_SCHEMA_VERSION, MigrationError, run_migrations
from src.sessions.store import SessionStore

from tests.test_migrations import _create_legacy_database


_NOW = "2026-08-14T00:00:00.000Z"


def _prepare_v2_database(path: Path) -> None:
    _create_legacy_database(path)
    with sqlite3.connect(str(path)) as connection:
        connection.row_factory = sqlite3.Row
        # Bring the fixture to v2 without running the canonical migration.
        from src.sessions.migrations import MIGRATIONS

        run_migrations(connection, migrations=MIGRATIONS[:2])
        connection.execute(
            """
            INSERT INTO messages (
                id, thread_id, run_id, role, content, metadata_json, created_at
            ) VALUES ('msg_assistant', 'thr_legacy', 'run_root', 'assistant', 'done', '{}', ?)
            """,
            (_NOW,),
        )
        connection.execute(
            "UPDATE runs SET output_message_id = 'msg_assistant' WHERE id = 'run_root'"
        )
        connection.execute(
            "INSERT INTO events (run_id, type, payload_json, created_at) VALUES (?, ?, ?, ?)",
            ("run_root", "message.delta", '{"delta":"d"}', _NOW),
        )
        connection.execute(
            "INSERT INTO events (run_id, type, payload_json, created_at) VALUES (?, ?, ?, ?)",
            ("run_root", "message.completed", '{"message":{"id":"msg_assistant"}}', _NOW),
        )
        connection.execute(
            "INSERT INTO events (run_id, type, payload_json, created_at) VALUES (?, ?, ?, ?)",
            ("run_root", "tool.started", '{"tool_call_id":"call_1","tool":"python_exec"}', _NOW),
        )
        connection.execute(
            "INSERT INTO events (run_id, type, payload_json, created_at) VALUES (?, ?, ?, ?)",
            ("run_retry", "source.added", '{"id":"src_1","title":"Rules"}', _NOW),
        )
        connection.execute(
            """
            INSERT INTO artifacts (id, run_id, message_id, kind, name, path, metadata_json, created_at)
            VALUES ('art_legacy', 'run_retry', NULL, 'file', 'out.txt', '/tmp/out.txt', '{}', ?)
            """,
            (_NOW,),
        )
        connection.commit()


def _canonical_rows(path: Path) -> dict[str, list[tuple]]:
    with sqlite3.connect(str(path)) as connection:
        return {
            "turns": connection.execute(
                "SELECT id, thread_id, trigger_message_id, status FROM turns ORDER BY id"
            ).fetchall(),
            "items": connection.execute(
                "SELECT id, turn_id, run_id, type, external_id, status FROM items ORDER BY id"
            ).fetchall(),
            "events": connection.execute(
                "SELECT id, run_id, sequence, turn_id, item_id FROM events ORDER BY id"
            ).fetchall(),
        }


def test_v2_backfill_is_deterministic_and_aggregates_items(tmp_path: Path) -> None:
    first = tmp_path / "first.db"
    second = tmp_path / "second.db"
    _prepare_v2_database(first)
    shutil.copy2(first, second)

    SessionStore(str(first)).initialize()
    SessionStore(str(second)).initialize()

    assert _canonical_rows(first) == _canonical_rows(second)
    rows = _canonical_rows(first)
    assert len(rows["turns"]) == 1
    assert {(row[3], row[4]) for row in rows["items"]} >= {
        ("user_message", "msg_legacy"),
        ("agent_message", "msg_assistant"),
        ("tool_call", "call_1"),
        ("approval_request", "apr_legacy"),
        ("source", "src_1"),
        ("artifact", "art_legacy"),
    }
    # A delta followed by completion is one canonical agent message Item.
    assert sum(row[3] == "agent_message" for row in rows["items"]) == 1
    assert all(row[2] >= 1 for row in rows["events"])
    reopened = SessionStore(str(first))
    reopened.initialize()
    assert reopened.migration_result is not None
    assert reopened.migration_result.backup_path is None


@pytest.mark.parametrize("mutation", ["missing_parent", "cycle", "cross_thread", "cross_trigger"])
def test_invalid_retry_graph_rolls_back_v3(tmp_path: Path, mutation: str) -> None:
    database_path = tmp_path / (mutation + ".db")
    _prepare_v2_database(database_path)
    with sqlite3.connect(str(database_path)) as connection:
        if mutation == "missing_parent":
            connection.execute("UPDATE runs SET retry_of_run_id = 'run_missing' WHERE id = 'run_retry'")
        elif mutation == "cycle":
            connection.execute("UPDATE runs SET retry_of_run_id = 'run_retry' WHERE id = 'run_root'")
        elif mutation == "cross_thread":
            connection.execute("UPDATE runs SET thread_id = 'thread_other' WHERE id = 'run_retry'")
        else:
            connection.execute("UPDATE runs SET trigger_message_id = 'msg_other' WHERE id = 'run_retry'")
        connection.commit()

    store = SessionStore(str(database_path))
    with pytest.raises(MigrationError):
        store.initialize()

    with sqlite3.connect(str(database_path)) as connection:
        assert connection.execute("PRAGMA user_version").fetchone()[0] == 2
        assert connection.execute(
            "SELECT COUNT(*) FROM sqlite_master WHERE type = 'table' AND name IN ('turns', 'items')"
        ).fetchone()[0] == 0
        assert connection.execute("SELECT COUNT(*) FROM runs").fetchone()[0] == 2
    assert list(tmp_path.glob("*.pre-migration-v2-to-v%d-*.bak" % LATEST_SCHEMA_VERSION))


def test_migration_adds_canonical_schema_at_latest_version(tmp_path: Path) -> None:
    database_path = tmp_path / "empty.db"
    store = SessionStore(str(database_path))
    store.initialize()
    assert store.migration_result is not None
    assert store.migration_result.to_version == LATEST_SCHEMA_VERSION
    with sqlite3.connect(str(database_path)) as connection:
        assert connection.execute("PRAGMA user_version").fetchone()[0] == LATEST_SCHEMA_VERSION
        assert {row[1] for row in connection.execute("PRAGMA table_info(turns)")} >= {
            "id",
            "thread_id",
            "trigger_message_id",
            "status",
        }
        assert {row[1] for row in connection.execute("PRAGMA table_info(items)")} >= {
            "id",
            "turn_id",
            "run_id",
            "type",
            "external_id",
        }
