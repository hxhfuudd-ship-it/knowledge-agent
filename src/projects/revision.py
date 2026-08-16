"""Build immutable DuckDB revisions from bounded Project folder scans."""

from __future__ import annotations

import datetime as dt
import decimal
import math
import os
import re
import shutil
import tempfile
import threading
import time
import uuid
from dataclasses import replace
from pathlib import Path
from typing import Any, Iterable

import duckdb

from .models import ProjectRevision, RevisionBuildError, ScanLimitExceeded, ScanLimits
from .scanner import (
    ProjectScan,
    ProjectScanner,
    ScanWarning,
    ScannedFile,
    canonical_json,
    canonicalize_project_root,
    sha256_text,
)


_SAFE_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,127}$")
_NUMERIC_TYPES = ("TINYINT", "SMALLINT", "INTEGER", "BIGINT", "HUGEINT", "UTINYINT", "USMALLINT", "UINTEGER", "UBIGINT", "DECIMAL", "FLOAT", "DOUBLE", "REAL")
_TEMPORAL_TYPES = ("DATE", "TIME", "TIMESTAMP", "INTERVAL")


class ProjectDataEngine:
    """Host-owned scanner and immutable revision builder.

    The engine reads the selected Project folder and writes only beneath
    ``app_data_root/projects``.
    """

    def __init__(self, app_data_root: str | Path, limits: ScanLimits | None = None):
        self.app_data_root = Path(app_data_root).expanduser().resolve()
        self.limits = limits or ScanLimits()
        self._projects_root = self.app_data_root / "projects"
        self._scanner = ProjectScanner(self.limits, excluded_roots=(self.app_data_root,))

    def scan(self, root: str | Path) -> ProjectScan:
        scan = self._scanner.scan(root)
        self._require_separate_storage(scan)
        return scan

    def build_revision(
        self,
        project_id: str,
        root: str | Path,
        *,
        revision_id: str | None = None,
        scan: ProjectScan | None = None,
    ) -> ProjectRevision:
        """Build in staging, verify, then atomically promote one revision."""

        project_id = _validate_id(project_id, "project_id")
        revision_id = _validate_id(revision_id or ("rev_" + uuid.uuid4().hex), "revision_id")
        if scan is None:
            scan = self.scan(root)
        else:
            current_identity = canonicalize_project_root(root)
            if current_identity.fingerprint != scan.root_identity.fingerprint:
                raise RevisionBuildError("Project root changed after discovery")
            self._require_separate_storage(scan)

        project_storage = self._projects_root / project_id
        staging_root = project_storage / "staging"
        revisions_root = project_storage / "revisions"
        staging_root.mkdir(parents=True, exist_ok=True)
        revisions_root.mkdir(parents=True, exist_ok=True)
        staging_dir = Path(tempfile.mkdtemp(prefix="scan_", dir=staging_root))
        final_dir = revisions_root / revision_id
        if final_dir.exists():
            shutil.rmtree(staging_dir)
            raise RevisionBuildError("Revision already exists: %s" % revision_id)

        database_path = staging_dir / "data.duckdb"
        catalog_path = staging_dir / "catalog.json"
        connection: duckdb.DuckDBPyConnection | None = None
        deadline = time.monotonic() + self.limits.max_scan_seconds
        try:
            connection = duckdb.connect(str(database_path))
            files, tables, warnings = self._import_and_profile(connection, scan, deadline)
            supported_files = [
                item
                for item in files
                if item.format in {"csv", "parquet"} and item.import_status != "ignored"
            ]
            if supported_files and not tables:
                raise RevisionBuildError("No supported Project data file could be imported")

            relationships, relationship_limit_reached = _infer_relationships(
                connection,
                tables,
                sample_rows=self.limits.relationship_sample_rows,
                max_comparisons=self.limits.max_relationship_comparisons,
                max_candidates=self.limits.max_relationship_candidates,
                deadline=deadline,
            )
            if relationship_limit_reached:
                warnings.append(
                    ScanWarning(
                        "relationship_profile_limit",
                        "",
                        "Relationship inference stopped at its configured work limit",
                    )
                )
            self._scanner.verify_unchanged(scan)
            connection.close()
            connection = None

            scan_status = "empty" if not supported_files else ("ready_with_warnings" if warnings else "ready")
            revision_status = "ready" if scan_status == "empty" else scan_status
            row_count = sum(int(table["row_count"]) for table in tables)
            catalog = {
                "version": 1,
                "engine": "duckdb",
                "project_id": project_id,
                "revision_id": revision_id,
                "status": scan_status,
                "root_fingerprint": scan.root_identity.fingerprint,
                "source_fingerprint": scan.source_fingerprint,
                "summary": {
                    "file_count": len(supported_files),
                    "table_count": len(tables),
                    "row_count": row_count,
                    "warning_count": len(warnings),
                },
                "limits": {
                    "max_files": self.limits.max_files,
                    "max_file_bytes": self.limits.max_file_bytes,
                    "max_total_bytes": self.limits.max_total_bytes,
                    "max_scan_seconds": self.limits.max_scan_seconds,
                    "max_profile_columns": self.limits.max_profile_columns,
                    "preview_rows": self.limits.preview_rows,
                    "relationship_sample_rows": self.limits.relationship_sample_rows,
                    "max_relationship_comparisons": self.limits.max_relationship_comparisons,
                    "max_relationship_candidates": self.limits.max_relationship_candidates,
                },
                "files": [item.to_catalog_record() for item in sorted(files, key=lambda value: value.relative_path)],
                "tables": sorted(tables, key=lambda value: str(value["name"])),
                "relationships": relationships,
                "warnings": [warning.to_dict() for warning in sorted(warnings, key=_warning_sort_key)],
            }
            catalog_text = canonical_json(catalog)
            catalog_hash = sha256_text(catalog_text)
            revision_hash = sha256_text("%s:%s" % (scan.source_fingerprint, catalog_hash))
            catalog_path.write_text(catalog_text, encoding="utf-8")
            _verify_revision(database_path, catalog)

            database_path.chmod(0o444)
            catalog_path.chmod(0o444)
            os.replace(staging_dir, final_dir)
            return ProjectRevision(
                project_id=project_id,
                revision_id=revision_id,
                status=revision_status,
                scan_status=scan_status,
                root_identity=scan.root_identity,
                source_fingerprint=scan.source_fingerprint,
                catalog_hash=catalog_hash,
                revision_hash=revision_hash,
                directory=final_dir,
                database_path=final_dir / "data.duckdb",
                catalog_path=final_dir / "catalog.json",
                file_count=len(supported_files),
                table_count=len(tables),
                row_count=row_count,
                warning_count=len(warnings),
            )
        except Exception:
            if connection is not None:
                connection.close()
            if staging_dir.exists():
                shutil.rmtree(staging_dir)
            raise

    def _import_and_profile(
        self,
        connection: duckdb.DuckDBPyConnection,
        scan: ProjectScan,
        deadline: float,
    ) -> tuple[list[ScannedFile], list[dict[str, Any]], list[ScanWarning]]:
        updated_files: list[ScannedFile] = []
        tables: list[dict[str, Any]] = []
        warnings = list(scan.warnings)

        for item in scan.files:
            if not item.is_import_candidate:
                updated_files.append(item)
                continue
            try:
                _execute_before_deadline(connection, "BEGIN TRANSACTION", deadline=deadline)
                _create_table(connection, item, deadline)
                table = _profile_table(
                    connection,
                    item,
                    max_columns=self.limits.max_profile_columns,
                    preview_rows=self.limits.preview_rows,
                    key_sample_rows=self.limits.relationship_sample_rows,
                    max_cell_chars=self.limits.max_preview_cell_chars,
                    deadline=deadline,
                )
                _execute_before_deadline(connection, "COMMIT", deadline=deadline)
            except ScanLimitExceeded:
                _rollback_quietly(connection)
                raise
            except duckdb.Error as exc:
                _rollback_quietly(connection)
                safe_error = _safe_duckdb_error(exc, scan.root_identity.canonical_path, item.relative_path)
                updated_files.append(replace(item, import_status="failed", error=safe_error))
                warnings.append(ScanWarning("import_failed", item.relative_path, safe_error))
                continue

            updated_files.append(replace(item, import_status="imported", error=None))
            tables.append(table)

        return updated_files, tables, warnings

    def _require_separate_storage(self, scan: ProjectScan) -> None:
        project_root = scan.root_identity.canonical_path
        if self.app_data_root == project_root:
            raise RevisionBuildError("Application data storage must be outside the Project root")
        if self.app_data_root.is_relative_to(project_root) or project_root.is_relative_to(self.app_data_root):
            raise RevisionBuildError("Application data storage and the Project root must not overlap")


