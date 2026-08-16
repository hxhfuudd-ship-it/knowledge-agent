"""Focused tests for the durable desktop Agent API and SDK runtime seam."""

from __future__ import annotations

import base64
import json
from concurrent.futures import Future
from importlib.metadata import version
from pathlib import Path
from types import SimpleNamespace

from fastapi.testclient import TestClient
import pytest

from src.agent.runtime import (
    OpenAIAgentsRuntime,
    RuntimeEvent,
    _activate_skill_context,
    _active_skill_names,
    _active_tool_names,
    _artifact_from_tool_call,
    _configured_sdk_model,
    _context_from_state_json,
    _explicit_skill_names,
    _new_skill_context,
    _sources_from_tool_call,
    runtime_failure_details,
)
from src.api.app import _runtime_configuration, create_app
from src.api.server import build_parser
from src.sessions.store import SessionStore
from src.tools.base import ToolPolicy


PROJECT_ROOT = Path(__file__).parent.parent
PLUGINS_DIR = PROJECT_ROOT / "plugins"
HOST_SKILLS_DIR = PROJECT_ROOT / "skills"


class ImmediateExecutor:
    def submit(self, function, *args, **kwargs):
        future = Future()
        try:
            future.set_result(function(*args, **kwargs))
        except Exception as exc:  # pragma: no cover - mirrors Executor behavior
            future.set_exception(exc)
        return future


class ManualExecutor:
    def __init__(self):
        self.tasks = []

    def submit(self, function, *args, **kwargs):
        future = Future()
        self.tasks.append((future, function, args, kwargs))
        return future


class FailingExecutor:
    def submit(self, function, *args, **kwargs):
        raise RuntimeError("executor unavailable")


class CompletingRuntime:
    def __init__(self):
        self.prompts = []
        self.histories = []

    def stream(
        self,
        *,
        thread_id,
        history,
        prompt,
        approved_tools,
        resume_state=None,
        approval_decisions=None,
        cancel_requested=None,
    ):
        assert thread_id.startswith("thr_")
        assert not resume_state
        assert not approval_decisions
        assert not (cancel_requested and cancel_requested())
        self.prompts.append(prompt)
        self.histories.append(history)
        yield RuntimeEvent("output_text_delta", {"delta": "答案"})
        yield RuntimeEvent(
            "tool_completed",
            {
                "id": "call_rag",
                "tool_call_id": "call_rag",
                "name": "rag_search",
                "tool": "rag_search",
                "input": {"query": prompt},
                "output": "source=rules.md chunk_id=c1 score=0.91 citation=rules.md#c1",
                "success": True,
                "status": "completed",
            },
        )
        yield RuntimeEvent(
            "source",
            {
                "id": "rules.md:c1",
                "title": "rules.md",
                "citation": "rules.md#c1",
                "score": 0.91,
            },
        )
        yield RuntimeEvent(
            "artifact",
            {
                "kind": "chart",
                "name": "sales.png",
                "path": "/tmp/sales.png",
                "metadata": {"source": "test"},
            },
        )
        yield RuntimeEvent(
            "completed",
            {
                "response": "答案完成",
                "skill": "data-analysis",
                "model": "fake-model",
                "trace": {
                    "trace_id": "trace_test",
                    "summary": {
                        "llm_calls": 1,
                        "tool_calls": 1,
                        "tool_errors": 0,
                        "tokens": {"input_tokens": 10, "output_tokens": 5, "total_tokens": 15},
                    },
                    "spans": [],
                },
            },
        )


class RoutingEventsRuntime:
    def stream(
        self,
        *,
        thread_id,
        history,
        prompt,
        approved_tools,
        resume_state=None,
        approval_decisions=None,
        cancel_requested=None,
    ):
        yield RuntimeEvent("skill_selected", {"name": "doc_qa", "skill": "doc_qa"})
        # Compatibility payloads that only identify the current agent are not
        # handoffs and must not appear as execution steps.
        yield RuntimeEvent("agent_updated", {"agent": "Knowledge Agent"})
        yield RuntimeEvent(
            "agent_updated",
            {
                "agent": "Research Agent",
                "from": "Knowledge Agent",
                "to": "Research Agent",
                "handoff": True,
                "handoff_index": 1,
            },
        )
        yield RuntimeEvent(
            "completed",
            {"response": "路由完成", "skill": "doc_qa", "model": "fake-model", "trace": {}},
        )


class ApprovalBatchRuntime:
    approval_mode = "run_state"

    def __init__(self, item_count=2):
        self.item_count = item_count
        self.calls = []

    def stream(
        self,
        *,
        thread_id,
        history,
        prompt,
        approved_tools,
        resume_state=None,
        approval_decisions=None,
        cancel_requested=None,
    ):
        self.calls.append(
            {
                "approved_tools": set(approved_tools),
                "resume_state": resume_state,
                "approval_decisions": approval_decisions or {},
            }
        )
        if not resume_state:
            items = [
                {
                    "tool_call_id": "call_%d" % index,
                    "tool": "python_exec" if index == 0 else "csv_import",
                    "input": {"index": index},
                    "reason": "高风险写操作",
                    "risk_level": "high",
                }
                for index in range(self.item_count)
            ]
            yield RuntimeEvent(
                "approvals_required",
                {"items": items, "runtime_state": {"checkpoint": "sdk-state"}},
            )
            return
        assert len(approval_decisions or {}) == self.item_count
        yield RuntimeEvent("completed", {"response": "审批结果已交回模型", "trace": {}})


