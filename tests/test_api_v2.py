"""Focused contract tests for the canonical Turn/Attempt transport."""

from __future__ import annotations

from concurrent.futures import Future

from fastapi.testclient import TestClient

from src.api.app import create_app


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


class IdleRuntime:
    def stream(self, **_kwargs):
        # The v2 route test replaces ``start_turn`` before dispatch.  This
        # runtime only keeps the app composition root independent of provider
        # credentials in the test process.
        if False:
            yield None


def test_canonical_turn_start_and_attempt_projection(tmp_path, monkeypatch):
    app = create_app(
        str(tmp_path / "agent.db"),
        runtime=IdleRuntime(),
        executor=ImmediateExecutor(),
    )
    store = app.state.store
    thread = store.create_thread("Canonical API")
    captured = {}

    def start_turn(thread_id, prompt, **kwargs):
        captured.update(thread_id=thread_id, prompt=prompt, kwargs=kwargs)
        return (
            {
                "id": "msg_v2",
                "thread_id": thread_id,
                "role": "user",
                "content": prompt,
                "metadata": kwargs.get("metadata", {}),
            },
            {
                "id": "turn_v2",
                "thread_id": thread_id,
                "status": "queued",
            },
            {
                "id": "run_v2",
                "thread_id": thread_id,
                "turn_id": "turn_v2",
                "status": "queued",
                "attempt": 1,
            },
        )

    monkeypatch.setattr(app.state.harness, "start_turn", start_turn, raising=False)
    monkeypatch.setattr(
        store,
        "get_turn",
        lambda turn_id: {"id": turn_id, "thread_id": thread["id"], "status": "queued"},
        raising=False,
    )
    monkeypatch.setattr(
        store,
        "get_run_identity",
        lambda run_id: {
            "run_id": run_id,
            "turn_id": "turn_v2",
            "attempt_ordinal": 1,
            "resume_count": 0,
            "legacy_attempt": 1,
        },
        raising=False,
    )

    with TestClient(app) as client:
        response = client.post(
            f"/api/threads/{thread['id']}/turns",
            json={"input": "给我一个结论", "approved_tools": ["calculator"]},
        )
        assert response.status_code == 202
        payload = response.json()
        assert payload["turn"]["id"] == "turn_v2"
        assert payload["run"]["turn_id"] == "turn_v2"
        assert payload["run"]["attempt_ordinal"] == 1
        assert captured["prompt"] == "给我一个结论"
        assert captured["kwargs"]["approved_tools"] == ["calculator"]

        invalid = client.post(
            f"/api/threads/{thread['id']}/turns",
            json={"input": "a", "content": "b"},
        )
        assert invalid.status_code == 422


def test_canonical_turn_start_uses_migrated_store_when_harness_compatibility_adapter_is_active(tmp_path):
    app = create_app(
        str(tmp_path / "agent.db"),
        runtime=IdleRuntime(),
        executor=ManualExecutor(),
    )
    with TestClient(app) as client:
        thread = client.post("/api/threads", json={}).json()
        response = client.post(
            f"/api/threads/{thread['id']}/turns",
            json={"input": "保留为一个 Turn"},
        )
        assert response.status_code == 202
        payload = response.json()
        assert payload["turn"]["id"].startswith("turn_")
        assert payload["run"]["turn_id"] == payload["turn"]["id"]

        turn = client.get(f"/api/turns/{payload['turn']['id']}")
        assert turn.status_code == 200
        assert turn.json()["thread_id"] == thread["id"]

        turns = client.get(f"/api/threads/{thread['id']}/turns")
        assert turns.status_code == 200
        assert [item["id"] for item in turns.json()["items"]] == [payload["turn"]["id"]]

        runs = client.get(f"/api/turns/{payload['turn']['id']}/runs")
        assert runs.status_code == 200
        assert [item["id"] for item in runs.json()["items"]] == [payload["run"]["id"]]

        # v1 list/get transports keep their existing fields while exposing
        # additive canonical identity for clients that progressively migrate.
        legacy_runs = client.get(f"/api/threads/{thread['id']}/runs")
        assert legacy_runs.status_code == 200
        assert legacy_runs.json()["items"][0]["turn_id"] == payload["turn"]["id"]
        single_run = client.get(f"/api/runs/{payload['run']['id']}")
        assert single_run.status_code == 200
        assert single_run.json()["attempt_ordinal"] == 1


