"""ProjectService orchestration tests using the real engine and Store."""

from __future__ import annotations

from concurrent.futures import Future
from pathlib import Path
from typing import Any, Callable

from src.projects import ProjectService
from src.sessions.store import SessionStore


class DeferredExecutor:
    def __init__(self) -> None:
        self.tasks: list[tuple[Future[Any], Callable[..., Any], tuple[Any, ...]]] = []

    def submit(self, function: Callable[..., Any], *args: Any) -> Future[Any]:
        future: Future[Any] = Future()
        self.tasks.append((future, function, args))
        return future

    def run_next(self) -> None:
        future, function, args = self.tasks.pop(0)
        try:
            future.set_result(function(*args))
        except Exception as exc:  # pragma: no cover - surfaced through Project status
            future.set_exception(exc)


def test_service_builds_revision_and_resolves_frozen_query_runtime(tmp_path: Path) -> None:
    root = tmp_path / "olist"
    root.mkdir()
    (root / "orders.csv").write_text("order_id,total\no1,10\no2,20\n", encoding="utf-8")
    store = SessionStore(str(tmp_path / "agent.db"))
    executor = DeferredExecutor()
    service = ProjectService(store, tmp_path / "app-data", executor=executor)

    opening = service.open_folder(root)
    assert opening["scan_status"] == "scanning"
    executor.run_next()

    ready = store.get_project(opening["id"])
    revision = store.get_project_revision(ready["active_revision_id"])
    runtime = service.query_runtime(
        project_id=ready["id"],
        revision_id=revision["id"],
        catalog_hash=revision["catalog_hash"],
        revision_hash=revision["revision_hash"],
    )
    assert ready["scan_status"] == "ready"
    assert runtime.query("SELECT sum(total) FROM orders").rows == ((30,),)


def test_service_preserves_empty_status_when_unchanged_folder_is_rescanned(tmp_path: Path) -> None:
    root = tmp_path / "empty"
    root.mkdir()
    (root / "README.txt").write_text("no tables", encoding="utf-8")
    store = SessionStore(str(tmp_path / "agent.db"))
    executor = DeferredExecutor()
    service = ProjectService(store, tmp_path / "app-data", executor=executor)

    opening = service.open_folder(root)
    executor.run_next()
    assert store.get_project(opening["id"])["scan_status"] == "empty"

    rescanning = service.rescan(opening["id"])
    assert rescanning["scan_status"] == "scanning"
    executor.run_next()
    assert store.get_project(opening["id"])["scan_status"] == "empty"