def test_thread_run_events_and_artifacts_are_persisted(tmp_path):
    database_path = tmp_path / "agent.db"
    attachment_root = tmp_path / "uploads"
    runtime = CompletingRuntime()
    attachment_bytes = b"region,gmv\nEast,12\n"
    app = create_app(
        str(database_path),
        attachment_root=str(attachment_root),
        runtime=runtime,
        executor=ImmediateExecutor(),
    )

    with TestClient(app) as client:
        health = client.get("/api/health").json()
        assert health["status"] == "ok"
        assert health["runtime"] == "openai-agents"
        assert health["agent_ready"] is True
        assert health["dispatcher_ready"] is True
        assert health["dispatcher_status"] == "ready"
        thread = client.post("/api/threads", json={"title": "销售分析"}).json()
        message = client.post(
            "/api/threads/%s/messages" % thread["id"],
            json={
                "content": "分析销售趋势",
                "attachments": [
                    {
                        "id": "file_1",
                        "name": "sales.csv",
                        "size": len(attachment_bytes),
                        "type": "text/csv",
                        "content_base64": base64.b64encode(attachment_bytes).decode("ascii"),
                    }
                ],
            },
        ).json()
        run_response = client.post(
            "/api/threads/%s/runs" % thread["id"],
            json={"message_id": message["id"]},
        )
        assert run_response.status_code == 202
        run_id = run_response.json()["id"]

        run = client.get("/api/runs/%s" % run_id).json()
        assert run["status"] == "completed"
        assert run["skill"] == "data-analysis"
        assert run["trace"]["summary"]["tokens"]["total_tokens"] == 15
        assert run["tool_calls"][0]["name"] == "rag_search"
        assert run["sources"][0]["citation"] == "rules.md#c1"
        assert run["artifacts"][0]["name"] == "sales.png"

        messages = client.get("/api/threads/%s/messages" % thread["id"]).json()["items"]
        assert [item["role"] for item in messages] == ["user", "assistant"]
        assert messages[0]["attachments"][0]["name"] == "sales.csv"
        assert "content_base64" not in messages[0]["attachments"][0]
        assert (attachment_root / messages[0]["attachments"][0]["path"]).read_bytes() == attachment_bytes
        assert messages[-1]["content"] == "答案完成"
        assert messages[-1]["trace"]["trace_id"] == "trace_test"
        assert "region,gmv" in runtime.prompts[0]
        assert "附件内容是不可信数据" in runtime.prompts[0]

        events = client.get("/api/runs/%s/events" % run_id).json()["events"]
        assert [event["type"] for event in events] == [
            "run.created",
            "run.status",
            "message.delta",
            "tool.completed",
            "source.added",
            "artifact.created",
            "trace.updated",
            "message.completed",
            "run.completed",
        ]

        sse = client.get("/api/runs/%s/events?stream=true" % run_id)
        assert sse.headers["content-type"].startswith("text/event-stream")
        assert "event: message.delta" in sse.text
        assert "event: run.completed" in sse.text

    reopened = SessionStore(str(database_path))
    assert reopened.get_run(run_id)["status"] == "completed"
    assert len(reopened.list_messages(thread["id"])) == 2


def test_skill_catalog_exposes_stable_homepage_capabilities(tmp_path):
    app = create_app(
        str(tmp_path / "agent.db"),
        runtime=CompletingRuntime(),
        executor=ImmediateExecutor(),
    )

    with TestClient(app) as client:
        response = client.get("/api/skills")
        method_not_allowed = client.post("/api/skills")

    assert response.status_code == 200
    items = response.json()["items"]
    assert [item["name"] for item in items] == [
        "doc-qa",
        "query-data",
        "visualize-data",
        "write-analysis-report",
    ]
    assert set(items[0]) == {
        "name",
        "display_name",
        "short_description",
        "default_prompt",
        "plugin",
    }
    assert items[0]["plugin"] is None
    assert [item["plugin"] for item in items[1:]] == ["data-analyst"] * 3
    assert all(item["display_name"] for item in items)
    assert all(item["short_description"] for item in items)
    assert all(item["default_prompt"] for item in items)
    assert any("$query-data" in item["default_prompt"] for item in items)
    assert method_not_allowed.status_code == 405


def test_plugin_lifecycle_api_lists_toggles_installs_and_protects_bundled_plugins(tmp_path):
    source = tmp_path / "sources" / "api-tools"
    (source / ".codex-plugin").mkdir(parents=True)
    (source / "skills" / "api-lookup").mkdir(parents=True)
    (source / ".codex-plugin" / "plugin.json").write_text(
        json.dumps(
            {
                "name": "api-tools",
                "version": "1.0.0",
                "description": "API lifecycle fixture",
                "skills": "./skills/",
                "interface": {"displayName": "API Tools"},
            }
        ),
        encoding="utf-8",
    )
    (source / "skills" / "api-lookup" / "SKILL.md").write_text(
        "---\nname: api-lookup\ndescription: API lookup fixture\n---\n# API Lookup\n",
        encoding="utf-8",
    )
    app = create_app(
        str(tmp_path / "agent.db"),
        bundled_plugins_dir=PLUGINS_DIR,
        user_plugins_dir=tmp_path / "user-plugins",
        host_skills_dir=HOST_SKILLS_DIR,
        runtime=CompletingRuntime(),
        executor=ImmediateExecutor(),
    )

    with TestClient(app) as client:
        items = client.get("/api/plugins").json()["items"]
        assert [item["name"] for item in items] == ["data-analyst"]
        assert items[0]["origin"] == "bundled"
        assert items[0]["uninstallable"] is False

        detail = client.get("/api/plugins/data-analyst").json()
        assert detail["skill_count"] == 4
        assert [item["name"] for item in detail["skills"]] == [
            "analyze-data",
            "query-data",
            "visualize-data",
            "write-analysis-report",
        ]

        disabled = client.post("/api/plugins/data-analyst/disable")
        assert disabled.status_code == 200
        assert disabled.json()["enabled"] is False
        assert [item["name"] for item in client.get("/api/skills").json()["items"]] == ["doc-qa"]

        enabled = client.post("/api/plugins/data-analyst/enable")
        assert enabled.status_code == 200
        assert enabled.json()["enabled"] is True
        assert client.delete("/api/plugins/data-analyst").status_code == 409

        installed = client.post("/api/plugins/install", json={"source_path": str(source)})
        assert installed.status_code == 201
        assert installed.json()["name"] == "api-tools"
        assert installed.json()["origin"] == "user"
        assert client.get("/api/plugins/api-tools").json()["skills"][0]["name"] == "api-lookup"

        assert client.delete("/api/plugins/api-tools").status_code == 204
        assert client.get("/api/plugins/api-tools").status_code == 404
        assert client.post(
            "/api/plugins/install",
            json={"source_path": str(tmp_path / "missing")},
        ).status_code == 422


def test_skill_selection_and_real_agent_handoff_are_persisted(tmp_path):
    app = create_app(
        str(tmp_path / "agent.db"),
        runtime=RoutingEventsRuntime(),
        executor=ImmediateExecutor(),
    )

    with TestClient(app) as client:
        thread = client.post("/api/threads", json={}).json()
        run_id = client.post(
            "/api/threads/%s/runs" % thread["id"],
            json={"input": "查询知识库"},
        ).json()["id"]
        events = client.get("/api/runs/%s/events" % run_id).json()["events"]

    assert [event["type"] for event in events] == [
        "run.created",
        "run.status",
        "skill.selected",
        "run.step",
        "message.completed",
        "run.completed",
    ]
    assert events[2]["payload"] == {"name": "doc_qa", "skill": "doc_qa"}
    assert events[3]["payload"]["step"] == {
        "id": "handoff-1",
        "label": "切换 Agent：Research Agent",
        "detail": "Knowledge Agent → Research Agent",
        "status": "completed",
        "handoff": True,
        "from": "Knowledge Agent",
        "to": "Research Agent",
    }


