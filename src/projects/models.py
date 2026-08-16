"""Public data contracts for folder-backed Projects."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any


@dataclass(frozen=True)
class ProjectRootIdentity:
    """Canonical host identity for one user-selected Project folder."""

    canonical_path: Path
    path_key: str
    fingerprint: str
    device: int | None
    inode: int | None


@dataclass(frozen=True)
class ScanLimits:
    """Hard limits for recursive discovery, import, and profiling."""

    max_files: int = 2_000
    max_file_bytes: int = 512 * 1024 * 1024
    max_total_bytes: int = 2 * 1024 * 1024 * 1024
    max_scan_seconds: float = 120.0
    max_profile_columns: int = 100
    preview_rows: int = 10
    relationship_sample_rows: int = 1_000
    max_relationship_comparisons: int = 100_000
    max_relationship_candidates: int = 500
    max_preview_cell_chars: int = 256

    def __post_init__(self) -> None:
        positive = {
            "max_files": self.max_files,
            "max_file_bytes": self.max_file_bytes,
            "max_total_bytes": self.max_total_bytes,
            "max_scan_seconds": self.max_scan_seconds,
            "max_profile_columns": self.max_profile_columns,
            "preview_rows": self.preview_rows,
            "relationship_sample_rows": self.relationship_sample_rows,
            "max_relationship_comparisons": self.max_relationship_comparisons,
            "max_relationship_candidates": self.max_relationship_candidates,
            "max_preview_cell_chars": self.max_preview_cell_chars,
        }
        invalid = [name for name, value in positive.items() if value <= 0]
        if invalid:
            raise ValueError("Scan limits must be positive: %s" % ", ".join(invalid))


@dataclass(frozen=True)
class QueryLimits:
    """Resource and result limits for one Project-bound SQL query."""

    timeout_seconds: float = 10.0
    memory_limit: str = "256MB"
    max_threads: int = 2
    max_rows: int = 200
    max_output_bytes: int = 1_000_000

    def __post_init__(self) -> None:
        if self.timeout_seconds <= 0:
            raise ValueError("timeout_seconds must be positive")
        if self.max_threads <= 0:
            raise ValueError("max_threads must be positive")
        if self.max_rows <= 0:
            raise ValueError("max_rows must be positive")
        if self.max_output_bytes <= 0:
            raise ValueError("max_output_bytes must be positive")
        if not self.memory_limit.strip():
            raise ValueError("memory_limit must not be empty")


@dataclass(frozen=True)
class ProjectRevision:
    """One atomically promoted, immutable Project data revision."""

    project_id: str
    revision_id: str
    status: str
    scan_status: str
    root_identity: ProjectRootIdentity
    source_fingerprint: str
    catalog_hash: str
    revision_hash: str
    directory: Path
    database_path: Path
    catalog_path: Path
    file_count: int
    table_count: int
    row_count: int
    warning_count: int


@dataclass(frozen=True)
class QueryResult:
    """Bounded, structured result returned by the read-only query runtime."""

    columns: tuple[str, ...]
    rows: tuple[tuple[Any, ...], ...]
    truncated: bool
    truncation_reason: str | None
    returned_rows: int
    output_bytes: int

    def to_dict(self) -> dict[str, Any]:
        return {
            "columns": list(self.columns),
            "rows": [list(row) for row in self.rows],
            "truncated": self.truncated,
            "truncation_reason": self.truncation_reason,
            "returned_rows": self.returned_rows,
            "output_bytes": self.output_bytes,
        }


class ProjectDataError(RuntimeError):
    """Base error for Project folder ingestion and querying."""


class InvalidProjectRootError(ProjectDataError):
    """The selected Project root is missing, unreadable, or not a directory."""


class ScanLimitExceeded(ProjectDataError):
    """The scanner stopped before exceeding a configured hard limit."""


class SourceChangedError(ProjectDataError):
    """A source file changed while an immutable revision was being built."""


class RevisionBuildError(ProjectDataError):
    """No safe queryable revision could be promoted."""


class ProjectQueryError(ProjectDataError):
    """Base error for Project-bound SQL execution."""


class QueryRejectedError(ProjectQueryError):
    """The submitted SQL is outside the read-only query contract."""


class QueryExecutionError(ProjectQueryError):
    """DuckDB rejected or failed a validated read-only query."""