def _create_table(connection: duckdb.DuckDBPyConnection, item: ScannedFile, deadline: float) -> None:
    table_name = _quote_identifier(item.table_name or "")
    if item.format == "csv":
        sql = (
            "CREATE TABLE %s AS SELECT * FROM read_csv_auto(?, header=true, "
            "sample_size=-1, strict_mode=true)" % table_name
        )
    elif item.format == "parquet":
        sql = "CREATE TABLE %s AS SELECT * FROM read_parquet(?)" % table_name
    else:  # pragma: no cover - scanner owns this invariant
        raise RevisionBuildError("Unsupported importer format: %s" % item.format)
    _execute_before_deadline(connection, sql, [str(item.absolute_path)], deadline)


def _profile_table(
    connection: duckdb.DuckDBPyConnection,
    item: ScannedFile,
    *,
    max_columns: int,
    preview_rows: int,
    key_sample_rows: int,
    max_cell_chars: int,
    deadline: float,
) -> dict[str, Any]:
    table_name = item.table_name or ""
    quoted_table = _quote_identifier(table_name)
    row_count = int(_execute_before_deadline(connection, "SELECT count(*) FROM %s" % quoted_table, deadline=deadline).fetchone()[0])
    described = _execute_before_deadline(connection, "DESCRIBE %s" % quoted_table, deadline=deadline).fetchall()
    columns: list[dict[str, Any]] = []

    for index, row in enumerate(described):
        source_name = str(row[0])
        column_type = str(row[1])
        column = {
            "source_name": source_name,
            "sql_name": source_name,
            "type": column_type,
            "nullable": str(row[2]).upper() != "NO",
            "profiled": index < max_columns,
            "profile": None,
        }
        if index < max_columns:
            quoted_column = _quote_identifier(source_name)
            stats = _execute_before_deadline(
                connection,
                "SELECT count(*) FILTER (WHERE %s IS NULL), approx_count_distinct(%s) FROM %s"
                % (quoted_column, quoted_column, quoted_table),
                deadline=deadline,
            ).fetchone()
            null_count = int(stats[0])
            distinct_count = int(stats[1] or 0)
            sample_count, sample_distinct_count, sample_null_count = _execute_before_deadline(
                connection,
                "SELECT count(*), count(DISTINCT %s), count(*) FILTER (WHERE %s IS NULL) "
                "FROM (SELECT %s FROM %s LIMIT %d)"
                % (quoted_column, quoted_column, quoted_column, quoted_table, key_sample_rows),
                deadline=deadline,
            ).fetchone()
            profile: dict[str, Any] = {
                "null_count": null_count,
                "null_rate": round(null_count / row_count, 6) if row_count else 0.0,
                "approx_distinct_count": distinct_count,
                "uniqueness_sample_count": int(sample_count),
                "sample_unique": bool(
                    sample_count
                    and int(sample_null_count) == 0
                    and int(sample_distinct_count) == int(sample_count)
                ),
                "min": None,
                "max": None,
            }
            if _supports_min_max(column_type):
                min_value, max_value = _execute_before_deadline(
                    connection,
                    "SELECT min(%s), max(%s) FROM %s" % (quoted_column, quoted_column, quoted_table),
                    deadline=deadline,
                ).fetchone()
                profile["min"] = _json_value(min_value, max_cell_chars)
                profile["max"] = _json_value(max_value, max_cell_chars)
            column["profile"] = profile
        columns.append(column)

    preview_cursor = _execute_before_deadline(
        connection,
        "SELECT * FROM %s LIMIT %d" % (quoted_table, preview_rows),
        deadline=deadline,
    )
    preview_columns = [str(description[0]) for description in preview_cursor.description or ()]
    preview = [
        [_json_value(value, max_cell_chars) for value in row]
        for row in preview_cursor.fetchall()
    ]
    primary_key_candidates = [
        str(column["sql_name"])
        for column in columns
        if column["profile"]
        and row_count > 0
        and column["profile"]["null_count"] == 0
        and column["profile"]["sample_unique"]
    ]
    return {
        "name": table_name,
        "source_file": item.relative_path,
        "row_count": row_count,
        "column_count": len(columns),
        "columns": columns,
        "primary_key_candidates": primary_key_candidates,
        "preview": {
            "columns": preview_columns,
            "rows": preview,
            "limit": preview_rows,
        },
    }


