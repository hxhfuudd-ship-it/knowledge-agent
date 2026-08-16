"""Project Tool construction and Runtime-facing result normalization."""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any, TypeAlias

from ..harness.contracts import ProjectExecutionContext
from ..projects import ProjectQueryRuntime


_TOOL_ERROR_PREFIX = re.compile(
    r"^\s*(?:"
    r"工具执行错误|工具输入\s*JSON\s*无效|错误\s*[:：]|执行错误\s*[:：]|"
    r"SQL\s*执行错误\s*[:：]|文件不存在\s*[:：]?|执行超时\s*[:：]|"
    r"CSV\s*读取失败\s*[:：]|导入失败\s*[:：]|读取失败\s*[:：]|"
    r"搜索失败\s*[:：]|计算错误\s*[:：]|失败\s*[:：]|error\b|exception\b"
    r")",
    re.IGNORECASE,
)


RevisionResolverResult: TypeAlias = tuple[str | Path, str | Path, Mapping[str, Any]]
ProjectRevisionResolver: TypeAlias = Callable[[str], RevisionResolverResult]


class ProjectToolBindingError(RuntimeError):
    """A frozen Project context could not be bound to its host revision."""


class ProjectToolFactory:
    """Build the same context-bound Tool catalog for snapshotting and execution."""

    def __init__(self, revision_resolver: ProjectRevisionResolver):
        self._revision_resolver = revision_resolver

    def __call__(self, project_context: ProjectExecutionContext | None = None) -> list[Any]:
        return build_project_tools(
            project_context,
            revision_resolver=self._revision_resolver,
        )


def build_host_tools() -> list[Any]:
    """Create non-database Tools available with or without a Project."""

    from ..rag.rag_tool import RAGIndexTool, RAGReindexTool, RAGSearchTool
    from ..tools.calculator_tool import CalculatorTool
    from ..tools.chart_tool import ChartTool
    from ..tools.file_tool import FileListTool, FileReadTool
    from ..tools.python_tool import PythonTool
    from ..tools.search_tool import SearchTool

    return [
        CalculatorTool(),
        FileReadTool(),
        FileListTool(),
        PythonTool(),
        SearchTool(),
        ChartTool(),
        RAGSearchTool(),
        RAGIndexTool(),
        RAGReindexTool(),
    ]


def build_project_tools(
    project_context: ProjectExecutionContext | None = None,
    *,
    revision_resolver: ProjectRevisionResolver | None = None,
) -> list[Any]:
    """Create host Tools plus revision-bound data Tools when a Project is frozen."""

    tools = build_host_tools()
    if project_context is None:
        return tools
    if revision_resolver is None:
        raise ProjectToolBindingError("Project revision resolver is required")

    runtime = _resolve_project_runtime(project_context, revision_resolver)
    from ..tools.project_data_tools import (
        ProjectDescribeTableTool,
        ProjectListTablesTool,
        ProjectSQLQueryTool,
    )

    return [
        ProjectListTablesTool(
            runtime,
            project_id=project_context.project_id,
            revision_id=project_context.revision_id,
        ),
        ProjectDescribeTableTool(
            runtime,
            project_id=project_context.project_id,
            revision_id=project_context.revision_id,
        ),
        ProjectSQLQueryTool(
            runtime,
            project_id=project_context.project_id,
            revision_id=project_context.revision_id,
        ),
        *tools,
    ]


def _resolve_project_runtime(
    context: ProjectExecutionContext,
    resolver: ProjectRevisionResolver,
) -> ProjectQueryRuntime:
    try:
        resolved = resolver(context.revision_id)
    except Exception as exc:
        raise ProjectToolBindingError("Project revision could not be resolved") from exc
    if not isinstance(resolved, tuple) or len(resolved) != 3:
        raise ProjectToolBindingError("Project revision resolver returned an invalid result")
    database_path, catalog_path, metadata = resolved
    if not isinstance(metadata, Mapping):
        raise ProjectToolBindingError("Project revision metadata is invalid")

    try:
        runtime = ProjectQueryRuntime(database_path, catalog_path)
        catalog_text = runtime.catalog_path.read_text(encoding="utf-8")
        catalog = json.loads(catalog_text)
    except Exception as exc:
        raise ProjectToolBindingError("Project revision files are unavailable or invalid") from exc

    _validate_revision_binding(context, metadata, catalog, catalog_text)
    return runtime


def _validate_revision_binding(
    context: ProjectExecutionContext,
    metadata: Mapping[str, Any],
    catalog: Any,
    catalog_text: str,
) -> None:
    if not isinstance(catalog, dict):
        raise ProjectToolBindingError("Project catalog identity is invalid")
    metadata_revision_id = str(metadata.get("revision_id") or metadata.get("id") or "")
    expected_metadata = {
        "project_id": context.project_id,
        "revision_id": context.revision_id,
        "revision_hash": context.revision_hash,
        "catalog_hash": context.catalog_hash,
    }
    actual_metadata = {
        "project_id": str(metadata.get("project_id") or ""),
        "revision_id": metadata_revision_id,
        "revision_hash": str(metadata.get("revision_hash") or ""),
        "catalog_hash": str(metadata.get("catalog_hash") or ""),
    }
    if actual_metadata != expected_metadata:
        raise ProjectToolBindingError("Resolved Project revision metadata does not match the snapshot")
    if str(metadata.get("status") or "") not in {"ready", "ready_with_warnings", "empty"}:
        raise ProjectToolBindingError("Resolved Project revision is not ready")

    actual_catalog_hash = hashlib.sha256(catalog_text.encode("utf-8")).hexdigest()
    table_names = tuple(
        str(table.get("name") or "")
        for table in catalog.get("tables", ())
        if isinstance(table, dict) and str(table.get("name") or "")
    )
    actual_revision_hash = hashlib.sha256(
        ("%s:%s" % (catalog.get("source_fingerprint") or "", actual_catalog_hash)).encode("utf-8")
    ).hexdigest()
    if (
        str(catalog.get("project_id") or "") != context.project_id
        or str(catalog.get("revision_id") or "") != context.revision_id
        or str(catalog.get("root_fingerprint") or "") != context.root_fingerprint
        or str(catalog.get("engine") or "") != context.engine
        or actual_catalog_hash != context.catalog_hash
        or actual_revision_hash != context.revision_hash
        or sorted(table_names, key=str.casefold)
        != sorted(context.table_names, key=str.casefold)
    ):
        raise ProjectToolBindingError("Resolved Project catalog does not match the snapshot")


def tool_output_is_error(output: str) -> bool:
    return bool(_TOOL_ERROR_PREFIX.search(output))


__all__ = [
    "ProjectRevisionResolver",
    "ProjectToolBindingError",
    "ProjectToolFactory",
    "RevisionResolverResult",
    "build_host_tools",
    "build_project_tools",
    "tool_output_is_error",
]
