"""End-to-end API contracts for folder-backed Project data analysis."""

from __future__ import annotations

import json
import time
from concurrent.futures import Future
from pathlib import Path

from fastapi.testclient import TestClient

from src.agent.runtime import RuntimeEvent
from src.agent.tool_adapter import ProjectToolFactory
from src.api.app import create_app
from src.harness.contracts import ProjectExecutionContext


class ImmediateExecutor:
    def submit(self, function, *args, **kwargs):
        future = Future()
        try:
            future.set_result(function(*args, **kwargs))
        except Exception as exc:  # pragma: no cover - mirrors Executor behavior
            future.set_exception(exc)
        return future


class CompletingRuntime:
    def stream(self, **_kwargs):
        yield RuntimeEvent("completed", {"response": "analysis complete", "trace": {}})


def _write_olist_fixture(root: Path) -> None:
    root.mkdir()
    (root / "customers.csv").write_text(
        "customer_id,city\nc1,Hangzhou\nc2,Shanghai\n",
        encoding="utf-8",
    )
    (root / "orders.csv").write_text(
        "order_id,customer_id\no1,c1\no2,c1\no3,c2\n",
        encoding="utf-8",
    )
    (root / "order_items.csv").write_text(
        "order_id,price\no1,10\no2,20\no3,7\n",
        encoding="utf-8",
    )


def _wait_for_project(client: TestClient, project_id: str, *statuses: str) -> dict:
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        response = client.get("/api/projects/%s" % project_id)
        assert response.status_code == 200
        project = response.json()
        if project["scan_status"] in statuses:
            return project
        time.sleep(0.02)
    raise AssertionError("Project scan did not reach %s" % (statuses,))


def test_open_folder_catalog_and_project_run_share_one_frozen_revision(tmp_path: Path) -> None:
    root = tmp_path / "olist"
    _write_olist_fixture(root)
    app = create_app(
        str(tmp_path / "app-data" / "agent.db"),
        project_data_root=tmp_path / "app-data",
        runtime=CompletingRuntime(),
        executor=ImmediateExecutor(),
    )

    with TestClient(app) as client:
        opened = client.post("/api/projects/open", json={"root_path": str(root)})
        assert opened.status_code == 201
        project_id = opened.json()["id"]
        project = _wait_for_project(client, project_id, "ready", "ready_with_warnings")

        reopened = client.post("/api/projects/open", json={"root_path": str(root)})
        assert reopened.status_code == 201
        assert reopened.json()["id"] == project_id

        catalog_response = client.get("/api/projects/%s/catalog" % project_id)
        assert catalog_response.status_code == 200
        catalog = catalog_response.json()
        assert {table["name"] for table in catalog["tables"]} == {
            "customers",
            "orders",
            "order_items",
        }
        assert project["table_count"] == 3
        table = client.get("/api/projects/%s/tables/orders" % project_id)
        assert table.status_code == 200
        assert table.json()["name"] == "orders"
        assert table.json()["relationships"]

        thread = client.post(
            "/api/threads",
            json={"title": "分析销售", "project_id": project_id},
        ).json()
        started = client.post(
            "/api/threads/%s/turns" % thread["id"],
            json={"input": "按城市统计销售额"},
        )
        assert started.status_code == 202
        run_id = started.json()["run"]["id"]

    persisted = app.state.store.get_execution_snapshot(run_id)
    snapshot = persisted["snapshot"]
    context_record = snapshot["project_context"]
    assert context_record["project_id"] == project_id
    assert context_record["revision_id"] == project["active_revision_id"]
    assert len(context_record["revision_hash"]) == 64
    assert {"list_tables", "describe_table", "sql_query"}.issubset(
        {tool["name"] for tool in snapshot["tools"]}
    )
    run = app.state.store.get_run(run_id)
    assert run["project_id"] == project_id
    assert run["project_revision_id"] == context_record["revision_id"]

    context = ProjectExecutionContext(
        project_id=context_record["project_id"],
        root_fingerprint=context_record["root_fingerprint"],
        revision_id=context_record["revision_id"],
        revision_hash=context_record["revision_hash"],
        catalog_hash=context_record["catalog_hash"],
        engine=context_record["engine"],
        table_names=tuple(context_record["table_names"]),
    )
    tools = {
        tool.name: tool
        for tool in ProjectToolFactory(app.state.project_service.resolve_revision)(context)
    }
    result = json.loads(
        tools["sql_query"].execute(
            sql="""
            SELECT c.city, sum(i.price) AS revenue
            FROM customers c
            JOIN orders o USING (customer_id)
            JOIN order_items i USING (order_id)
            GROUP BY c.city
            ORDER BY c.city
            """
        )
    )
    assert result["rows"] == [["Hangzhou", 30], ["Shanghai", 7]]


def test_recent_thread_snapshot_has_no_implicit_demo_database(tmp_path: Path) -> None:
    app = create_app(
        str(tmp_path / "agent.db"),
        project_data_root=tmp_path,
        runtime=CompletingRuntime(),
        executor=ImmediateExecutor(),
    )
    with TestClient(app) as client:
        thread = client.post("/api/threads", json={"title": "Recent"}).json()
        started = client.post(
            "/api/threads/%s/turns" % thread["id"],
            json={"input": "普通对话"},
        )
        assert started.status_code == 202
        run_id = started.json()["run"]["id"]

    snapshot = app.state.store.get_execution_snapshot(run_id)["snapshot"]
    names = {tool["name"] for tool in snapshot["tools"]}
    assert snapshot["project_context"] is None
    assert names.isdisjoint({"sql_query", "csv_import", "list_tables", "describe_table"})