def test_canonical_stream_projects_legacy_events_and_respects_cursor(tmp_path, monkeypatch):
    app = create_app(str(tmp_path / "agent.db"), runtime=IdleRuntime(), executor=ImmediateExecutor())
    store = app.state.store
    run = {"id": "run_stream", "status": "completed"}
    records = [
        {
            "id": 17,
            "sequence": 1,
            "run_id": "run_stream",
            "type": "run.completed",
            "payload": {"status": "completed"},
            "created_at": "2026-08-14T00:00:00Z",
        }
    ]
    monkeypatch.setattr(store, "get_run", lambda _run_id: run)
    monkeypatch.setattr(
        store,
        "get_run_identity",
        lambda run_id: {
            "run_id": run_id,
            "turn_id": "turn_stream",
            "attempt_ordinal": 1,
            "resume_count": 0,
            "legacy_attempt": 1,
        },
    )

    def list_event_records(_run_id, *, after_sequence, limit):
        return [item for item in records if item["sequence"] > after_sequence][:limit]

    monkeypatch.setattr(store, "list_event_records", list_event_records, raising=False)

    with TestClient(app) as client:
        response = client.get("/api/runs/run_stream/stream", headers={"Accept": "text/event-stream"})

    assert response.status_code == 200
    assert "event: run/completed" in response.text
    assert '"schema_version":2' in response.text
    assert "id: 17" in response.text


def test_approval_resolve_uses_one_canonical_decision_body(tmp_path, monkeypatch):
    app = create_app(str(tmp_path / "agent.db"), runtime=IdleRuntime(), executor=ImmediateExecutor())
    captured = {}

    def decide(approval_id, approved, note, *, remember=False):
        captured.update(approval_id=approval_id, approved=approved, note=note, remember=remember)
        return {"approval": {"id": approval_id, "status": "rejected"}, "run": {"id": "run_1"}}

    monkeypatch.setattr(app.state.harness, "decide_approval", decide)
    with TestClient(app) as client:
        response = client.post(
            "/api/approvals/apr_1/resolve",
            json={"decision": "rejected", "note": "不需要执行", "remember": True},
        )

    assert response.status_code == 202
    assert captured == {
        "approval_id": "apr_1",
        "approved": False,
        "note": "不需要执行",
        "remember": True,
    }


def test_canonical_event_and_item_collections_are_readable_without_changing_v1(tmp_path):
    app = create_app(str(tmp_path / "agent.db"), runtime=IdleRuntime(), executor=ManualExecutor())
    with TestClient(app) as client:
        thread = client.post("/api/threads", json={}).json()
        started = client.post(
            f"/api/threads/{thread['id']}/turns",
            json={"input": "读取 canonical records"},
        ).json()
        run_id = started["run"]["id"]
        turn_id = started["turn"]["id"]

        canonical = client.get(f"/api/runs/{run_id}/events?canonical=true")
        assert canonical.status_code == 200
        assert canonical.json()["items"][0]["type"] == "run/created"
        assert canonical.json()["items"][0]["sequence"] == 1

        v1 = client.get(f"/api/runs/{run_id}/events")
        assert v1.status_code == 200
        assert v1.json()["items"][0]["type"] == "run.created"

        assert client.get(f"/api/runs/{run_id}/items").status_code == 200
        assert client.get(f"/api/turns/{turn_id}/items").status_code == 200