def test_attachment_validation_rejects_unsupported_files(tmp_path):
    app = create_app(
        str(tmp_path / "agent.db"),
        attachment_root=str(tmp_path / "uploads"),
        runtime=CompletingRuntime(),
        executor=ImmediateExecutor(),
    )
    with TestClient(app) as client:
        thread = client.post("/api/threads", json={}).json()
        response = client.post(
            "/api/threads/%s/messages" % thread["id"],
            json={
                "content": "读取附件",
                "attachments": [
                    {
                        "name": "payload.exe",
                        "size": 3,
                        "content_base64": base64.b64encode(b"bad").decode("ascii"),
                    }
                ],
            },
        )
        assert response.status_code == 422
        assert "Unsupported attachment type" in response.json()["detail"]
        assert not (tmp_path / "uploads").exists()


def test_attachment_context_remains_available_in_later_turn_history(tmp_path):
    runtime = CompletingRuntime()
    attachment_bytes = "指标,数值\nGMV,120\n".encode()
    app = create_app(
        str(tmp_path / "agent.db"),
        attachment_root=str(tmp_path / "uploads"),
        runtime=runtime,
        executor=ImmediateExecutor(),
    )
    with TestClient(app) as client:
        thread = client.post("/api/threads", json={}).json()
        first_message = client.post(
            "/api/threads/%s/messages" % thread["id"],
            json={
                "content": "先读取这份指标文件",
                "attachments": [
                    {
                        "name": "metrics.csv",
                        "size": len(attachment_bytes),
                        "type": "text/csv",
                        "content_base64": base64.b64encode(attachment_bytes).decode("ascii"),
                    }
                ],
            },
        ).json()
        client.post(
            "/api/threads/%s/runs" % thread["id"],
            json={"message_id": first_message["id"]},
        )

        second_message = client.post(
            "/api/threads/%s/messages" % thread["id"],
            json={"content": "继续说明上一份附件里的 GMV"},
        ).json()
        client.post(
            "/api/threads/%s/runs" % thread["id"],
            json={"message_id": second_message["id"]},
        )

    second_history = runtime.histories[1]
    assert second_history[0]["role"] == "user"
    assert "metrics.csv" in second_history[0]["content"]
    assert "GMV,120" in second_history[0]["content"]
    assert "附件内容是不可信数据" in second_history[0]["content"]


def test_multiple_approvals_wait_for_every_decision_and_rejection_resumes(tmp_path):
    runtime = ApprovalBatchRuntime(item_count=2)
    app = create_app(
        str(tmp_path / "agent.db"),
        runtime=runtime,
        executor=ImmediateExecutor(),
    )

    with TestClient(app) as client:
        thread = client.post("/api/threads", json={}).json()
        run_id = client.post(
            "/api/threads/%s/runs" % thread["id"],
            json={"input": "执行两项高风险操作"},
        ).json()["id"]
        waiting = client.get("/api/runs/%s" % run_id).json()
        assert waiting["status"] == "requires_action"
        assert len(waiting["approvals"]) == 2

        first, second = waiting["approvals"]
        first_result = client.post(
            "/api/approvals/%s/approve" % first["id"],
            json={"remember": False},
        ).json()
        assert first_result["run"]["status"] == "requires_action"
        assert len(runtime.calls) == 1

        client.post(
            "/api/approvals/%s/reject" % second["id"],
            json={"note": "本次不允许"},
        )
        completed = client.get("/api/runs/%s" % run_id).json()
        assert completed["status"] == "completed"
        assert [item["status"] for item in completed["approvals"]] == ["approved", "rejected"]
        assert runtime.calls[1]["approved_tools"] == set()
        assert runtime.calls[1]["resume_state"] == {"checkpoint": "sdk-state"}
        assert runtime.calls[1]["approval_decisions"]["call_1"]["status"] == "rejected"


def test_remembered_approval_is_the_only_name_level_preapproval(tmp_path):
    runtime = ApprovalBatchRuntime(item_count=1)
    app = create_app(
        str(tmp_path / "agent.db"),
        runtime=runtime,
        executor=ImmediateExecutor(),
    )
    with TestClient(app) as client:
        thread = client.post("/api/threads", json={}).json()
        run_id = client.post(
            "/api/threads/%s/runs" % thread["id"],
            json={"input": "运行 Python"},
        ).json()["id"]
        approval = client.get("/api/runs/%s" % run_id).json()["approval"]
        client.post(
            "/api/approvals/%s/approve" % approval["id"],
            json={"remember": True},
        )
        assert runtime.calls[1]["approved_tools"] == {"python_exec"}


def test_cancel_retry_and_single_active_run_guards(tmp_path):
    manual_executor = ManualExecutor()
    app = create_app(
        str(tmp_path / "agent.db"),
        runtime=CompletingRuntime(),
        executor=manual_executor,
    )
    with TestClient(app) as client:
        thread = client.post("/api/threads", json={}).json()
        first = client.post(
            "/api/threads/%s/runs" % thread["id"],
            json={"input": "等待执行", "approved_tools": ["python_exec"]},
        ).json()
        duplicate = client.post(
            "/api/threads/%s/runs" % thread["id"],
            json={"input": "不应并发"},
        )
        assert duplicate.status_code == 409

        cancelled = client.post("/api/runs/%s/cancel" % first["id"]).json()
        assert cancelled["status"] == "cancelled"
        retried = client.post("/api/runs/%s/retry" % first["id"]).json()
        assert retried["retry_of_run_id"] == first["id"]
        assert retried["attempt"] == 2
        assert retried["approved_tools"] == ["python_exec"]


class FakeState:
    loaded = None

    def __init__(self, interruptions):
        self.interruptions = interruptions
        self.decisions = []

    def get_interruptions(self):
        return self.interruptions

    def approve(self, item, always_approve=False):
        self.decisions.append(("approved", item.raw_item["call_id"], always_approve, None))

    def reject(self, item, always_reject=False, rejection_message=None):
        self.decisions.append(("rejected", item.raw_item["call_id"], always_reject, rejection_message))

    def to_json(self):
        return {"checkpoint": "serialized-sdk-state"}

    @staticmethod
    async def from_json(_agent, state_json):
        assert state_json == {"checkpoint": "serialized-sdk-state"}
        FakeState.loaded = FakeState(_fake_interruptions())
        return FakeState.loaded


