"""Focused contracts for Project-bound data Tools and their shared factory."""

from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path

import pytest

from src.agent.runtime import OpenAIAgentsRuntime
from src.agent.tool_adapter import (
    ProjectToolBindingError,
    ProjectToolFactory,
    build_project_tools,
)
from src.harness.contracts import ProjectExecutionContext, TurnRequest
from src.harness.execution_snapshot import build_execution_snapshot
from src.projects import ProjectDataEngine, QueryRejectedError
from src.skills import SkillRegistry
from src.tools.project_data_tools import ProjectSQLQueryTool


class EmptyResult:
    interruptions = []
    final_output = "project tools verified"
    run_loop_exception = None

    async def stream_events(self):
        if False:  # pragma: no cover - keeps this an async generator
            yield None


class CapturingRunner:
    calls: list[dict] = []

    @classmethod
    def run_streamed(cls, agent, run_input, **kwargs):
        cls.calls.append({"agent": agent, "run_input": run_input, "kwargs": kwargs})
        return EmptyResult()


def _project_fixture(tmp_path: Path):
    root = tmp_path / "olist"
    root.mkdir()
    (root / "customers.csv").write_text(
        "customer_id,city\nc1,Hangzhou\nc2,Shanghai\n",
        encoding="utf-8",
    )
    (root / "orders.csv").write_text(
        "order_id,customer_id,total\no1,c1,10\no2,c2,20\n",
        encoding="utf-8",
    )
    revision = ProjectDataEngine(tmp_path / "app-data").build_revision(
        "prj_olist",
        root,
        revision_id="rev_olist_v1",
    )
    catalog = json.loads(revision.catalog_path.read_text(encoding="utf-8"))
    context = ProjectExecutionContext(
        project_id=revision.project_id,
        root_fingerprint=revision.root_identity.fingerprint,
        revision_id=revision.revision_id,
        revision_hash=revision.revision_hash,
        catalog_hash=revision.catalog_hash,
        engine="duckdb",
        table_names=tuple(table["name"] for table in catalog["tables"]),
    )
    calls: list[str] = []

    def resolve(revision_id: str):
        calls.append(revision_id)
        return (
            revision.database_path,
            revision.catalog_path,
            {
                "id": revision.revision_id,
                "project_id": revision.project_id,
                "status": revision.status,
                "revision_hash": revision.revision_hash,
                "catalog_hash": revision.catalog_hash,
            },
        )

    return context, resolve, calls


def _snapshot(tools, context: ProjectExecutionContext):
    return build_execution_snapshot(
        harness_version="0.2.0",
        event_schema_version="1",
        base_instructions="Project Tool contract test",
        base_instructions_version="project-tools-v1",
        provider="openai",
        model="gpt-test",
        skill_registry=SkillRegistry([]),
        tools=tools,
        policy_profile={"name": "test", "version": "1"},
        sandbox_profile={"name": "test", "version": "1", "enforceable_dimensions": []},
        context_limits={"max_characters": 1000},
        loop_limits={"max_turns": 3},
        project_context=context,
    )


def test_recent_tools_never_include_an_implicit_database():
    tools = build_project_tools(None)
    names = {tool.name for tool in tools}

    assert "calculator" in names
    assert names.isdisjoint({"sql_query", "csv_import", "list_tables", "describe_table"})


def test_project_factory_exposes_only_revision_bound_data_tools(tmp_path: Path):
    context, resolver, calls = _project_fixture(tmp_path)
    tools = ProjectToolFactory(resolver)(context)
    by_name = {tool.name: tool for tool in tools}

    assert calls == [context.revision_id]
    assert {"list_tables", "describe_table", "sql_query"}.issubset(by_name)
    assert "csv_import" not in by_name
    assert isinstance(by_name["sql_query"], ProjectSQLQueryTool)

    listed = json.loads(by_name["list_tables"].execute())
    described = json.loads(by_name["describe_table"].execute(table_name="orders"))
    queried = json.loads(
        by_name["sql_query"].execute(
            sql="SELECT customer_id, sum(total) AS total FROM orders GROUP BY customer_id ORDER BY customer_id"
        )
    )

    assert listed["ok"] is True
    assert listed["revision_id"] == context.revision_id
    assert {table["name"] for table in listed["tables"]} == {"customers", "orders"}
    assert described["table"]["name"] == "orders"
    assert queried["columns"] == ["customer_id", "total"]
    assert queried["rows"] == [["c1", 10], ["c2", 20]]
    assert queried["truncated"] is False
    assert str(tmp_path) not in json.dumps(
        {"listed": listed, "described": described, "queried": queried},
        ensure_ascii=False,
    )

    with pytest.raises(QueryRejectedError):
        by_name["sql_query"].execute(sql="DELETE FROM orders")


def test_project_factory_fails_closed_on_missing_or_mismatched_binding(tmp_path: Path):
    context, resolver, _calls = _project_fixture(tmp_path)

    with pytest.raises(ProjectToolBindingError, match="resolver is required"):
        build_project_tools(context)
    with pytest.raises(ProjectToolBindingError, match="does not match"):
        ProjectToolFactory(resolver)(replace(context, catalog_hash="f" * 64))


def test_snapshot_and_runtime_share_stable_project_tool_contracts(tmp_path: Path):
    context, resolver, _calls = _project_fixture(tmp_path)
    factory = ProjectToolFactory(resolver)
    first = _snapshot(factory(context), context)
    second = _snapshot(factory(context), context)

    assert first.snapshot_hash == second.snapshot_hash
    first.verify_tools(factory(context), reject_unexpected=True)

    CapturingRunner.calls.clear()
    runtime = OpenAIAgentsRuntime(
        runner=CapturingRunner,
        run_state_class=object,
        tool_factory=factory,
    )
    events = list(
        runtime.execute(
            TurnRequest(
                thread_id="thread_project_tools",
                history=[],
                prompt="list the Project tables",
                approved_tools=set(),
                execution_snapshot=json.loads(first.canonical_payload_json),
                execution_snapshot_hash=first.snapshot_hash,
            )
        )
    )

    assert events[-1].type == "completed"
    agent_tool_names = {tool.name for tool in CapturingRunner.calls[-1]["agent"].tools}
    assert {"activate_skill", "list_tables", "describe_table", "sql_query"}.issubset(
        agent_tool_names
    )
