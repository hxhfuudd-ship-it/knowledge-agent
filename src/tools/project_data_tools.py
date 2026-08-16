"""Model-facing read-only Tools for one frozen Project revision."""

from __future__ import annotations

import json

from ..permissions import ToolPolicy
from ..projects import ProjectQueryRuntime
from .base import Tool


def _json_output(value: dict) -> str:
    return json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )


class ProjectListTablesTool(Tool):
    name = "list_tables"
    description = "List the tables available in the current Project data revision."
    parameters = {
        "type": "object",
        "properties": {},
        "additionalProperties": False,
    }
    policy = ToolPolicy(
        risk_level="low",
        read_only=True,
        idempotent=True,
        allowed_scopes=("project_revision_catalog",),
        description="Reads only the frozen Project catalog.",
        timeout_seconds=10.0,
    )

    def __init__(self, runtime: ProjectQueryRuntime, *, project_id: str, revision_id: str):
        self._runtime = runtime
        self._project_id = project_id
        self._revision_id = revision_id

    def execute(self) -> str:
        tables = self._runtime.list_tables()
        return _json_output(
            {
                "ok": True,
                "project_id": self._project_id,
                "revision_id": self._revision_id,
                "table_count": len(tables),
                "tables": tables,
            }
        )


class ProjectDescribeTableTool(Tool):
    name = "describe_table"
    description = "Describe one table, its columns, profile, preview, and inferred relationships."
    parameters = {
        "type": "object",
        "properties": {
            "table_name": {
                "type": "string",
                "description": "Exact table name returned by list_tables.",
            }
        },
        "required": ["table_name"],
        "additionalProperties": False,
    }
    policy = ToolPolicy(
        risk_level="low",
        read_only=True,
        idempotent=True,
        allowed_scopes=("project_revision_catalog",),
        description="Reads only the frozen Project catalog.",
        timeout_seconds=10.0,
    )

    def __init__(self, runtime: ProjectQueryRuntime, *, project_id: str, revision_id: str):
        self._runtime = runtime
        self._project_id = project_id
        self._revision_id = revision_id

    def execute(self, table_name: str) -> str:
        return _json_output(
            {
                "ok": True,
                "project_id": self._project_id,
                "revision_id": self._revision_id,
                "table": self._runtime.describe_table(table_name),
            }
        )


class ProjectSQLQueryTool(Tool):
    name = "sql_query"
    description = "Execute one bounded, read-only SELECT or WITH query against the current Project revision."
    parameters = {
        "type": "object",
        "properties": {
            "sql": {
                "type": "string",
                "description": "One DuckDB SELECT or read-only WITH query.",
            },
            "query": {
                "type": "string",
                "description": "Compatibility alias for sql.",
            },
        },
        "required": [],
        "anyOf": [{"required": ["sql"]}, {"required": ["query"]}],
        "additionalProperties": False,
    }
    policy = ToolPolicy(
        risk_level="medium",
        read_only=True,
        idempotent=True,
        allowed_scopes=("project_revision_database",),
        description="Queries only the frozen DuckDB revision through the bounded read-only runtime.",
        timeout_seconds=15.0,
    )

    def __init__(self, runtime: ProjectQueryRuntime, *, project_id: str, revision_id: str):
        self._runtime = runtime
        self._project_id = project_id
        self._revision_id = revision_id

    def execute(self, sql: str | None = None, query: str | None = None) -> str:
        result = self._runtime.query(sql or query or "")
        return _json_output(
            {
                "ok": True,
                "project_id": self._project_id,
                "revision_id": self._revision_id,
                **result.to_dict(),
            }
        )


__all__ = [
    "ProjectDescribeTableTool",
    "ProjectListTablesTool",
    "ProjectSQLQueryTool",
]