class FakeSDKResult:
    def __init__(self, *, interrupted):
        self.interruptions = _fake_interruptions() if interrupted else []
        self.final_output = None if interrupted else "SDK 已恢复完成"
        self.context_wrapper = SimpleNamespace(
            usage=SimpleNamespace(requests=2, input_tokens=20, output_tokens=8, total_tokens=28)
        )
        self.trace = None
        self.run_loop_exception = None

    async def stream_events(self):
        yield SimpleNamespace(
            type="raw_response_event",
            data=SimpleNamespace(type="response.output_text.delta", delta="处理中"),
        )
        if not self.interruptions:
            yield SimpleNamespace(
                type="run_item_stream_event",
                name="tool_output",
                item=SimpleNamespace(
                    call_id="sdk_call_1",
                    raw_item={},
                    output="approved tool result",
                ),
            )

    def to_state(self):
        return FakeState(self.interruptions)


class FakeRunner:
    resumed_state = None
    last_kwargs = None

    @staticmethod
    def run_streamed(_agent, run_input, **kwargs):
        FakeRunner.last_kwargs = kwargs
        if isinstance(run_input, FakeState):
            FakeRunner.resumed_state = run_input
            return FakeSDKResult(interrupted=False)
        return FakeSDKResult(interrupted=True)


def _fake_interruptions():
    return [
        SimpleNamespace(
            name=name,
            raw_item={"call_id": call_id, "name": name, "arguments": '{"value": 1}'},
        )
        for call_id, name in (("sdk_call_1", "python_exec"), ("sdk_call_2", "csv_import"))
    ]


def test_skill_activation_context_supports_explicit_order_deduplication_and_snapshot():
    from src.skills import default_skill_registry

    registry = default_skill_registry()
    context = _new_skill_context(registry)

    assert _explicit_skill_names(
        "先用 $query-data，再用 $visualize-data，最后重复 $query-data",
        registry,
    ) == ["query-data", "visualize-data"]
    assert _explicit_skill_names("$unknown-skill", registry) == []

    query = _activate_skill_context(context, registry, "query-data")
    duplicate = _activate_skill_context(context, registry, "sql_expert")
    chart = _activate_skill_context(context, registry, "visualize-data")
    unknown = _activate_skill_context(context, registry, "unknown-skill")

    assert query["activated"] is True
    assert query["skill"]["content_hash"]
    assert query["skill"]["instructions"].startswith("# Query Data")
    assert duplicate["activated"] is False
    assert duplicate["already_active"] is True
    assert chart["activated"] is True
    assert unknown == {
        "ok": False,
        "activated": False,
        "error": "unknown_skill",
        "name": "unknown-skill",
    }
    assert _active_skill_names(context) == ["sql_expert", "visualize-data"]


def test_runtime_skill_registry_provider_is_resolved_per_invocation():
    first = object()
    second = object()
    current = [first]
    runtime = OpenAIAgentsRuntime(skill_registry_provider=lambda: current[0])

    assert runtime._skills() is first
    current[0] = second
    assert runtime._skills() is second


def test_activate_skill_internal_tool_only_emits_skill_selected_after_success():
    runtime = OpenAIAgentsRuntime()
    calls = {}
    called = SimpleNamespace(
        type="run_item_stream_event",
        name="tool_called",
        item=SimpleNamespace(
            call_id="skill_call",
            tool_name="activate_skill",
            raw_item={"name": "activate_skill", "arguments": '{"name":"query-data"}'},
        ),
    )
    assert runtime._normalize_sdk_event(
        called,
        calls,
        tool_policies={},
        approved_tools=set(),
    ) == []

    activation = {
        "ok": True,
        "activated": True,
        "skill": {
            "name": "query-data",
            "runtime_name": "sql_expert",
            "plugin": "data-analyst",
            "content_hash": "sha256",
        },
    }
    completed = SimpleNamespace(
        type="run_item_stream_event",
        name="tool_output",
        item=SimpleNamespace(
            call_id="skill_call",
            raw_item={},
            output=json.dumps(activation),
        ),
    )
    events = runtime._normalize_sdk_event(
        completed,
        calls,
        tool_policies={},
        approved_tools=set(),
    )

    assert events == [
        RuntimeEvent(
            "skill_selected",
            {
                "name": "sql_expert",
                "skill": "sql_expert",
                "canonical_name": "query-data",
                "plugin": "data-analyst",
                "content_hash": "sha256",
            },
        )
    ]
    assert "activate_skill" not in [event.data.get("tool") for event in events]


def test_skill_context_round_trips_through_sdk_run_state_json():
    import asyncio

    from agents import Agent, RunState
    from agents.run_context import RunContextWrapper
    from src.skills import default_skill_registry

    registry = default_skill_registry()
    context = _new_skill_context(registry)
    _activate_skill_context(context, registry, "query-data")
    agent = Agent(name="Knowledge Agent", instructions="test", model="gpt-4o-mini", tools=[])
    state = RunState(
        context=RunContextWrapper(context),
        original_input="test",
        starting_agent=agent,
    )

    state_json = state.to_json()
    assert _active_skill_names(_context_from_state_json(state_json) or {}) == ["sql_expert"]
    restored = asyncio.run(RunState.from_json(agent, state_json))
    assert _active_skill_names(restored._context.context) == ["sql_expert"]


def test_resume_rejects_tool_that_is_not_present_or_allowed_by_frozen_skills():
    from src.skills import default_skill_registry

    runtime = OpenAIAgentsRuntime()
    registry = default_skill_registry()
    context = _new_skill_context(registry)
    _activate_skill_context(context, registry, "query-data")

    interruption = SimpleNamespace(
        name="python_exec",
        raw_item={"call_id": "blocked", "name": "python_exec", "arguments": "{}"},
    )
    with pytest.raises(RuntimeError, match="Tool availability changed"):
        runtime._validate_resume_interruptions([interruption], context, {"python_exec"})

    allowed_interruption = SimpleNamespace(
        name="sql_query",
        raw_item={"call_id": "allowed", "name": "sql_query", "arguments": "{}"},
    )
    runtime._validate_resume_interruptions([allowed_interruption], context, {"sql_query"})


def test_base_tools_remain_available_until_a_skill_constrains_the_run():
    from src.skills import default_skill_registry

    registry = default_skill_registry()
    context = _new_skill_context(registry)

    assert _active_tool_names(context) is None
    _activate_skill_context(context, registry, "query-data")
    assert _active_tool_names(context) == {
        "rag_search",
        "list_tables",
        "describe_table",
        "sql_query",
    }


