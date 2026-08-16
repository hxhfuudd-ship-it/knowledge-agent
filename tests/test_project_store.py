"""Folder-backed Project persistence and Run-binding tests."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

import pytest

from src.projects import ProjectDataEngine, canonicalize_project_root
from src.sessions.migrations import LATEST_SCHEMA_VERSION, MIGRATIONS, run_migrations
from src.sessions.store import InvalidState, SessionStore


def _open_project(store: SessionStore, root: Path, fingerprint: str = "root-a") -> dict:
    return store.open_project(
        root_path=str(root.resolve()),
        root_path_key=str(root.resolve()),
        root_fingerprint=fingerprint,
        display_name=root.name,
        folder_name=root.name,
    )


def _ready_revision(store: SessionStore, project_id: str, name: str, rows: int) -> dict:
    revision = store.create_project_revision(project_id)
    return store.finish_project_revision(
        revision["id"],
        status="ready",
        source_fingerprint="source-%s" % name,
        revision_hash="a" * 64,
        catalog_hash=(name * 64)[:64],
        database_path="projects/%s/revisions/%s/data.duckdb" % (project_id, revision["id"]),
        catalog={
            "files": [
                {
                    "relative_path": "%s.csv" % name,
                    "format": "csv",
                    "size_bytes": 12,
                    "modified_ns": 1,
                    "content_hash": ("f" * 64),
                    "import_status": "imported",
                    "table_name": name,
                }
            ],
            "tables": [
                {
                    "name": name,
                    "relative_path": "%s.csv" % name,
                    "row_count": rows,
                    "columns": [
                        {
                            "name": "id",
                            "source_name": "id",
                            "data_type": "BIGINT",
                            "nullable": False,
                        }
                    ],
                }
            ],
            "relationships": [],
            "warnings": [],
        },
    )


def test_open_project_is_idempotent_and_project_thread_is_immutable(tmp_path: Path) -> None:
    root = tmp_path / "olist"
    root.mkdir()
    store = SessionStore(str(tmp_path / "agent.db"))

    first = _open_project(store, root)
    reopened = _open_project(store, root)

    assert reopened["id"] == first["id"]
    assert reopened["archived"] is False
    thread = store.create_thread("分析订单", project_id=first["id"])
    assert thread["project_id"] == first["id"]
    assert store.get_thread(thread["id"])["project_id"] == first["id"]

    with sqlite3.connect(store.database_path) as connection:
        with pytest.raises(sqlite3.IntegrityError, match="immutable"):
            connection.execute("UPDATE threads SET project_id = NULL WHERE id = ?", (thread["id"],))


def test_project_runs_freeze_revision_and_retry_keeps_original(tmp_path: Path) -> None:
    root = tmp_path / "olist"
    root.mkdir()
    store = SessionStore(str(tmp_path / "agent.db"))
    project = _open_project(store, root)
    revision_one = _ready_revision(store, project["id"], "orders", 2)
    thread = store.create_thread("分析订单", project_id=project["id"])

    message, _turn, first_run = store.create_turn_with_message_and_run(thread["id"], "统计订单")
    assert first_run["project_id"] == project["id"]
    assert first_run["project_revision_id"] == revision_one["id"]
    store.begin_run(first_run["id"])
    store.fail_run(first_run["id"], "retry fixture")

    revision_two = _ready_revision(store, project["id"], "order_items", 3)
    retry = store.create_run(
        thread["id"],
        message["id"],
        retry_of_run_id=first_run["id"],
        attempt=2,
    )
    assert retry["project_revision_id"] == revision_one["id"]

    store.cancel_run(retry["id"])
    _message, _turn, next_run = store.create_turn_with_message_and_run(thread["id"], "查询明细")
    assert next_run["project_revision_id"] == revision_two["id"]


def test_catalog_projection_and_archive_never_touch_source_folder(tmp_path: Path) -> None:
    root = tmp_path / "olist"
    root.mkdir()
    source = root / "orders.csv"
    source.write_text("id\n1\n", encoding="utf-8")
    store = SessionStore(str(tmp_path / "agent.db"))
    project = _open_project(store, root)
    revision = _ready_revision(store, project["id"], "orders", 1)

    catalog = store.get_project_catalog(project["id"])
    assert catalog["revision"]["id"] == revision["id"]
    assert catalog["tables"][0]["name"] == "orders"
    assert catalog["tables"][0]["columns"][0]["data_type"] == "BIGINT"

    archived = store.update_project(project["id"], archived=True)
    assert archived["archived"] is True
    assert source.read_text(encoding="utf-8") == "id\n1\n"


def test_archive_is_rejected_while_project_has_active_run(tmp_path: Path) -> None:
    root = tmp_path / "olist"
    root.mkdir()
    store = SessionStore(str(tmp_path / "agent.db"))
    project = _open_project(store, root)
    _ready_revision(store, project["id"], "orders", 1)
    thread = store.create_thread("分析", project_id=project["id"])
    store.create_turn_with_message_and_run(thread["id"], "运行")

    with pytest.raises(InvalidState, match="active run"):
        store.update_project(project["id"], archived=True)


def test_engine_catalog_persists_revision_hash_and_column_projection(tmp_path: Path) -> None:
    root = tmp_path / "olist"
    root.mkdir()
    (root / "orders.csv").write_text(
        "order_id,total\no1,10\no2,20\n",
        encoding="utf-8",
    )
    (root / "README.txt").write_text("ignored", encoding="utf-8")
    app_data = tmp_path / "app-data"
    store = SessionStore(str(tmp_path / "agent.db"))
    identity = canonicalize_project_root(root)
    project = store.open_project(
        root_path=str(identity.canonical_path),
        root_path_key=identity.path_key,
        root_fingerprint=identity.fingerprint,
        display_name="Olist",
        folder_name=root.name,
    )
    building = store.create_project_revision(project["id"])
    built = ProjectDataEngine(app_data).build_revision(
        project["id"],
        root,
        revision_id=building["id"],
    )
    catalog = json.loads(built.catalog_path.read_text(encoding="utf-8"))

    stored = store.finish_project_revision(
        built.revision_id,
        status=built.status,
        source_fingerprint=built.source_fingerprint,
        revision_hash=built.revision_hash,
        catalog_hash=built.catalog_hash,
        database_path=str(built.database_path.relative_to(app_data)),
        catalog=catalog,
    )

    assert stored["revision_hash"] == built.revision_hash
    assert stored["file_count"] == 1
    assert stored["table_count"] == 1
    assert store.get_project(project["id"])["revision_hash"] == built.revision_hash
    with sqlite3.connect(store.database_path) as connection:
        connection.row_factory = sqlite3.Row
        table = connection.execute("SELECT * FROM project_tables").fetchone()
        column = connection.execute(
            "SELECT name, source_name, data_type, nullable, profile_json FROM project_columns "
            "WHERE name = 'order_id'"
        ).fetchone()
    assert table["source_name"] == "orders.csv"
    assert json.loads(table["profile_json"])["preview"]["rows"]
    assert dict(column)["name"] == "order_id"
    assert dict(column)["source_name"] == "order_id"
    assert dict(column)["data_type"] == "VARCHAR"
    assert "approx_distinct_count" in json.loads(dict(column)["profile_json"])

    with pytest.raises(InvalidState, match="immutable"):
        store.finish_project_revision(
            built.revision_id,
            status=built.status,
            source_fingerprint=built.source_fingerprint,
            revision_hash=built.revision_hash,
            catalog_hash=built.catalog_hash,
            database_path=str(built.database_path.relative_to(app_data)),
            catalog=catalog,
        )


def test_revision_promotion_rejects_a_concurrent_root_change(tmp_path: Path) -> None:
    root = tmp_path / "data"
    replacement = tmp_path / "replacement"
    root.mkdir()
    replacement.mkdir()
    store = SessionStore(str(tmp_path / "agent.db"))
    project = _open_project(store, root, fingerprint="root-before")
    revision = store.create_project_revision(project["id"])
    store.relocate_project(
        project["id"],
        root_path=str(replacement.resolve()),
        root_path_key=str(replacement.resolve()),
        root_fingerprint="root-after",
        folder_name=replacement.name,
    )

    with pytest.raises(InvalidState, match="root changed"):
        store.finish_project_revision(
            revision["id"],
            status="ready",
            source_fingerprint="source",
            revision_hash="a" * 64,
            catalog_hash="b" * 64,
            database_path="projects/test/data.duckdb",
            catalog={"status": "empty", "files": [], "tables": [], "warnings": []},
            expected_root_fingerprint="root-before",
        )

    assert store.get_project_revision(revision["id"])["status"] == "building"


def test_empty_engine_revision_is_active_with_empty_project_status(tmp_path: Path) -> None:
    root = tmp_path / "empty"
    root.mkdir()
    (root / "README.txt").write_text("no structured data", encoding="utf-8")
    app_data = tmp_path / "app-data"
    store = SessionStore(str(tmp_path / "agent.db"))
    identity = canonicalize_project_root(root)
    project = store.open_project(
        root_path=str(identity.canonical_path),
        root_path_key=identity.path_key,
        root_fingerprint=identity.fingerprint,
        display_name="Empty",
        folder_name=root.name,
    )
    building = store.create_project_revision(project["id"])
    built = ProjectDataEngine(app_data).build_revision(
        project["id"],
        root,
        revision_id=building["id"],
    )
    stored = store.finish_project_revision(
        built.revision_id,
        status=built.status,
        source_fingerprint=built.source_fingerprint,
        revision_hash=built.revision_hash,
        catalog_hash=built.catalog_hash,
        database_path=str(built.database_path.relative_to(app_data)),
        catalog=json.loads(built.catalog_path.read_text(encoding="utf-8")),
    )

    refreshed = store.get_project(project["id"])
    assert built.status == stored["status"] == "ready"
    assert built.scan_status == refreshed["scan_status"] == "empty"
    assert refreshed["active_revision_id"] == built.revision_id
    assert refreshed["table_count"] == 0


def test_warning_count_uses_canonical_catalog_summary_once(tmp_path: Path) -> None:
    root = tmp_path / "warning"
    root.mkdir()
    (root / "good.csv").write_text("id\n1\n", encoding="utf-8")
    (root / "bad.csv").write_bytes(bytes([0xFF, 0xFE, 0xFD]))
    app_data = tmp_path / "app-data"
    store = SessionStore(str(tmp_path / "agent.db"))
    project = _open_project(store, root)
    building = store.create_project_revision(project["id"])
    built = ProjectDataEngine(app_data).build_revision(
        project["id"],
        root,
        revision_id=building["id"],
    )
    stored = store.finish_project_revision(
        built.revision_id,
        status=built.status,
        source_fingerprint=built.source_fingerprint,
        revision_hash=built.revision_hash,
        catalog_hash=built.catalog_hash,
        database_path=str(built.database_path.relative_to(app_data)),
        catalog=json.loads(built.catalog_path.read_text(encoding="utf-8")),
    )

    assert built.warning_count == stored["warning_count"] == 1
    assert store.get_project(project["id"])["scan_status"] == "ready_with_warnings"


def test_v5_repairs_early_v4_project_revision_columns(tmp_path: Path) -> None:
    database_path = tmp_path / "agent.db"
    with sqlite3.connect(str(database_path)) as connection:
        connection.row_factory = sqlite3.Row
        run_migrations(connection, migrations=MIGRATIONS[:4])
        connection.execute("ALTER TABLE project_revisions DROP COLUMN catalog_json")
        connection.commit()

    store = SessionStore(str(database_path))
    store.initialize()

    with sqlite3.connect(str(database_path)) as connection:
        columns = {str(row[1]) for row in connection.execute("PRAGMA table_info(project_revisions)")}
        version = int(connection.execute("PRAGMA user_version").fetchone()[0])
    assert {"catalog_json", "revision_hash"} <= columns
    assert version == LATEST_SCHEMA_VERSION