def _infer_relationships(
    connection: duckdb.DuckDBPyConnection,
    tables: list[dict[str, Any]],
    *,
    sample_rows: int,
    max_comparisons: int,
    max_candidates: int,
    deadline: float,
) -> tuple[list[dict[str, Any]], bool]:
    candidates: list[tuple[dict[str, Any], dict[str, Any], dict[str, Any], dict[str, Any]]] = []
    comparisons = 0
    limit_reached = False
    for left_index, left_table in enumerate(tables):
        for right_table in tables[left_index + 1 :]:
            for left_column in left_table["columns"]:
                if not left_column["profiled"]:
                    continue
                for right_column in right_table["columns"]:
                    if not right_column["profiled"]:
                        continue
                    comparisons += 1
                    if comparisons > max_comparisons:
                        limit_reached = True
                        break
                    key = _relationship_key(str(left_column["sql_name"]))
                    if not key or key == "id" or key != _relationship_key(str(right_column["sql_name"])):
                        continue
                    if _type_family(str(left_column["type"])) != _type_family(str(right_column["type"])):
                        continue
                    if (
                        left_column["sql_name"] not in left_table["primary_key_candidates"]
                        and right_column["sql_name"] not in right_table["primary_key_candidates"]
                    ):
                        continue
                    candidates.append((left_table, left_column, right_table, right_column))
                    if len(candidates) >= max_candidates:
                        limit_reached = True
                        break
                if limit_reached:
                    break
            if limit_reached:
                break
        if limit_reached:
            break

    sample_cache: dict[tuple[str, str], set[str]] = {}
    relationships: list[dict[str, Any]] = []
    for left_table, left_column, right_table, right_column in candidates:
        left_key = (str(left_table["name"]), str(left_column["sql_name"]))
        right_key = (str(right_table["name"]), str(right_column["sql_name"]))
        if left_key not in sample_cache:
            sample_cache[left_key] = _sample_values(
                connection,
                *left_key,
                sample_rows=sample_rows,
                deadline=deadline,
            )
        if right_key not in sample_cache:
            sample_cache[right_key] = _sample_values(
                connection,
                *right_key,
                sample_rows=sample_rows,
                deadline=deadline,
            )
        left_values = sample_cache[left_key]
        right_values = sample_cache[right_key]
        denominator = min(len(left_values), len(right_values))
        if denominator == 0:
            continue
        overlap_ratio = len(left_values & right_values) / denominator
        if overlap_ratio <= 0:
            continue
        relationships.append(
            {
                "left_table": left_key[0],
                "left_column": left_key[1],
                "right_table": right_key[0],
                "right_column": right_key[1],
                "overlap_ratio": round(overlap_ratio, 6),
                "confidence": round(0.5 + (0.5 * overlap_ratio), 6),
                "inferred": True,
            }
        )
    return (
        sorted(
            relationships,
            key=lambda item: (item["left_table"], item["left_column"], item["right_table"], item["right_column"]),
        ),
        limit_reached,
    )