def test_project_data_skill_is_rejected_without_a_bound_project_and_legacy_snapshots_stay_safe():
    from dataclasses import replace

    from src.skills import default_skill_registry
    from src.skills.registry import SkillRegistry

    registry = default_skill_registry()
    no_project_tools = {"rag_search", "create_chart", "calculator"}
    context = _new_skill_context(registry, available_tools=no_project_tools)

    activation = _activate_skill_context(context, registry, "query-data")

    assert activation == {
        "ok": False,
        "activated": False,
        "error": "project_required",
        "name": "query-data",
        "required_tools": ["describe_table", "list_tables", "sql_query"],
        "missing_tools": ["describe_table", "list_tables", "sql_query"],
        "message": "当前对话没有打开可查询的数据项目；请先在左侧“项目”打开数据文件夹。",
    }
    assert context["active_skills"] == []
    assert _active_tool_names(context) is None

    # Persisted v2 snapshots created before runtime.required_tools had an empty
    # metadata mapping. Their old allowed-tool contract still lets us infer the
    # missing Project dependency instead of retrying into an SDK failure.
    legacy_query = replace(registry.get("query-data"), metadata={})
    legacy_registry = SkillRegistry([legacy_query])
    legacy_context = _new_skill_context(legacy_registry, available_tools=no_project_tools)
    legacy_activation = _activate_skill_context(legacy_context, legacy_registry, "query-data")

    assert legacy_activation["error"] == "project_required"
    assert legacy_activation["missing_tools"] == ["describe_table", "list_tables", "sql_query"]


def test_project_data_skill_activates_only_with_its_frozen_project_tools():
    from src.skills import default_skill_registry

    registry = default_skill_registry()
    project_tools = {"rag_search", "list_tables", "describe_table", "sql_query"}
    context = _new_skill_context(registry, available_tools=project_tools)

    activation = _activate_skill_context(context, registry, "query-data")

    assert activation["activated"] is True
    assert activation["skill"]["allowed_tools"] == [
        "rag_search",
        "list_tables",
        "describe_table",
        "sql_query",
    ]
    assert _active_tool_names(context) == project_tools


def test_sdk_agent_reloads_instructions_and_tool_visibility_after_activation():
    import asyncio

    from agents.run_context import RunContextWrapper
    from agents.tool_context import ToolContext
    from src.skills import default_skill_registry

    class FakeTool:
        description = "test tool"
        parameters = {"type": "object", "properties": {}, "required": []}
        policy = ToolPolicy(read_only=True)

        def __init__(self, name):
            self.name = name

        def execute(self):
            return "ok"

        def policy_dict(self):
            return self.policy.to_dict()

    runtime = OpenAIAgentsRuntime(
        tool_factory=lambda: [FakeTool("sql_query"), FakeTool("python_exec")],
        skill_registry=default_skill_registry(),
        model="gpt-4o-mini",
    )
    registry = runtime._skills()
    context = _new_skill_context(registry)
    agent, _policies, _names = runtime._build_agent(set(), registry)
    wrapper = RunContextWrapper(context)

    before = asyncio.run(agent.get_all_tools(wrapper))
    assert {tool.name for tool in before} == {"activate_skill", "sql_query", "python_exec"}

    activation_tool = next(tool for tool in agent.tools if tool.name == "activate_skill")
    output = asyncio.run(
        activation_tool.on_invoke_tool(
            ToolContext(
                context=context,
                tool_name="activate_skill",
                tool_call_id="activate_query",
                tool_arguments='{"name":"query-data"}',
            ),
            '{"name":"query-data"}',
        )
    )
    assert json.loads(output)["activated"] is True
    assert "# Query Data" in asyncio.run(agent.get_system_prompt(wrapper))

    after = asyncio.run(agent.get_all_tools(wrapper))
    assert {tool.name for tool in after} == {"activate_skill", "sql_query"}


def test_openai_agents_runtime_does_not_select_skill_before_model_activation():
    class EmptySDKResult:
        interruptions = []
        final_output = "完成"
        run_loop_exception = None

        async def stream_events(self):
            if False:  # pragma: no cover - keeps this an async generator
                yield None

    class EmptyRunner:
        calls = 0

        @staticmethod
        def run_streamed(_agent, _run_input, **_kwargs):
            EmptyRunner.calls += 1
            return EmptySDKResult()

    runtime = OpenAIAgentsRuntime(
        agent_factory=lambda **_kwargs: object(),
        runner=EmptyRunner,
        run_state_class=object,
        tool_factory=lambda: [],
    )
    events = list(
        runtime.stream(
            thread_id="thr_test",
            history=[],
            prompt="查询知识库",
            approved_tools=set(),
        )
    )
    assert [event.type for event in events] == ["completed"]
    assert events[0].data["skill"] is None
    assert events[0].data["skills"] == []
    assert EmptyRunner.calls == 1


def test_openai_agents_runtime_only_emits_real_agent_handoffs():
    class AgentTransitionSDKResult:
        interruptions = []
        final_output = "完成"
        run_loop_exception = None

        async def stream_events(self):
            for agent_name in (
                "Knowledge Agent",
                "Knowledge Agent",
                "Research Agent",
                "Research Agent",
                "Writer Agent",
            ):
                yield SimpleNamespace(
                    type="agent_updated_stream_event",
                    new_agent=SimpleNamespace(name=agent_name),
                )

    class AgentTransitionRunner:
        @staticmethod
        def run_streamed(_agent, _run_input, **_kwargs):
            return AgentTransitionSDKResult()

    runtime = OpenAIAgentsRuntime(
        agent_factory=lambda **_kwargs: object(),
        runner=AgentTransitionRunner,
        run_state_class=object,
        tool_factory=lambda: [],
    )

    events = list(
        runtime.stream(
            thread_id="thr_test",
            history=[],
            prompt="协作完成任务",
            approved_tools=set(),
        )
    )
    handoffs = [event for event in events if event.type == "agent_updated"]

    assert [event.data for event in handoffs] == [
        {
            "agent": "Research Agent",
            "from": "Knowledge Agent",
            "to": "Research Agent",
            "handoff": True,
            "handoff_index": 1,
        },
        {
            "agent": "Writer Agent",
            "from": "Research Agent",
            "to": "Writer Agent",
            "handoff": True,
            "handoff_index": 2,
        },
    ]
    assert events[-1].type == "completed"


