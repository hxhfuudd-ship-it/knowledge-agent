"""Folder-backed Project data engine acceptance tests."""

from __future__ import annotations

import json
import os
import re
import stat
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import duckdb
import pytest

from src.projects import (
    ProjectDataEngine,
    ProjectQueryRuntime,
    QueryExecutionError,
    QueryLimits,
    QueryRejectedError,
    RevisionBuildError,
    canonicalize_project_root,
)


def _write(path: Path, content: str | bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if isinstance(content, bytes):
        path.write_bytes(content)
    else:
        path.write_text(content, encoding="utf-8")


def _build_olist_shaped_revision(tmp_path: Path):
    root = tmp_path / "olist"
    root.mkdir()
    _write(root / "customers.csv", "customer_id,name\nc1,Alice\nc2,Bob\n")
    _write(
        root / "orders.csv",
        "order_id,customer_id\no1,c1\no2,c1\no3,c2\n",
    )
    _write(
        root / "order_items.csv",
        "order_id,price\no1,10\no2,20\no3,7\n",
    )
    revision = ProjectDataEngine(tmp_path / "app-data").build_revision(
        "prj_olist",
        root,
        revision_id="rev_olist_v1",
    )
    return root, revision


def test_canonical_root_identity_is_stable_for_same_folder(tmp_path: Path):
    root = tmp_path / "data"
    root.mkdir()
    alias = tmp_path / "data-alias"
    alias.symlink_to(root, target_is_directory=True)

    direct = canonicalize_project_root(root)
    through_alias = canonicalize_project_root(alias)

    assert direct.canonical_path == root.resolve()
    assert direct.path_key == through_alias.path_key
    assert direct.fingerprint == through_alias.fingerprint
    assert len(direct.fingerprint) == 64


def test_builds_immutable_multifile_revision_and_executes_join(tmp_path: Path):
    root, revision = _build_olist_shaped_revision(tmp_path)
    runtime = ProjectQueryRuntime(revision.database_path, revision.catalog_path)

    result = runtime.query(
        """
        SELECT c.name, sum(i.price) AS revenue
        FROM customers c
        JOIN orders o USING (customer_id)
        JOIN order_items i USING (order_id)
        GROUP BY c.name
        ORDER BY c.name
        """
    )

    assert result.columns == ("name", "revenue")
    assert result.rows == (("Alice", 30), ("Bob", 7))
    assert revision.status == "ready"
    assert revision.table_count == 3
    assert revision.row_count == 8
    assert {table["name"] for table in runtime.list_tables()} == {"customers", "orders", "order_items"}
    order_relationships = runtime.describe_table("orders")["relationships"]
    related_tables = {
        relationship[side]
        for relationship in order_relationships
        for side in ("left_table", "right_table")
        if relationship[side] != "orders"
    }
    assert related_tables == {"customers", "order_items"}
    assert stat.S_IMODE(revision.database_path.stat().st_mode) == 0o444
    assert stat.S_IMODE(revision.catalog_path.stat().st_mode) == 0o444
    assert not any(path.name.startswith(".knowledge-agent") for path in root.iterdir())
    assert list((tmp_path / "app-data" / "projects" / "prj_olist" / "staging").iterdir()) == []

    catalog_text = revision.catalog_path.read_text(encoding="utf-8")
    assert str(root.resolve()) not in catalog_text
    assert catalog_text == json.dumps(
        json.loads(catalog_text),
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    )


def test_imports_parquet_without_dataframe_conversion(tmp_path: Path):
    root = tmp_path / "data"
    root.mkdir()
    parquet_path = root / "facts.parquet"
    connection = duckdb.connect()
    try:
        connection.execute("COPY (SELECT 1 AS id, 12.5 AS amount) TO ? (FORMAT PARQUET)", [str(parquet_path)])
    finally:
        connection.close()

    revision = ProjectDataEngine(tmp_path / "app-data").build_revision(
        "prj_parquet",
        root,
        revision_id="rev_parquet",
    )
    result = ProjectQueryRuntime(revision.database_path, revision.catalog_path).query("SELECT * FROM facts")

    assert result.rows == ((1, "12.5"),)
    catalog = json.loads(revision.catalog_path.read_text(encoding="utf-8"))
    assert catalog["files"][0]["format"] == "parquet"


def test_bad_csv_becomes_warning_when_another_table_is_usable(tmp_path: Path):
    root = tmp_path / "data"
    root.mkdir()
    _write(root / "good.csv", "id,value\n1,ok\n")
    _write(root / "malformed.csv", bytes([0xFF, 0xFE, 0xFD]))

    revision = ProjectDataEngine(tmp_path / "app-data").build_revision(
        "prj_warning",
        root,
        revision_id="rev_warning",
    )
    catalog = json.loads(revision.catalog_path.read_text(encoding="utf-8"))

    assert revision.status == "ready_with_warnings"
    assert revision.table_count == 1
    assert revision.warning_count == 1
    assert {table["name"] for table in catalog["tables"]} == {"good"}
    malformed = next(item for item in catalog["files"] if item["relative_path"] == "malformed.csv")
    assert malformed["import_status"] == "failed"
    assert "<project>" in malformed["error"] or "malformed.csv" in malformed["error"]


def test_empty_folder_promotes_an_empty_revision(tmp_path: Path):
    root = tmp_path / "empty"
    root.mkdir()
    _write(root / "README.txt", "not structured data")

    revision = ProjectDataEngine(tmp_path / "app-data").build_revision(
        "prj_empty",
        root,
        revision_id="rev_empty",
    )
    runtime = ProjectQueryRuntime(revision.database_path, revision.catalog_path)

    assert revision.status == "ready"
    assert revision.scan_status == "empty"
    assert revision.file_count == 0
    assert revision.table_count == 0
    assert runtime.list_tables() == []
    assert runtime.query("SELECT 1 AS healthy").rows == ((1,),)


def test_table_names_and_collision_suffixes_are_deterministic(tmp_path: Path):
    root = tmp_path / "data"
    _write(root / "north" / "Sales Data.csv", "id\n1\n")
    _write(root / "north" / "sales-data.csv", "id\n2\n")
    _write(root / "2026 report.csv", "id\n3\n")
    engine = ProjectDataEngine(tmp_path / "app-data")

    first = {item.relative_path: item.table_name for item in engine.scan(root).import_candidates}
    second = {item.relative_path: item.table_name for item in engine.scan(root).import_candidates}

    assert first == second
    assert len(set(first.values())) == 3
    assert all(re.fullmatch(r"[a-z_][a-z0-9_]{0,62}", name or "") for name in first.values())
    assert first["2026 report.csv"] == "table_2026_report"
    assert first["north/Sales Data.csv"].startswith("north_sales_data_")
    assert first["north/sales-data.csv"].startswith("north_sales_data_")


def test_symlink_escape_is_ignored_and_never_imported(tmp_path: Path):
    root = tmp_path / "data"
    root.mkdir()
    outside = tmp_path / "outside.csv"
    _write(outside, "secret\n42\n")
    (root / "escape.csv").symlink_to(outside)

    revision = ProjectDataEngine(tmp_path / "app-data").build_revision(
        "prj_links",
        root,
        revision_id="rev_links",
    )
    catalog = json.loads(revision.catalog_path.read_text(encoding="utf-8"))

    assert revision.status == "ready"
    assert revision.scan_status == "empty"
    assert catalog["tables"] == []
    assert any(warning["code"] == "symlink_escape" for warning in catalog["warnings"])
    assert ProjectQueryRuntime(revision.database_path, revision.catalog_path).query("SELECT 42").rows == ((42,),)


def test_query_runtime_rejects_mutation_multiple_statements_and_external_access(tmp_path: Path):
    root, revision = _build_olist_shaped_revision(tmp_path)
    runtime = ProjectQueryRuntime(revision.database_path, revision.catalog_path)

    forbidden = [
        "DELETE FROM orders",
        "CREATE TABLE leaked AS SELECT 1",
        "COPY orders TO '/tmp/orders.csv'",
        "ATTACH '/tmp/other.duckdb' AS other",
        "INSTALL httpfs",
        "LOAD httpfs",
        "PRAGMA version",
        "SET enable_external_access=true",
        "SELECT 1; SELECT 2",
    ]
    for sql in forbidden:
        with pytest.raises(QueryRejectedError):
            runtime.query(sql)

    with pytest.raises(QueryExecutionError, match="disabled by configuration"):
        runtime.query("SELECT * FROM read_csv_auto('%s')" % (root / "customers.csv"))
    assert runtime.query("WITH values_cte AS (SELECT 1 AS value) SELECT * FROM values_cte").rows == ((1,),)
    assert runtime.query("SELECT count(*) FROM orders").rows == ((3,),)


def test_query_results_are_bounded_by_rows_and_bytes(tmp_path: Path):
    _, revision = _build_olist_shaped_revision(tmp_path)
    row_limited = ProjectQueryRuntime(
        revision.database_path,
        revision.catalog_path,
        QueryLimits(max_rows=1, max_output_bytes=10_000),
    ).query("SELECT * FROM orders ORDER BY order_id")
    byte_limited = ProjectQueryRuntime(
        revision.database_path,
        revision.catalog_path,
        QueryLimits(max_rows=10, max_output_bytes=45),
    ).query("SELECT repeat('x', 100) AS large_value")

    assert row_limited.truncated is True
    assert row_limited.truncation_reason == "row_limit"
    assert row_limited.returned_rows == 1
    assert byte_limited.truncated is True
    assert byte_limited.truncation_reason == "byte_limit"
    assert byte_limited.returned_rows == 0
    assert byte_limited.output_bytes <= 45


def test_query_runtime_supports_parallel_read_only_queries(tmp_path: Path):
    _, revision = _build_olist_shaped_revision(tmp_path)
    runtime = ProjectQueryRuntime(revision.database_path, revision.catalog_path)
    workers = 8
    barrier = threading.Barrier(workers)

    def execute_query(index: int):
        barrier.wait()
        return runtime.query("SELECT count(*) + %d FROM orders" % index).rows

    with ThreadPoolExecutor(max_workers=workers) as executor:
        results = list(executor.map(execute_query, range(workers)))

    assert results == [((3 + index,),) for index in range(workers)]


def test_all_malformed_supported_files_do_not_promote_revision(tmp_path: Path):
    root = tmp_path / "data"
    root.mkdir()
    _write(root / "bad.csv", bytes([0xFF, 0xFE, 0xFD]))
    app_data = tmp_path / "app-data"

    with pytest.raises(RevisionBuildError, match="No supported"):
        ProjectDataEngine(app_data).build_revision("prj_failed", root, revision_id="rev_failed")

    assert not (app_data / "projects" / "prj_failed" / "revisions" / "rev_failed").exists()
    assert list((app_data / "projects" / "prj_failed" / "staging").iterdir()) == []


def test_source_folder_contents_and_modes_are_not_modified(tmp_path: Path):
    root = tmp_path / "data"
    root.mkdir()
    source = root / "records.csv"
    _write(source, "id,value\n1,a\n")
    original_bytes = source.read_bytes()
    original_mode = stat.S_IMODE(source.stat().st_mode)
    original_entries = sorted(path.name for path in root.iterdir())

    ProjectDataEngine(tmp_path / "app-data").build_revision(
        "prj_readonly",
        root,
        revision_id="rev_readonly",
    )

    assert source.read_bytes() == original_bytes
    assert stat.S_IMODE(source.stat().st_mode) == original_mode
    assert sorted(path.name for path in root.iterdir()) == original_entries


def test_rejects_app_storage_nested_inside_source_folder(tmp_path: Path):
    root = tmp_path / "data"
    root.mkdir()
    _write(root / "records.csv", "id\n1\n")

    with pytest.raises(RevisionBuildError, match="must not overlap"):
        ProjectDataEngine(root / "app-data").build_revision(
            "prj_overlap",
            root,
            revision_id="rev_overlap",
        )

    assert not (root / "app-data").exists()
