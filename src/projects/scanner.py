"""Canonical Project identity and bounded, read-only folder scanning."""

from __future__ import annotations

import hashlib
import json
import os
import stat
import time
import unicodedata
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Iterable

from .models import (
    InvalidProjectRootError,
    ProjectRootIdentity,
    ScanLimitExceeded,
    ScanLimits,
    SourceChangedError,
)


SUPPORTED_FORMATS = {".csv": "csv", ".parquet": "parquet"}
SKIPPED_DIRECTORIES = {
    ".git",
    ".hg",
    ".svn",
    ".cache",
    ".idea",
    ".vscode",
    "__pycache__",
    "node_modules",
}


def canonical_json(value: object) -> str:
    """Serialize a JSON value deterministically for hashing and persistence."""

    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def sha256_text(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def canonicalize_project_root(root: str | Path) -> ProjectRootIdentity:
    """Resolve and fingerprint a user-selected Project directory."""

    candidate = Path(root).expanduser()
    try:
        canonical_path = candidate.resolve(strict=True)
        root_stat = canonical_path.stat()
    except (OSError, RuntimeError) as exc:
        raise InvalidProjectRootError("Project folder does not exist or cannot be resolved") from exc
    if not canonical_path.is_dir():
        raise InvalidProjectRootError("Project root must be a directory")
    if not os.access(canonical_path, os.R_OK | os.X_OK):
        raise InvalidProjectRootError("Project folder is not readable")

    normalized_path = unicodedata.normalize("NFC", str(canonical_path))
    path_key = os.path.normcase(normalized_path)
    identity_record = {
        "version": 1,
        "canonical_path": normalized_path,
        "device": getattr(root_stat, "st_dev", None),
        "inode": getattr(root_stat, "st_ino", None),
    }
    return ProjectRootIdentity(
        canonical_path=canonical_path,
        path_key=path_key,
        fingerprint=sha256_text(canonical_json(identity_record)),
        device=identity_record["device"],
        inode=identity_record["inode"],
    )


@dataclass(frozen=True)
class ScannedFile:
    """Host-only source record. ``absolute_path`` is never serialized to the catalog."""

    relative_path: str
    absolute_path: Path
    format: str
    size_bytes: int
    modified_ns: int
    content_hash: str | None
    import_status: str
    table_name: str | None = None
    error: str | None = None

    @property
    def is_import_candidate(self) -> bool:
        return self.format in {"csv", "parquet"} and self.import_status == "pending"

    def to_catalog_record(self) -> dict[str, object]:
        return {
            "relative_path": self.relative_path,
            "format": self.format,
            "size_bytes": self.size_bytes,
            "modified_ns": self.modified_ns,
            "content_hash": self.content_hash,
            "import_status": self.import_status,
            "table_name": self.table_name,
            "error": self.error,
        }


@dataclass(frozen=True)
class ScanWarning:
    code: str
    relative_path: str
    message: str

    def to_dict(self) -> dict[str, str]:
        return {
            "code": self.code,
            "relative_path": self.relative_path,
            "message": self.message,
        }


@dataclass(frozen=True)
class ProjectScan:
    root_identity: ProjectRootIdentity
    files: tuple[ScannedFile, ...]
    warnings: tuple[ScanWarning, ...]
    source_fingerprint: str

    @property
    def import_candidates(self) -> tuple[ScannedFile, ...]:
        return tuple(item for item in self.files if item.is_import_candidate)


class ProjectScanner:
    """Discover CSV and Parquet files without following filesystem links."""

    def __init__(self, limits: ScanLimits | None = None, *, excluded_roots: Iterable[Path] = ()):
        self.limits = limits or ScanLimits()
        self._excluded_roots = tuple(Path(path).expanduser().resolve() for path in excluded_roots)

    def scan(self, root: str | Path) -> ProjectScan:
        identity = canonicalize_project_root(root)
        deadline = time.monotonic() + self.limits.max_scan_seconds
        files: list[ScannedFile] = []
        warnings: list[ScanWarning] = []
        total_file_count = 0
        total_supported_bytes = 0

        for current_root, directory_names, file_names in os.walk(
            identity.canonical_path,
            topdown=True,
            followlinks=False,
        ):
            self._check_deadline(deadline)
            current_path = Path(current_root)
            kept_directories: list[str] = []
            for name in sorted(directory_names, key=str.casefold):
                path = current_path / name
                relative_path = _relative_posix(path, identity.canonical_path)
                if name.startswith(".") or name in SKIPPED_DIRECTORIES or self._is_excluded(path):
                    continue
                if path.is_symlink():
                    warnings.append(_symlink_warning(path, identity.canonical_path, relative_path))
                    continue
                kept_directories.append(name)
            directory_names[:] = kept_directories

            for name in sorted(file_names, key=str.casefold):
                self._check_deadline(deadline)
                if name.startswith("."):
                    continue
                total_file_count += 1
                if total_file_count > self.limits.max_files:
                    raise ScanLimitExceeded("Project contains more than %d visible files" % self.limits.max_files)

                path = current_path / name
                relative_path = _relative_posix(path, identity.canonical_path)
                if path.is_symlink():
                    warnings.append(_symlink_warning(path, identity.canonical_path, relative_path))
                    files.append(_ignored_link(path, relative_path))
                    continue

                try:
                    resolved = path.resolve(strict=True)
                    resolved.relative_to(identity.canonical_path)
                    file_stat = resolved.stat()
                except (OSError, RuntimeError, ValueError) as exc:
                    warnings.append(
                        ScanWarning("unreadable_file", relative_path, "File could not be safely resolved: %s" % type(exc).__name__)
                    )
                    continue
                if not stat.S_ISREG(file_stat.st_mode):
                    continue

                file_format = SUPPORTED_FORMATS.get(resolved.suffix.casefold(), "unsupported")
                if file_format == "unsupported":
                    files.append(
                        ScannedFile(
                            relative_path=relative_path,
                            absolute_path=resolved,
                            format=file_format,
                            size_bytes=file_stat.st_size,
                            modified_ns=file_stat.st_mtime_ns,
                            content_hash=None,
                            import_status="ignored",
                            error="unsupported file type",
                        )
                    )
                    continue
                if file_stat.st_size > self.limits.max_file_bytes:
                    message = "File exceeds the %d-byte per-file limit" % self.limits.max_file_bytes
                    files.append(
                        ScannedFile(
                            relative_path=relative_path,
                            absolute_path=resolved,
                            format=file_format,
                            size_bytes=file_stat.st_size,
                            modified_ns=file_stat.st_mtime_ns,
                            content_hash=None,
                            import_status="failed",
                            error=message,
                        )
                    )
                    warnings.append(ScanWarning("file_too_large", relative_path, message))
                    continue

                total_supported_bytes += file_stat.st_size
                if total_supported_bytes > self.limits.max_total_bytes:
                    raise ScanLimitExceeded(
                        "Supported Project data exceeds the %d-byte total limit" % self.limits.max_total_bytes
                    )
                content_hash = _hash_stable_file(resolved, file_stat, deadline)
                files.append(
                    ScannedFile(
                        relative_path=relative_path,
                        absolute_path=resolved,
                        format=file_format,
                        size_bytes=file_stat.st_size,
                        modified_ns=file_stat.st_mtime_ns,
                        content_hash=content_hash,
                        import_status="pending",
                    )
                )

        named_files = _assign_table_names(files)
        source_records = [
            {
                "relative_path": item.relative_path,
                "format": item.format,
                "size_bytes": item.size_bytes,
                "content_hash": item.content_hash,
            }
            for item in named_files
            if item.format in {"csv", "parquet"}
        ]
        source_records.sort(key=lambda item: str(item["relative_path"]).casefold())
        return ProjectScan(
            root_identity=identity,
            files=tuple(sorted(named_files, key=lambda item: item.relative_path.casefold())),
            warnings=tuple(sorted(warnings, key=lambda item: (item.relative_path.casefold(), item.code))),
            source_fingerprint=sha256_text(canonical_json({"version": 1, "files": source_records})),
        )

    def verify_unchanged(self, scan: ProjectScan) -> None:
        """Re-hash import candidates before promotion to freeze a real snapshot."""

        deadline = time.monotonic() + self.limits.max_scan_seconds
        for item in scan.import_candidates:
            try:
                if item.absolute_path.is_symlink():
                    raise SourceChangedError("Source file became a symlink during import: %s" % item.relative_path)
                resolved = item.absolute_path.resolve(strict=True)
                resolved.relative_to(scan.root_identity.canonical_path)
                if resolved != item.absolute_path:
                    raise SourceChangedError("Source file path changed during import: %s" % item.relative_path)
                current_stat = item.absolute_path.stat()
            except (OSError, RuntimeError, ValueError) as exc:
                raise SourceChangedError("Source file disappeared during import: %s" % item.relative_path) from exc
            current_hash = _hash_stable_file(item.absolute_path, current_stat, deadline)
            if current_hash != item.content_hash:
                raise SourceChangedError("Source file changed during import: %s" % item.relative_path)

    def _is_excluded(self, path: Path) -> bool:
        try:
            resolved = path.resolve()
        except (OSError, RuntimeError):
            return False
        return any(resolved == excluded or resolved.is_relative_to(excluded) for excluded in self._excluded_roots)

    @staticmethod
    def _check_deadline(deadline: float) -> None:
        if time.monotonic() > deadline:
            raise ScanLimitExceeded("Project scan exceeded its time limit")


def _assign_table_names(files: list[ScannedFile]) -> list[ScannedFile]:
    candidates = [item for item in files if item.is_import_candidate]
    grouped: dict[str, list[ScannedFile]] = {}
    for item in candidates:
        grouped.setdefault(_base_table_name(item.relative_path), []).append(item)

    assigned: dict[str, str] = {}
    for base_name, group in grouped.items():
        if len(group) == 1:
            assigned[group[0].relative_path] = base_name
            continue
        for item in group:
            suffix = hashlib.sha256(item.relative_path.encode("utf-8")).hexdigest()[:8]
            assigned[item.relative_path] = "%s_%s" % (base_name[:54].rstrip("_"), suffix)

    return [replace(item, table_name=assigned.get(item.relative_path, item.table_name)) for item in files]


def _base_table_name(relative_path: str) -> str:
    without_suffix = str(Path(relative_path).with_suffix(""))
    normalized = unicodedata.normalize("NFKD", without_suffix).encode("ascii", "ignore").decode("ascii")
    pieces: list[str] = []
    previous_was_separator = False
    for char in normalized.casefold():
        if char.isascii() and char.isalnum():
            pieces.append(char)
            previous_was_separator = False
        elif not previous_was_separator:
            pieces.append("_")
            previous_was_separator = True
    name = "".join(pieces).strip("_")
    if not name:
        name = "table_" + hashlib.sha256(relative_path.encode("utf-8")).hexdigest()[:8]
    if name[0].isdigit():
        name = "table_" + name
    return name[:63].rstrip("_")


def _relative_posix(path: Path, root: Path) -> str:
    return path.relative_to(root).as_posix()


def _hash_stable_file(path: Path, initial_stat: os.stat_result, deadline: float) -> str:
    digest = hashlib.sha256()
    descriptor: int | None = None
    try:
        flags = os.O_RDONLY
        if hasattr(os, "O_NOFOLLOW"):
            flags |= os.O_NOFOLLOW
        descriptor = os.open(path, flags)
        opened_stat = os.fstat(descriptor)
        if not stat.S_ISREG(opened_stat.st_mode):
            raise SourceChangedError("Source is no longer a regular file: %s" % path.name)
        if (initial_stat.st_dev, initial_stat.st_ino) != (opened_stat.st_dev, opened_stat.st_ino):
            raise SourceChangedError("Source file identity changed while opening: %s" % path.name)
        with os.fdopen(descriptor, "rb") as handle:
            descriptor = None
            while True:
                if time.monotonic() > deadline:
                    raise ScanLimitExceeded("Project scan exceeded its time limit")
                chunk = handle.read(1024 * 1024)
                if not chunk:
                    break
                digest.update(chunk)
            final_stat = os.fstat(handle.fileno())
    except OSError as exc:
        raise SourceChangedError("Source file could not be read safely: %s" % path.name) from exc
    finally:
        if descriptor is not None:
            os.close(descriptor)
    if (
        initial_stat.st_dev,
        initial_stat.st_ino,
        initial_stat.st_size,
        initial_stat.st_mtime_ns,
    ) != (
        final_stat.st_dev,
        final_stat.st_ino,
        final_stat.st_size,
        final_stat.st_mtime_ns,
    ):
        raise SourceChangedError("Source file changed while it was being read: %s" % path.name)
    return digest.hexdigest()


def _symlink_warning(path: Path, root: Path, relative_path: str) -> ScanWarning:
    try:
        target = path.resolve(strict=True)
        target.relative_to(root)
        message = "Symlinks are not imported"
        code = "symlink_ignored"
    except ValueError:
        message = "Symlink target escapes the Project root"
        code = "symlink_escape"
    except (OSError, RuntimeError):
        message = "Symlink target cannot be resolved"
        code = "broken_symlink"
    return ScanWarning(code, relative_path, message)


def _ignored_link(path: Path, relative_path: str) -> ScannedFile:
    try:
        link_stat = path.lstat()
        size_bytes = link_stat.st_size
        modified_ns = link_stat.st_mtime_ns
    except OSError:
        size_bytes = 0
        modified_ns = 0
    return ScannedFile(
        relative_path=relative_path,
        absolute_path=path,
        format=SUPPORTED_FORMATS.get(path.suffix.casefold(), "unsupported"),
        size_bytes=size_bytes,
        modified_ns=modified_ns,
        content_hash=None,
        import_status="ignored",
        error="symlinks are not imported",
    )


__all__ = [
    "ProjectScan",
    "ProjectScanner",
    "ScanWarning",
    "ScannedFile",
    "canonical_json",
    "canonicalize_project_root",
    "sha256_text",
]