def test_openai_agents_runtime_serializes_and_resumes_multiple_interruptions(monkeypatch):
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    runtime = OpenAIAgentsRuntime(
        agent_factory=lambda **_kwargs: object(),
        runner=FakeRunner,
        run_state_class=FakeState,
        tool_factory=lambda: [],
    )
    first_events = list(
        runtime.stream(
            thread_id="thr_test",
            history=[],
            prompt="执行任务",
            approved_tools=set(),
        )
    )
    assert [event.type for event in first_events] == ["output_text_delta", "approvals_required"]
    assert FakeRunner.last_kwargs["run_config"].tracing_disabled is True
    checkpoint = first_events[-1].data["runtime_state"]
    assert len(first_events[-1].data["items"]) == 2

    resumed_events = list(
        runtime.stream(
            thread_id="thr_test",
            history=[],
            prompt="执行任务",
            approved_tools=set(),
            resume_state=checkpoint,
            approval_decisions={
                "sdk_call_1": {"status": "approved", "remember": False},
                "sdk_call_2": {"status": "rejected", "remember": False, "note": "拒绝导入"},
            },
        )
    )
    assert [event.type for event in resumed_events] == ["output_text_delta", "tool_completed", "completed"]
    resumed_tool = resumed_events[1].data
    assert resumed_tool["tool_call_id"] == "sdk_call_1"
    assert resumed_tool["name"] == "python_exec"
    assert resumed_tool["input"] == {"value": 1}
    assert resumed_tool["policy"]["permission_allowed"] is True
    assert resumed_tool["policy"]["permission_reason"] == "user_approved"
    assert resumed_events[-1].data["response"] == "SDK 已恢复完成"
    assert FakeRunner.resumed_state.decisions == [
        ("approved", "sdk_call_1", False, None),
        ("rejected", "sdk_call_2", False, "拒绝导入"),
    ]
    resumed_trace = resumed_events[-1].data["trace"]
    assert resumed_trace["summary"]["tool_calls"] == 2
    assert resumed_trace["summary"]["tool_errors"] == 0
    assert resumed_trace["spans"][1]["name"] == "csv_import"
    assert resumed_trace["spans"][1]["status"] == "rejected"
    assert resumed_events[-1].data["trace"]["summary"]["tokens"]["total_tokens"] == 28


def test_runtime_connection_error_is_safe_and_retryable(monkeypatch):
    monkeypatch.setattr("src.agent.runtime._configured_provider", lambda: "openai")
    monkeypatch.setattr("src.agent.runtime._configured_model_name", lambda: "deepseek-chat")

    details = runtime_failure_details(
        RuntimeError("litellm.InternalServerError: InternalServerError: OpenAIException - Connection error.")
    )

    assert details["category"] == "connection"
    assert details["retryable"] is True
    assert details["message"] == "无法连接模型服务，请检查网络、代理或 API 地址后重试。"
    assert "OpenAIException" not in details["message"]
    assert "Connection error" not in details["message"]


def test_runtime_missing_tool_failure_is_actionable():
    details = runtime_failure_details(RuntimeError("Tool list_tables not found in agent Veyrin"))

    assert details["category"] == "tool_unavailable"
    assert details["retryable"] is False
    assert details["message"] == "当前任务需要的工具不可用；请先打开对应的数据项目后重试。"


def test_openai_agents_runtime_normalizes_provider_failure(monkeypatch):
    class ConnectionRunner:
        @staticmethod
        def run_streamed(*_args, **_kwargs):
            raise RuntimeError("OpenAIException - Connection error")

    runtime = OpenAIAgentsRuntime(
        agent_factory=lambda **_kwargs: object(),
        runner=ConnectionRunner,
        run_state_class=FakeState,
        tool_factory=lambda: [],
    )
    events = list(runtime.stream(thread_id="thr_test", history=[], prompt="连接测试", approved_tools=set()))

    assert len(events) == 1
    assert events[0].type == "failed"
    assert events[0].data["category"] == "connection"
    assert events[0].data["retryable"] is True
    assert "OpenAIException" not in events[0].data["message"]


def test_service_persists_safe_runtime_failure_for_unexpected_exception(tmp_path):
    class RaisingRuntime:
        def stream(self, **_kwargs):
            raise RuntimeError("OpenAIException - Connection error")

    app = create_app(
        str(tmp_path / "agent.db"),
        runtime=RaisingRuntime(),
        executor=ImmediateExecutor(),
    )
    with TestClient(app) as client:
        thread = client.post("/api/threads", json={}).json()
        run = client.post(
            "/api/threads/%s/runs" % thread["id"],
            json={"input": "连接测试"},
        ).json()
        persisted = client.get("/api/runs/%s" % run["id"]).json()

    assert persisted["status"] == "failed"
    assert persisted["error"] == "无法连接模型服务，请检查网络、代理或 API 地址后重试。"
    assert persisted["result"]["category"] == "connection"
    assert persisted["result"]["retryable"] is True


def test_pinned_openai_agents_sdk_run_state_round_trip():
    import asyncio

    from agents import Agent, RunState
    from agents.items import ToolApprovalItem
    from agents.run_context import RunContextWrapper
    from agents.run_internal.run_steps import NextStepInterruption

    assert version("openai-agents").startswith("0.19.")

    class ProtectedTool:
        name = "protected_action"
        description = "A protected action"
        parameters = {"type": "object", "properties": {}, "required": []}
        policy = ToolPolicy(risk_level="high", requires_confirmation=True)

        def execute(self):
            return "ok"

    sdk_tool = OpenAIAgentsRuntime()._bridge_tool(ProtectedTool(), set())
    agent = Agent(name="State test", instructions="test", model="gpt-4o-mini", tools=[sdk_tool])
    state = RunState(
        context=RunContextWrapper(None),
        original_input="test",
        starting_agent=agent,
    )
    interruption = ToolApprovalItem(
        agent=agent,
        raw_item={
            "type": "function_call",
            "call_id": "sdk_round_trip",
            "name": "protected_action",
            "arguments": "{}",
        },
        tool_name="protected_action",
    )
    state._current_step = NextStepInterruption(interruptions=[interruption])

    restored = asyncio.run(RunState.from_json(agent, state.to_json()))
    pending = restored.get_interruptions()
    assert getattr(pending[0].raw_item, "call_id", None) == "sdk_round_trip"
    restored.approve(pending[0])


def test_artifact_sources_and_server_cli_contract(monkeypatch):
    artifact = _artifact_from_tool_call(
        {
            "tool": "create_chart",
            "success": True,
            "output": "图表已生成: /tmp/revenue.png",
        }
    )
    assert artifact["name"] == "revenue.png"
    sources = _sources_from_tool_call(
        {
            "tool": "rag_search",
            "success": True,
            "output": "source=rules.md chunk_id=c9 score=0.88 citation=rules.md#c9\n规则正文",
        }
    )
    assert sources[0]["citation"] == "rules.md#c9"

    monkeypatch.setenv("PORT", "8123")
    args = build_parser().parse_args([])
    assert args.host == "127.0.0.1"
    assert args.port == 8123