def _sample_values(
    connection: duckdb.DuckDBPyConnection,
    table_name: str,
    column_name: str,
    *,
    sample_rows: int,
    deadline: float,
) -> set[str]:
    quoted_table = _quote_identifier(table_name)
    quoted_column = _quote_identifier(column_name)
    rows = _execute_before_deadline(
        connection,
        "SELECT DISTINCT %s FROM %s WHERE %s IS NOT NULL ORDER BY %s LIMIT %d"
        % (quoted_column, quoted_table, quoted_column, quoted_column, sample_rows),
        deadline=deadline,
    ).fetchall()
    return {canonical_json(_json_value(row[0], 512)) for row in rows}


def _verify_revision(database_path: Path, catalog: dict[str, Any]) -> None:
    connection = duckdb.connect(
        str(database_path),
        read_only=True,
        config={
            "enable_external_access": "false",
            "allow_unsigned_extensions": "false",
            "autoinstall_known_extensions": "false",
            "autoload_known_extensions": "false",
        },
    )
    try:
        rows = connection.execute(
            "SELECT table_name FROM information_schema.tables WHERE table_schema = 'main' ORDER BY table_name"
        ).fetchall()
        actual_tables = [str(row[0]) for row in rows]
        expected_tables = sorted(str(table["name"]) for table in catalog["tables"])
        if actual_tables != expected_tables:
            raise RevisionBuildError("DuckDB verification did not match the canonical catalog")
    finally:
        connection.close()


