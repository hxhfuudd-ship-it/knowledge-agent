"""Durable capability leases survive live Plugin/Skill changes and tampering."""

from __future__ import annotations

import json
import sqlite3
from concurrent.futures import Future
from pathlib import Path

from src.harness.contracts import RuntimeEvent, TurnRequest
from src.harness.execution_snapshot import build_execution_snapshot
from src.harness.service import AgentHarness
from src.permissions import ToolPolicy
from src.sessions.store import SessionStore
from src.skills import SkillRegistry
from src.skills.definition import SkillDefinition
from src.tools.base import Tool


class SnapshotLifecycleTool(Tool):
    name = "snapshot_lifecycle_tool"
    description = "A deterministic read-only tool used by Harness lifecycle tests."
    parameters = {"type": "object", "properties": {}, "additionalProperties": False}
    policy = ToolPolicy(risk_level="low", read_only=True, idempotent=True)

    def execute(self, **_kwargs) -> str:
        return "ok"


class ManualExecutor:
    def __init__(self):
        self.tasks: list[tuple[Future, object, tuple[object, ...], dict[str, object]]] = []

    def submit(self, function, *args, **kwargs):
        future = Future()
        self.tasks.append((future, function, args, kwargs))
        return future

    def run_next(self):
        future, function, args, kwargs = self.tasks.pop(0)
        try:
            result = function(*args, **kwargs)
        except Exception as exc:  # pragma: no cover - Future mirrors Executor behavior.
            future.set_exception(exc)
        else:
            future.set_result(result)


class LifecycleRuntime:
    approval_mode = "run_state"

    def __init__(self, *, approval_first: bool = False):
        self.approval_first = approval_first
        self.calls: list[TurnRequest] = []
        self._paused_threads: set[str] = set()

    def execute(self, request: TurnRequest):
        self.calls.append(request)
        if self.approval_first and request.thread_id not in self._paused_threads:
            self._paused_threads.add(request.thread_id)
            yield RuntimeEvent(
                "approvals_required",
                {
                    "items": [
                        {
                            "tool_call_id": "snapshot-approval",
                            "tool": "snapshot_lifecycle_tool",
                            "input": {},
                            "reason": "lifecycle test",
                            "risk_level": "low",
                        }
                    ],
                    "runtime_state": {"checkpoint": "sdk-state"},
                },
            )
            return
        yield RuntimeEvent("completed", {"response": "completed", "trace": {}})


def _snapshot(tmp_path: Path, instructions: str):
    skill_root = tmp_path / "skills" / "frozen-skill"
    skill_root.mkdir(parents=True, exist_ok=True)
    (skill_root / "SKILL.md").write_text(instructions, encoding="utf-8")
    registry = SkillRegistry(
        [
            SkillDefinition(
                name="frozen-skill",
                description="A frozen lifecycle Skill",
                instructions=instructions,
                allowed_tools=("snapshot_lifecycle_tool",),
                keywords=("frozen",),
                compatibility_aliases=(),
                source_path=skill_root / "SKILL.md",
                metadata={"version": "1"},
            )
        ]
    )
    return build_execution_snapshot(
        harness_version="0.2.0",
        event_schema_version="1",
        base_instructions="BASE %s" % instructions,
        base_instructions_version="test-base",
        provider="scripted",
        model="test-model",
        skill_registry=registry,
        tools=[SnapshotLifecycleTool()],
        policy_profile={"name": "test-policy", "version": "1"},
        sandbox_profile={"name": "test-sandbox", "version": "1", "enforceable_dimensions": []},
        context_limits={"max_history_messages": 10},
        loop_limits={"max_turns": 3},
        model_settings={"temperature": 0},
    )


def test_queued_run_uses_original_snapshot_after_live_capability_change(tmp_path: Path):
    store = SessionStore(str(tmp_path / "queued.sqlite3"))
    executor = ManualExecutor()
    runtime = LifecycleRuntime()
    first = _snapshot(tmp_path, "FIRST")
    second = _snapshot(tmp_path, "SECOND")
    current = [first]
    provider_calls = 0

    def provider():
        nonlocal provider_calls
        provider_calls += 1
        return current[0]

    harness = AgentHarness(
        store,
        runtime=runtime,
        executor=executor,
        execution_snapshot_provider=provider,
    )
    try:
        thread = store.create_thread("queued snapshot")
        _, run = harness.start_run_with_input(thread["id"], "run")
        current[0] = second
        executor.run_next()

        assert provider_calls == 1
        assert runtime.calls[0].execution_snapshot_hash == first.snapshot_hash
        assert runtime.calls[0].execution_snapshot_hash != second.snapshot_hash
        assert runtime.calls[0].execution_snapshot["base_instructions"]["text"] == "BASE FIRST"
        assert store.get_run(run["id"])["status"] == "completed"
    finally:
        harness.shutdown()


def test_approval_resume_keeps_snapshot_and_fails_closed_on_checkpoint_tamper(tmp_path: Path):
    store = SessionStore(str(tmp_path / "approval.sqlite3"))
    executor = ManualExecutor()
    runtime = LifecycleRuntime(approval_first=True)
    first = _snapshot(tmp_path, "FIRST")
    second = _snapshot(tmp_path, "SECOND")
    current = [first]
    provider_calls = 0

    def provider():
        nonlocal provider_calls
        provider_calls += 1
        return current[0]

    harness = AgentHarness(
        store,
        runtime=runtime,
        executor=executor,
        execution_snapshot_provider=provider,
    )
    try:
        thread = store.create_thread("approval snapshot")
        _, run = harness.start_run_with_input(thread["id"], "run")
        executor.run_next()
        paused = store.get_run(run["id"])
        assert paused["status"] == "requires_action"
        checkpoint = store.get_runtime_state(run["id"])
        assert checkpoint["execution_snapshot_hash"] == first.snapshot_hash

        current[0] = second
        approval = store.list_approvals(run["id"])[0]
        harness.decide_approval(approval["id"], approved=True, note="continue")
        executor.run_next()

        assert provider_calls == 1
        assert len(runtime.calls) == 2
        assert runtime.calls[1].execution_snapshot_hash == first.snapshot_hash
        assert runtime.calls[1].resume_state == {"checkpoint": "sdk-state"}
        assert store.get_run(run["id"])["status"] == "completed"

        # A changed opaque checkpoint must not be replayed under the frozen Run.
        thread2 = store.create_thread("tampered checkpoint")
        _, run2 = harness.start_run_with_input(thread2["id"], "run")
        executor.run_next()
        original = store.get_runtime_state(run2["id"])
        tampered = {**original, "execution_snapshot_hash": "0" * 64}
        with sqlite3.connect(store.database_path) as connection:
            connection.execute(
                "UPDATE runs SET runtime_state_json = ? WHERE id = ?",
                (json.dumps(tampered, sort_keys=True), run2["id"]),
            )
        approval2 = store.list_approvals(run2["id"])[0]
        harness.decide_approval(approval2["id"], approved=True, note="continue")
        executor.run_next()

        failed = store.get_run(run2["id"])
        assert failed["status"] == "failed"
        assert failed["result"]["category"] == "capability_mismatch"
        assert failed["result"]["mismatches"][0]["component"] == "snapshot_hash"
        assert len(runtime.calls) == 3
    finally:
        harness.shutdown()