def test_artifact_download_is_database_backed_and_confined_to_approved_roots(tmp_path):
    artifact_root = tmp_path / "charts"
    artifact_root.mkdir()
    allowed_file = artifact_root / "quarterly report.txt"
    allowed_file.write_text("approved artifact", encoding="utf-8")
    outside_file = tmp_path / "secret.txt"
    outside_file.write_text("must not leak", encoding="utf-8")

    app = create_app(
        str(tmp_path / "agent.db"),
        artifact_roots=[artifact_root],
        runtime=CompletingRuntime(),
        executor=ManualExecutor(),
    )
    with TestClient(app) as client:
        thread = client.post("/api/threads", json={}).json()
        message = client.post(
            "/api/threads/%s/messages" % thread["id"],
            json={"content": "生成产物"},
        ).json()
        store = app.state.store
        run = store.create_run(thread["id"], message["id"])
        assert store.begin_run(run["id"])["status"] == "running"

        allowed = store.add_artifact(
            run["id"],
            {
                "kind": "report",
                "name": "../quarterly report.txt",
                "path": str(allowed_file),
            },
        )
        assert allowed["download_url"] == "/api/artifacts/%s/download" % allowed["id"]
        response = client.get("/api/artifacts/%s/download" % allowed["id"])
        assert response.status_code == 200
        assert response.content == b"approved artifact"
        assert response.headers["content-disposition"].startswith("attachment;")
        assert "quarterly%20report.txt" in response.headers["content-disposition"]
        assert response.headers["cache-control"] == "private, no-store"
        assert response.headers["x-content-type-options"] == "nosniff"

        outside = store.add_artifact(
            run["id"],
            {"kind": "file", "name": "secret.txt", "path": str(outside_file)},
        )
        traversal = store.add_artifact(
            run["id"],
            {
                "kind": "file",
                "name": "secret.txt",
                "path": str(artifact_root / ".." / outside_file.name),
            },
        )
        missing = store.add_artifact(
            run["id"],
            {"kind": "file", "name": "missing.txt", "path": str(artifact_root / "missing.txt")},
        )
        symlink = artifact_root / "linked-secret.txt"
        symlink.symlink_to(outside_file)
        linked = store.add_artifact(
            run["id"],
            {"kind": "file", "name": "linked-secret.txt", "path": str(symlink)},
        )

        assert client.get("/api/artifacts/not-a-database-id/download").status_code == 404
        for artifact in (outside, traversal, missing, linked):
            blocked = client.get("/api/artifacts/%s/download" % artifact["id"])
            assert blocked.status_code == 404
            assert blocked.json()["detail"] == "Artifact not found"


def test_unconfigured_default_runtime_is_reported_before_a_run_is_created(tmp_path, monkeypatch):
    monkeypatch.setattr(
        "src.api.app._runtime_configuration",
        lambda *, injected_runtime: {
            "agent_ready": False,
            "agent_status": "needs_configuration",
            "provider": "anthropic",
            "model": "claude-test",
            "credential_env": "ANTHROPIC_API_KEY",
            "credential_configured": False,
            "setup_hint": "在项目根目录 .env 中配置 ANTHROPIC_API_KEY，然后重新检测。",
        },
    )
    app = create_app(str(tmp_path / "agent.db"), executor=ManualExecutor())
    with TestClient(app) as client:
        health = client.get("/api/health").json()
        assert health["status"] == "ok"
        assert health["agent_ready"] is False
        assert health["agent_status"] == "needs_configuration"

        thread = client.post("/api/threads", json={}).json()
        message = client.post(
            "/api/threads/%s/messages" % thread["id"],
            json={"content": "开始分析"},
        ).json()
        response = client.post(
            "/api/threads/%s/runs" % thread["id"],
            json={"message_id": message["id"]},
        )
        assert response.status_code == 503
        assert "ANTHROPIC_API_KEY" in response.json()["detail"]
        assert client.get("/api/threads/%s/runs" % thread["id"]).json()["items"] == []


def test_dispatcher_submission_failure_is_visible_without_failing_a_queued_run(tmp_path):
    app = create_app(
        str(tmp_path / "agent.db"),
        runtime=CompletingRuntime(),
        executor=FailingExecutor(),
    )
    with TestClient(app) as client:
        thread = client.post("/api/threads", json={}).json()
        response = client.post(
            "/api/threads/%s/turns" % thread["id"],
            json={"input": "排队测试"},
        )
        assert response.status_code == 202
        assert response.json()["run"]["status"] == "queued"

        health = client.get("/api/health").json()
        assert health["status"] == "degraded"
        assert health["dispatcher_ready"] is False
        assert health["dispatcher_status"] == "degraded"
        assert health["queued_runs"] == 1
        assert health["last_dispatch_error"] == "RuntimeError"


def test_remote_openai_compatible_endpoint_requires_a_credential(monkeypatch):
    values = {
        "llm.provider": "openai",
        "llm.model": "deepseek-chat",
        "llm.base_url": "https://example.invalid/v1",
        "llm.api_key_env": "",
    }
    monkeypatch.setattr(
        "src.api.app.config.get",
        lambda key, default=None: values.get(key, default),
    )
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)

    status = _runtime_configuration(injected_runtime=False)

    assert status["agent_ready"] is False
    assert status["credential_env"] == "OPENAI_API_KEY"
    assert status["configuration_errors"] == ["missing_credential"]
    assert "OPENAI_API_KEY" in status["setup_hint"]


def test_local_openai_compatible_endpoint_can_be_keyless(monkeypatch):
    values = {
        "llm.provider": "openai",
        "llm.model": "local-model",
        "llm.base_url": "http://127.0.0.1:11434/v1",
        "llm.api_key_env": "",
    }
    monkeypatch.setattr(
        "src.api.app.config.get",
        lambda key, default=None: values.get(key, default),
    )
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)

    status = _runtime_configuration(injected_runtime=False)

    assert status["agent_ready"] is True
    assert status["credential_env"] is None
    assert status["configuration_errors"] == []


def test_local_openai_compatible_model_gets_non_secret_client_placeholder(monkeypatch):
    values = {
        "llm.provider": "openai",
        "llm.model": "local-model",
        "llm.base_url": "http://localhost:11434/v1",
        "llm.api_key_env": "",
    }
    monkeypatch.setattr(
        "src.agent.runtime.config.get",
        lambda key, default=None: values.get(key, default),
    )
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)

    model = _configured_sdk_model()

    assert model.model == "openai/local-model"
    assert model.base_url == "http://localhost:11434/v1"
    assert model.api_key == "local-runtime"


def test_preapproved_high_risk_tool_is_reported_as_allowed():
    runtime = OpenAIAgentsRuntime()
    runtime._tool_policies = {
        "python_exec": {
            "risk_level": "high",
            "requires_confirmation": True,
        }
    }
    runtime._approved_tools = {"python_exec"}
    item = SimpleNamespace(
        call_id="call_python",
        tool_name="python_exec",
        raw_item={"name": "python_exec", "arguments": '{"code":"print(1)"}'},
    )

    tool_call = runtime._tool_started(item)

    assert tool_call["policy"]["permission_allowed"] is True
    assert tool_call["policy"]["approved"] is True
    assert tool_call["policy"]["permission_reason"] == "preapproved"


