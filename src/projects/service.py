"""Application service for local-folder Projects and immutable data revisions."""

from __future__ import annotations

import json
import threading
from concurrent.futures import Future, ThreadPoolExecutor
from pathlib import Path
from typing import Any

from ..sessions.store import InvalidState, SessionStore, StoreNotFound
from .models import InvalidProjectRootError, ProjectDataError, ProjectRevision
from .query import ProjectQueryRuntime
from .revision import ProjectDataEngine
from .scanner import canonicalize_project_root, sha256_text


class ProjectService:
    """Own folder registration, scan scheduling, and revision resolution.

    The Store remains the source of truth for durable metadata.  This service
    owns only host-side work: resolving local paths, building DuckDB revisions,
    and coalescing concurrent scans for the same Project.
    """

    def __init__(
        self,
        store: SessionStore,
        app_data_root: str | Path,
        *,
        engine: ProjectDataEngine | None = None,
        executor: Any | None = None,
    ) -> None:
        self.store = store
        self.app_data_root = Path(app_data_root).expanduser().resolve()
        self.engine = engine or ProjectDataEngine(self.app_data_root)
        self._executor = executor or ThreadPoolExecutor(
            max_workers=2,
            thread_name_prefix="project-scan",
        )
        self._owns_executor = executor is None
        self._futures: dict[str, Future[Any]] = {}
        self._lock = threading.Lock()
        self._accepting_work = True

    def shutdown(self) -> None:
        with self._lock:
            self._accepting_work = False
        if self._owns_executor:
            self._executor.shutdown(wait=False, cancel_futures=True)

    def open_folder(self, root_path: str | Path) -> dict[str, Any]:
        identity = canonicalize_project_root(root_path)
        project = self.store.open_project(
            root_path=str(identity.canonical_path),
            root_path_key=identity.path_key,
            root_fingerprint=identity.fingerprint,
            display_name=identity.canonical_path.name,
            folder_name=identity.canonical_path.name,
        )
        return self.schedule_scan(str(project["id"]))

    def update_project(
        self,
        project_id: str,
        *,
        display_name: str | None = None,
        archived: bool | None = None,
    ) -> dict[str, Any]:
        if archived and self.scan_in_progress(project_id):
            raise InvalidState("Project scan is still running")
        return self.store.update_project(
            project_id,
            display_name=display_name,
            archived=archived,
        )

    def rescan(self, project_id: str) -> dict[str, Any]:
        project = self.store.get_project(project_id)
        try:
            identity = canonicalize_project_root(str(project["root_path"]))
        except InvalidProjectRootError:
            return self.store.mark_project_scan(
                project_id,
                "missing",
                error="Project folder is missing or unreadable",
            )
        if identity.path_key != str(project["root_path_key"]):
            raise InvalidState("Project folder binding changed; relocate the Project first")
        if identity.fingerprint != str(project["root_fingerprint"]):
            project = self.store.open_project(
                root_path=str(identity.canonical_path),
                root_path_key=identity.path_key,
                root_fingerprint=identity.fingerprint,
                display_name=str(project["display_name"]),
                folder_name=identity.canonical_path.name,
            )
        return self.schedule_scan(str(project["id"]))

    def relocate(self, project_id: str, root_path: str | Path) -> dict[str, Any]:
        if self.scan_in_progress(project_id):
            raise InvalidState("Project scan is still running")
        identity = canonicalize_project_root(root_path)
        project = self.store.relocate_project(
            project_id,
            root_path=str(identity.canonical_path),
            root_path_key=identity.path_key,
            root_fingerprint=identity.fingerprint,
            folder_name=identity.canonical_path.name,
        )
        return self.schedule_scan(str(project["id"]))

    def schedule_scan(self, project_id: str) -> dict[str, Any]:
        project = self.store.get_project(project_id)
        if bool(project.get("archived")):
            raise InvalidState("Project is archived")
        with self._lock:
            if not self._accepting_work:
                raise InvalidState("Project scanner is shutting down")
            existing = self._futures.get(project_id)
            if existing is not None and not existing.done():
                return self.store.get_project(project_id)
            self.store.mark_project_scan(project_id, "scanning")
            future = self._executor.submit(self._scan_project, project_id)
            self._futures[project_id] = future
        future.add_done_callback(
            lambda completed, bound_project_id=project_id: self._forget_scan(
                bound_project_id,
                completed,
            )
        )
        return self.store.get_project(project_id)

    def scan_in_progress(self, project_id: str) -> bool:
        with self._lock:
            future = self._futures.get(project_id)
            return future is not None and not future.done()

    def get_table(self, project_id: str, table_name: str) -> dict[str, Any]:
        catalog = self.store.get_project_catalog(project_id)
        for table in catalog.get("tables", ()):  # pragma: no branch - small catalog loop
            if isinstance(table, dict) and str(table.get("name")) == table_name:
                result = json.loads(json.dumps(table, ensure_ascii=False, default=str))
                result["relationships"] = [
                    relationship
                    for relationship in catalog.get("relationships", ())
                    if isinstance(relationship, dict)
                    and (
                        relationship.get("left_table") == table_name
                        or relationship.get("right_table") == table_name
                    )
                ]
                return result
        raise StoreNotFound("Project table not found")

    def query_runtime(
        self,
        *,
        project_id: str,
        revision_id: str,
        catalog_hash: str,
        revision_hash: str,
    ) -> ProjectQueryRuntime:
        revision = self.store.get_project_revision(revision_id)
        if str(revision.get("project_id")) != project_id:
            raise InvalidState("Project revision does not belong to the frozen Project")
        if str(revision.get("catalog_hash") or "") != catalog_hash:
            raise InvalidState("Project catalog no longer matches the frozen Run")
        persisted_revision_hash = str(revision.get("revision_hash") or "")
        if not persisted_revision_hash:
            persisted_revision_hash = sha256_text(
                "%s:%s"
                % (
                    str(revision.get("source_fingerprint") or ""),
                    str(revision.get("catalog_hash") or ""),
                )
            )
        if persisted_revision_hash != revision_hash:
            raise InvalidState("Project revision no longer matches the frozen Run")
        if str(revision.get("status")) not in {"ready", "ready_with_warnings", "empty"}:
            raise InvalidState("Project revision is not queryable")

        database_path = self._resolve_revision_database(
            project_id=project_id,
            revision_id=revision_id,
            stored_path=str(revision.get("database_path") or ""),
        )
        return ProjectQueryRuntime(database_path, database_path.with_name("catalog.json"))

    def resolve_revision(
        self,
        revision_id: str,
    ) -> tuple[Path, Path, dict[str, Any]]:
        """Resolve one persisted revision for the shared Project Tool factory."""

        revision = self.store.get_project_revision(revision_id)
        project_id = str(revision.get("project_id") or "")
        database_path = self._resolve_revision_database(
            project_id=project_id,
            revision_id=revision_id,
            stored_path=str(revision.get("database_path") or ""),
        )
        metadata = dict(revision)
        metadata["revision_id"] = revision_id
        if not metadata.get("revision_hash"):
            metadata["revision_hash"] = sha256_text(
                "%s:%s"
                % (
                    str(revision.get("source_fingerprint") or ""),
                    str(revision.get("catalog_hash") or ""),
                )
            )
        return database_path, database_path.with_name("catalog.json"), metadata

    def _scan_project(self, project_id: str) -> None:
        revision_record: dict[str, Any] | None = None
        try:
            project = self.store.get_project(project_id)
            root_path = str(project["root_path"])
            expected_root_fingerprint = str(project["root_fingerprint"])
            scan = self.engine.scan(root_path)
            if scan.root_identity.fingerprint != expected_root_fingerprint:
                raise InvalidState("Project folder identity changed during scan")

            active_source_fingerprint = str(project.get("source_fingerprint") or "")
            if project.get("active_revision_id") and scan.source_fingerprint == active_source_fingerprint:
                if int(project.get("table_count") or 0) == 0:
                    status = "empty"
                elif int(project.get("warning_count") or 0) > 0:
                    status = "ready_with_warnings"
                else:
                    status = "ready"
                self.store.mark_project_scan(
                    project_id,
                    status,
                )
                return

            revision_record = self.store.create_project_revision(project_id)
            revision = self.engine.build_revision(
                project_id,
                root_path,
                revision_id=str(revision_record["id"]),
                scan=scan,
            )
            if revision.root_identity.fingerprint != expected_root_fingerprint:
                raise InvalidState("Project folder identity changed while building its revision")
            catalog = json.loads(revision.catalog_path.read_text(encoding="utf-8"))
            database_path = revision.database_path.relative_to(self.app_data_root).as_posix()
            self._finish_revision(
                revision,
                database_path=database_path,
                catalog=catalog,
                expected_root_fingerprint=expected_root_fingerprint,
            )
        except InvalidProjectRootError:
            self.store.mark_project_scan(
                project_id,
                "missing",
                error="Project folder is missing or unreadable",
            )
        except Exception as exc:
            message = _safe_project_error(exc)
            if revision_record is not None:
                try:
                    self.store.finish_project_revision(
                        str(revision_record["id"]),
                        status="failed",
                        source_fingerprint="failed:%s" % revision_record["id"],
                        catalog_hash="",
                        revision_hash="",
                        database_path="",
                        catalog={},
                        error=message,
                    )
                    return
                except Exception:
                    pass
            self.store.mark_project_scan(project_id, "error", error=message)

    def _finish_revision(
        self,
        revision: ProjectRevision,
        *,
        database_path: str,
        catalog: dict[str, Any],
        expected_root_fingerprint: str,
    ) -> None:
        self.store.finish_project_revision(
            revision.revision_id,
            status="ready" if revision.status == "empty" else revision.status,
            source_fingerprint=revision.source_fingerprint,
            catalog_hash=revision.catalog_hash,
            revision_hash=revision.revision_hash,
            database_path=database_path,
            catalog=catalog,
            expected_root_fingerprint=expected_root_fingerprint,
        )

    def _resolve_revision_database(
        self,
        *,
        project_id: str,
        revision_id: str,
        stored_path: str,
    ) -> Path:
        if not stored_path:
            raise InvalidState("Project revision has no database")
        value = Path(stored_path).expanduser()
        candidate = value if value.is_absolute() else self.app_data_root / value
        try:
            resolved = candidate.resolve(strict=True)
            expected_root = (
                self.app_data_root / "projects" / project_id / "revisions" / revision_id
            ).resolve(strict=True)
            resolved.relative_to(expected_root)
        except (OSError, RuntimeError, ValueError) as exc:
            raise InvalidState("Project revision storage is missing or invalid") from exc
        if resolved != expected_root / "data.duckdb" or not resolved.is_file():
            raise InvalidState("Project revision storage is not canonical")
        return resolved

    def _forget_scan(self, project_id: str, future: Future[Any]) -> None:
        with self._lock:
            if self._futures.get(project_id) is future:
                self._futures.pop(project_id, None)


def _safe_project_error(exc: Exception) -> str:
    if isinstance(exc, ProjectDataError):
        message = str(exc)
    elif isinstance(exc, InvalidState):
        message = str(exc)
    else:
        message = "%s: %s" % (type(exc).__name__, exc)
    return " ".join(message.split())[:500] or "Project scan failed"


__all__ = ["ProjectService"]
