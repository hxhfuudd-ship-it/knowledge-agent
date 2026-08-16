"""Read-only, externally isolated DuckDB runtime for one Project revision."""

from __future__ import annotations

import json
import re
import threading
from pathlib import Path
from typing import Any

import duckdb

from .models import QueryExecutionError, QueryLimits, QueryRejectedError, QueryResult
from .revision import _json_value
from .scanner import canonical_json


_LEADING_COMMENT = re.compile(r"\A(?:\s+|--[^\n]*(?:\n|\Z)|/\*.*?\*/)*", re.DOTALL)
_FIRST_WORD = re.compile(r"[A-Za-z_]+")


class ProjectQueryRuntime:
    """Inspect and query one immutable revision selected by the host Harness."""

    def __init__(
        self,
        database_path: str | Path,
        catalog_path: str | Path,
        limits: QueryLimits | None = None,
    ):
        self.database_path = Path(database_path).expanduser().resolve(strict=True)
        self.catalog_path = Path(catalog_path).expanduser().resolve(strict=True)
        self.limits = limits or QueryLimits()
        if self.database_path.name != "data.duckdb" or self.catalog_path.name != "catalog.json":
            raise ValueError("ProjectQueryRuntime requires canonical revision files")
        if self.database_path.parent != self.catalog_path.parent:
            raise ValueError("Database and catalog must belong to the same revision directory")
        self._catalog = _load_catalog(self.catalog_path)

    @property
    def revision_id(self) -> str:
        return str(self._catalog["revision_id"])

    def list_tables(self) -> list[dict[str, Any]]:
        """Return the compact, catalog-backed table list for model inspection."""

        return [
            {
                "name": table["name"],
                "source_file": table["source_file"],
                "row_count": table["row_count"],
                "column_count": table["column_count"],
                "primary_key_candidates": list(table.get("primary_key_candidates") or ()),
            }
            for table in self._catalog["tables"]
        ]

    def describe_table(self, table_name: str) -> dict[str, Any]:
        """Return one verified table description plus its inferred relationships."""

        for table in self._catalog["tables"]:
            if table["name"] == table_name:
                description = json.loads(canonical_json(table))
                description["relationships"] = [
                    relationship
                    for relationship in self._catalog.get("relationships", ())
                    if relationship["left_table"] == table_name or relationship["right_table"] == table_name
                ]
                return description
        raise KeyError("Unknown Project table: %s" % table_name)

    def query(self, sql: str) -> QueryResult:
        """Execute exactly one parsed SELECT/WITH query under hard runtime limits."""

        statement = _validate_read_only_query(sql)
        connection = _open_isolated_connection(self.database_path, self.limits)
        timer = threading.Timer(self.limits.timeout_seconds, connection.interrupt)
        timer.daemon = True
        timer.start()
        try:
            cursor = connection.execute(statement)
            columns = tuple(str(description[0]) for description in cursor.description or ())
            rows: list[tuple[Any, ...]] = []
            output_bytes = len(canonical_json({"columns": list(columns), "rows": []}).encode("utf-8"))
            truncated = False
            truncation_reason: str | None = None

            while len(rows) <= self.limits.max_rows:
                row = cursor.fetchone()
                if row is None:
                    break
                if len(rows) == self.limits.max_rows:
                    truncated = True
                    truncation_reason = "row_limit"
                    break
                normalized_row = tuple(_json_value(value, self.limits.max_output_bytes) for value in row)
                candidate_bytes = len(
                    canonical_json(
                        {
                            "columns": list(columns),
                            "rows": [list(existing) for existing in rows] + [list(normalized_row)],
                        }
                    ).encode("utf-8")
                )
                if candidate_bytes > self.limits.max_output_bytes:
                    truncated = True
                    truncation_reason = "byte_limit"
                    break
                rows.append(normalized_row)
                output_bytes = candidate_bytes

            return QueryResult(
                columns=columns,
                rows=tuple(rows),
                truncated=truncated,
                truncation_reason=truncation_reason,
                returned_rows=len(rows),
                output_bytes=output_bytes,
            )
        except duckdb.InterruptException as exc:
            raise QueryExecutionError("Project query exceeded its time limit") from exc
        except duckdb.Error as exc:
            raise QueryExecutionError(_safe_query_error(exc)) from exc
        finally:
            timer.cancel()
            connection.close()


def _validate_read_only_query(sql: str) -> str:
    candidate = (sql or "").strip()
    if not candidate:
        raise QueryRejectedError("SQL query must not be empty")

    leading_removed = _LEADING_COMMENT.sub("", candidate, count=1)
    first_word = _FIRST_WORD.match(leading_removed)
    if first_word is None or first_word.group(0).casefold() not in {"select", "with"}:
        raise QueryRejectedError("Only SELECT or read-only WITH queries are allowed")
    try:
        statements = duckdb.extract_statements(candidate)
    except duckdb.Error as exc:
        raise QueryRejectedError("SQL could not be parsed: %s" % _safe_query_error(exc)) from exc
    if len(statements) != 1:
        raise QueryRejectedError("Exactly one SQL statement is allowed")
    if statements[0].type != duckdb.StatementType.SELECT:
        raise QueryRejectedError("Only a parsed read-only SELECT statement is allowed")
    return candidate


def _open_isolated_connection(database_path: Path, limits: QueryLimits) -> duckdb.DuckDBPyConnection:
    connection: duckdb.DuckDBPyConnection | None = None
    try:
        connection = duckdb.connect(
            str(database_path),
            read_only=True,
            config={
                "enable_external_access": "false",
                "allow_unsigned_extensions": "false",
                "autoinstall_known_extensions": "false",
                "autoload_known_extensions": "false",
                "lock_configuration": "true",
                "memory_limit": limits.memory_limit,
                "threads": str(limits.max_threads),
                "max_temp_directory_size": "0B",
            },
        )
        return connection
    except duckdb.Error as exc:
        if connection is not None:
            connection.close()
        raise QueryExecutionError("Project revision could not be opened read-only") from exc


def _load_catalog(path: Path) -> dict[str, Any]:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ValueError("Project catalog is missing or invalid") from exc
    if not isinstance(value, dict) or value.get("version") != 1 or value.get("engine") != "duckdb":
        raise ValueError("Unsupported Project catalog")
    if not isinstance(value.get("tables"), list) or not isinstance(value.get("relationships"), list):
        raise ValueError("Project catalog has an invalid shape")
    return value


def _safe_query_error(exc: duckdb.Error) -> str:
    message = " ".join(str(exc).split())
    return message[:500] or "DuckDB query failed"


__all__ = ["ProjectQueryRuntime"]