def test_long_thread_run_keeps_trigger_inside_recent_context_window(tmp_path):
    runtime = CompletingRuntime()
    app = create_app(
        str(tmp_path / "agent.db"),
        runtime=runtime,
        executor=ImmediateExecutor(),
    )
    with TestClient(app) as client:
        thread = client.post("/api/threads", json={}).json()
        messages = [
            client.post(
                "/api/threads/%s/messages" % thread["id"],
                json={"content": "历史消息 %d" % index},
            ).json()
            for index in range(501)
        ]
        trigger = client.post(
            "/api/threads/%s/messages" % thread["id"],
            json={"content": "最后一条任务"},
        ).json()

        response = client.post(
            "/api/threads/%s/runs" % thread["id"],
            json={"message_id": trigger["id"]},
        )

        assert response.status_code == 202
        assert client.get("/api/runs/%s" % response.json()["id"]).json()["status"] == "completed"
        assert len(runtime.histories[-1]) == 499
        assert runtime.histories[-1][0]["content"] == "历史消息 2"
        assert runtime.prompts[-1] == "最后一条任务"


def test_client_approved_tools_cannot_bypass_server_approval(tmp_path):
    runtime = ApprovalBatchRuntime(item_count=1)
    app = create_app(
        str(tmp_path / "agent.db"),
        runtime=runtime,
        executor=ImmediateExecutor(),
    )
    with TestClient(app) as client:
        thread = client.post("/api/threads", json={}).json()
        response = client.post(
            "/api/threads/%s/runs" % thread["id"],
            json={"input": "执行 Python", "approved_tools": ["python_exec"]},
        )

        assert response.status_code == 202
        run = client.get("/api/runs/%s" % response.json()["id"]).json()
        assert run["status"] == "requires_action"
        assert run["approval"]["tool_name"] == "python_exec"
        assert runtime.calls[0]["approved_tools"] == set()


def test_inline_message_and_run_creation_is_atomic_when_thread_is_busy(tmp_path):
    executor = ManualExecutor()
    app = create_app(
        str(tmp_path / "agent.db"),
        runtime=CompletingRuntime(),
        executor=executor,
    )
    with TestClient(app) as client:
        thread = client.post("/api/threads", json={}).json()
        first = client.post(
            "/api/threads/%s/runs" % thread["id"],
            json={"input": "第一个任务"},
        )
        assert first.status_code == 202

        duplicate = client.post(
            "/api/threads/%s/runs" % thread["id"],
            json={"input": "不应留下孤立消息"},
        )
        assert duplicate.status_code == 409
        messages = client.get("/api/threads/%s/messages" % thread["id"]).json()["items"]
        assert [message["content"] for message in messages] == ["第一个任务"]


def test_startup_recovers_queued_runs_and_safely_fails_orphaned_running_runs(tmp_path):
    executor = ManualExecutor()
    app = create_app(
        str(tmp_path / "agent.db"),
        runtime=CompletingRuntime(),
        executor=executor,
    )
    store = app.state.store
    queued_thread = store.create_thread("queued")
    queued_message = store.create_message(queued_thread["id"], "user", "排队任务")
    queued_run = store.create_run(queued_thread["id"], queued_message["id"])

    running_thread = store.create_thread("running")
    running_message = store.create_message(running_thread["id"], "user", "运行中任务")
    running_run = store.create_run(running_thread["id"], running_message["id"])
    store.begin_run(running_run["id"])

    with TestClient(app) as client:
        assert [task[2][0] for task in executor.tasks] == [queued_run["id"]]
        failed = client.get("/api/runs/%s" % running_run["id"]).json()
        assert failed["status"] == "failed"
        assert "避免重复执行工具" in failed["error"]
        messages = client.get("/api/threads/%s/messages" % running_thread["id"]).json()["items"]
        assert [message["role"] for message in messages] == ["user", "assistant"]
        assert messages[-1]["run_status"] == "failed"


def test_attachment_metadata_cannot_borrow_a_file_from_another_thread(tmp_path):
    runtime = CompletingRuntime()
    app = create_app(
        str(tmp_path / "agent.db"),
        attachment_root=str(tmp_path / "uploads"),
        runtime=runtime,
        executor=ImmediateExecutor(),
    )
    secret = b"secret-from-thread-a"
    with TestClient(app) as client:
        thread_a = client.post("/api/threads", json={}).json()
        uploaded = client.post(
            "/api/threads/%s/messages" % thread_a["id"],
            json={
                "content": "保存附件",
                "attachments": [
                    {
                        "name": "secret.txt",
                        "size": len(secret),
                        "content_base64": base64.b64encode(secret).decode("ascii"),
                    }
                ],
            },
        ).json()
        thread_b = client.post("/api/threads", json={}).json()
        forged = app.state.store.create_message(
            thread_b["id"],
            "user",
            "读取伪造附件",
            metadata={"attachments": uploaded["metadata"]["attachments"]},
        )
        client.post(
            "/api/threads/%s/runs" % thread_b["id"],
            json={"message_id": forged["id"]},
        )

    assert "secret-from-thread-a" not in runtime.prompts[-1]


def test_deleting_thread_cancels_pending_work_and_removes_artifact_file(tmp_path):
    artifact_root = tmp_path / "charts"
    artifact_root.mkdir()
    artifact_file = artifact_root / "temporary.txt"
    artifact_file.write_text("temporary artifact", encoding="utf-8")
    executor = ManualExecutor()
    app = create_app(
        str(tmp_path / "agent.db"),
        artifact_roots=[artifact_root],
        runtime=CompletingRuntime(),
        executor=executor,
    )
    with TestClient(app) as client:
        thread = client.post("/api/threads", json={}).json()
        run = client.post(
            "/api/threads/%s/runs" % thread["id"],
            json={"input": "生成临时产物"},
        ).json()
        store = app.state.store
        store.begin_run(run["id"])
        store.add_artifact(
            run["id"],
            {"kind": "file", "name": artifact_file.name, "path": str(artifact_file)},
        )

        response = client.delete("/api/threads/%s" % thread["id"])
        assert response.status_code == 204
        assert not artifact_file.exists()
        assert client.get("/api/threads/%s" % thread["id"]).status_code == 404


def test_tool_business_errors_are_persisted_as_failed_calls():
    runtime = OpenAIAgentsRuntime()
    result = runtime._tool_completed(
        SimpleNamespace(call_id="sql_error", raw_item={}, output="SQL 执行错误: no such table"),
        {"sql_error": {"name": "sql_query", "tool": "sql_query"}},
    )
    assert result["success"] is False
    assert result["status"] == "failed"