def _execute_before_deadline(
    connection: duckdb.DuckDBPyConnection,
    sql: str,
    parameters: Iterable[Any] | None = None,
    deadline: float | None = None,
) -> duckdb.DuckDBPyConnection:
    remaining = None if deadline is None else deadline - time.monotonic()
    if remaining is not None and remaining <= 0:
        raise ScanLimitExceeded("Project revision build exceeded its time limit")
    timer = threading.Timer(remaining, connection.interrupt) if remaining is not None else None
    if timer is not None:
        timer.daemon = True
        timer.start()
    try:
        cursor = connection.execute(sql, list(parameters or ()))
    except duckdb.InterruptException as exc:
        raise ScanLimitExceeded("Project revision build exceeded its time limit") from exc
    finally:
        if timer is not None:
            timer.cancel()
    return cursor


def _rollback_quietly(connection: duckdb.DuckDBPyConnection) -> None:
    try:
        connection.execute("ROLLBACK")
    except duckdb.Error:
        pass


def _quote_identifier(value: str) -> str:
    if not value:
        raise RevisionBuildError("SQL identifier must not be empty")
    return '"%s"' % value.replace('"', '""')


def _validate_id(value: str, label: str) -> str:
    if not _SAFE_ID.fullmatch(value or ""):
        raise ValueError("%s contains unsafe path characters" % label)
    return value


def _safe_duckdb_error(exc: duckdb.Error, root: Path, relative_path: str) -> str:
    message = " ".join(str(exc).replace(str(root), "<project>").split())
    message = message.replace("<project>/%s" % relative_path, relative_path)
    return message[:500] or "DuckDB import failed"


def _supports_min_max(column_type: str) -> bool:
    upper = column_type.upper()
    return upper.startswith(_NUMERIC_TYPES) or upper.startswith(_TEMPORAL_TYPES)


def _type_family(column_type: str) -> str:
    upper = column_type.upper()
    if upper.startswith(_NUMERIC_TYPES):
        return "numeric"
    if upper.startswith(_TEMPORAL_TYPES):
        return "temporal"
    if upper.startswith(("VARCHAR", "CHAR", "TEXT", "UUID", "ENUM")):
        return "text"
    if upper.startswith("BOOLEAN"):
        return "boolean"
    return "other"


def _relationship_key(column_name: str) -> str:
    return "".join(character for character in column_name.casefold() if character.isalnum())


def _json_value(value: Any, max_chars: int) -> Any:
    if value is None or isinstance(value, (bool, int)):
        return value
    if isinstance(value, float):
        return value if math.isfinite(value) else str(value)
    if isinstance(value, (dt.date, dt.time, dt.datetime)):
        return value.isoformat()
    if isinstance(value, (decimal.Decimal, uuid.UUID)):
        return str(value)
    if isinstance(value, bytes):
        return "<binary:%d bytes>" % len(value)
    if isinstance(value, (list, tuple)):
        return [_json_value(item, max_chars) for item in value]
    if isinstance(value, dict):
        return {str(key): _json_value(item, max_chars) for key, item in value.items()}
    rendered = str(value)
    return rendered if len(rendered) <= max_chars else (rendered[: max_chars - 1] + "…")


def _warning_sort_key(warning: ScanWarning) -> tuple[str, str]:
    return warning.relative_path.casefold(), warning.code


__all__ = ["ProjectDataEngine"]
