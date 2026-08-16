"""Composition-root wiring for production ExecutionSnapshot construction."""

from __future__ import annotations

import json
from concurrent.futures import Future
from pathlib import Path

from fastapi.testclient import TestClient

from src.agent.instructions import BASE_SYSTEM_PROMPT
from src.agent.runtime import RuntimeEvent
from src.api.app import BASE_SYSTEM_PROMPT_VERSION, create_app


class ImmediateExecutor:
    def submit(self, function, *args, **kwargs):
        future = Future()
        try:
            future.set_result(function(*args, **kwargs))
        except Exception as exc:  # pragma: no cover - mirrors Executor behavior
            future.set_exception(exc)
        return future


class FakeRuntime:
    def stream(self, **_kwargs):
        yield RuntimeEvent("completed", {"response": "fake runtime answer", "trace": {}})


def test_create_app_wires_one_harness_and_freezes_production_capabilities(tmp_path: Path, monkeypatch) -> None:
    values = {
        "llm.provider": "openai",
        "llm.model": "gpt-test",
        "llm.base_url": "https://example.invalid/v1",
        "llm.api_key_env": "TEST_API_KEY",
        "llm.temperature": 0.2,
        "llm.max_tokens": 2048,
        "agent.max_iterations": 7,
    }
    monkeypatch.setattr("src.api.app.config.get", lambda key, default=None: values.get(key, default))
    monkeypatch.setenv("TEST_API_KEY", "raw-secret-must-not-be-snapshotted")

    app = create_app(
        str(tmp_path / "agent.db"),
        runtime=FakeRuntime(),
        executor=ImmediateExecutor(),
        bundled_plugins_dir=Path(__file__).parent.parent / "plugins",
        host_skills_dir=Path(__file__).parent.parent / "skills",
    )

    assert app.state.harness is app.state.run_service
    assert app.state.harness._execution_snapshot_provider is app.state.execution_snapshot_provider

    with TestClient(app) as client:
        thread = client.post("/api/threads", json={}).json()
        response = client.post(
            "/api/threads/%s/runs" % thread["id"],
            json={"input": "生成一个快照"},
        )
        assert response.status_code == 202
        run = response.json()
        assert "execution_snapshot_hash" not in run

    persisted = app.state.store.get_execution_snapshot(run["id"])
    snapshot = persisted["snapshot"]
    assert len(persisted["hash"]) == 64
    assert snapshot["schema_version"] == "2"
    assert snapshot["project_context"] is None
    assert snapshot["harness_version"] == "0.2.0"
    assert snapshot["event_schema_version"] == "1"
    assert snapshot["base_instructions"]["version"] == BASE_SYSTEM_PROMPT_VERSION
    assert snapshot["base_instructions"]["text"] == BASE_SYSTEM_PROMPT
    assert snapshot["provider"]["name"] == "openai"
    assert snapshot["provider"]["model"] == "gpt-test"
    assert snapshot["provider"]["credential_reference"] == "TEST_API_KEY"
    assert snapshot["provider"]["configuration"]["api_key_env"] == "TEST_API_KEY"
    assert snapshot["provider"]["model_settings"] == {"max_tokens": 2048, "temperature": 0.2}
    assert snapshot["policy_profile"]["decision_authority"] == "PermissionService"
    assert snapshot["sandbox_profile"]["network_isolation"] is False
    assert snapshot["limits"]["loop"]["max_turns"] == 7
    tool_names = {tool["name"] for tool in snapshot["tools"]}
    assert "calculator" in tool_names
    assert tool_names.isdisjoint({"sql_query", "csv_import", "list_tables", "describe_table"})
    assert snapshot["plugins"]
    assert snapshot["skills"]

    serialized = json.dumps(snapshot, ensure_ascii=False, sort_keys=True)
    assert "raw-secret-must-not-be-snapshotted" not in serialized
