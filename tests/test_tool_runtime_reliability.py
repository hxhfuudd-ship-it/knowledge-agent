"""Conformance tests for the durable Tool intent/effect/settlement boundary."""

from __future__ import annotations

import asyncio
import time
from pathlib import Path
from concurrent.futures import Future
from types import SimpleNamespace

import pytest

from src.agent.runtime import OpenAIAgentsRuntime
from src.harness.service import AgentHarness
from src.harness.state_machine import project_v1_run_status
from src.harness.tool_runtime import ReplayDecision, ToolRuntime, assess_replay
from src.harness.event_reducer import AppendEventAction
from src.harness.contracts import RuntimeEvent
from src.permissions.policy import ToolPolicy
from src.sessions.store import InvalidState, SessionStore


def _run(tmp_path: Path):
    store = SessionStore(str(tmp_path / "agent.db"))
    thread = store.create_thread("tool reliability")
    message, turn, run = store.create_turn_with_message_and_run(thread["id"], "run a tool")
    store.begin_run(run["id"])
    return store, thread, message, turn, run


class _ManualExecutor:
    def submit(self, function, *args, **kwargs):
        future = Future()
        # Keep the retry queued for inspection; do not contact a model.
        future.set_result(None)
        return future


class _IdleRuntime:
    def stream(self, **_kwargs):
        if False:
            yield None


def test_intent_is_durable_before_effect_and_settlement_is_idempotent(tmp_path: Path):
    store, _thread, _message, turn, run = _run(tmp_path)
    runtime = ToolRuntime(store, run_id=run["id"], turn_id=turn["id"], capability_hash="snapshot")

    intent = runtime.prepare_intent(
        tool_call_id="call_1",
        tool_name="write_file",
        arguments={"path": "out.txt", "content": "hello"},
        policy={"destructive": True},
    )
    assert store.get_tool_intent(intent["id"])["state"] == "intent"
    assert store.get_tool_intent(intent["id"])["item_id"]
    assert store.list_event_records(run["id"])[-1]["type"] == "tool/intent"

    runtime.begin_effect(intent["id"])
    settled = runtime.settle(intent["id"], {"success": True, "output": "receipt-1"})
    assert settled["state"] == "settled"
    assert runtime.settle(intent["id"], {"success": True, "output": "ignored"})["state"] == "settled"
    assert [item["state"] for item in store.list_tool_intents(run["id"])] == ["settled"]


def test_canonical_tool_item_keeps_intent_metadata_through_effect_and_settlement(tmp_path: Path):
    store, _thread, _message, turn, run = _run(tmp_path)
    runtime = ToolRuntime(store, run_id=run["id"], turn_id=turn["id"], capability_hash="snapshot")

    intent = runtime.prepare_intent(
        tool_call_id="call_item_contract",
        tool_name="write_file",
        arguments={"path": "out.txt", "content": "hello"},
        replay_policy="never",
    )
    runtime.begin_effect(intent["id"])
    runtime.settle(intent["id"], {"success": True, "output": "receipt-1"})

    item = store.get_item(intent["item_id"])
    payload = item["payload"]
    assert item["status"] == "completed"
    assert payload["input"] == {"content": "hello", "path": "out.txt"}
    assert payload["capability_hash"] == "snapshot"
    assert payload["idempotency_key"] == intent["idempotency_key"]
    assert payload["replay_policy"] == "never"
    assert payload["effect"]["effect_status"] == "in_progress"
    assert payload["settlement"]["output"] == "receipt-1"


def test_settlement_cannot_skip_effect_or_reconcile_a_known_intent(tmp_path: Path):
    store, _thread, _message, turn, run = _run(tmp_path)
    runtime = ToolRuntime(store, run_id=run["id"], turn_id=turn["id"])
    intent = runtime.prepare_intent(
        tool_call_id="skip_effect",
        tool_name="write_file",
        arguments={"path": "out.txt"},
    )

    with pytest.raises(InvalidState, match="effect phase"):
        store.settle_tool_intent(intent["id"], {"success": True, "output": "applied"})
    with pytest.raises(InvalidState, match="effect_unknown"):
        store.reconcile_tool_intent(intent["id"], "not_applied", note="not an unknown effect")

    runtime.begin_effect(intent["id"])
    with pytest.raises(InvalidState, match="effect_unknown"):
        store.reconcile_tool_intent(intent["id"], "not_applied", note="effect is known")


def test_compatibility_runtime_persists_effect_before_settlement(tmp_path: Path):
    store, _thread, _message, _turn, run = _run(tmp_path)
    harness = AgentHarness(store, runtime=_IdleRuntime(), executor=_ManualExecutor())

    harness._persist_tool_phase(
        run["id"],
        RuntimeEvent(
            "tool_started",
            {"tool_call_id": "compat_call", "tool": "write_file", "input": {"path": "out.txt"}},
        ),
        snapshot_hash="snapshot",
    )
    intent = store.get_tool_intent_by_call(run["id"], "compat_call")
    assert intent is not None
    assert intent["state"] == "effect"

    harness._persist_tool_phase(
        run["id"],
        RuntimeEvent(
            "tool_completed",
            {
                "tool_call_id": "compat_call",
                "tool": "write_file",
                "success": True,
                "output": "done",
            },
        ),
        snapshot_hash="snapshot",
    )
    assert store.get_tool_intent(intent["id"])["state"] == "settled"
    assert [event["type"] for event in store.list_event_records(run["id"])] == [
        "run/created",
        "run/status",
        "tool/intent",
        "tool/effect",
        "tool/settled",
    ]


def test_sdk_bridge_fails_closed_when_settlement_is_not_durable(tmp_path: Path):
    store, _thread, _message, turn, run = _run(tmp_path)

    class FailingSettlementRuntime(ToolRuntime):
        def __init__(self):
            super().__init__(store, run_id=run["id"], turn_id=turn["id"])
            self.marked: tuple[str, str] | None = None

        def settle(self, intent_id, outcome, *, event_payload=None):
            raise RuntimeError("database unavailable")

        def mark_effect_unknown(self, intent_id, *, reason="effect_unknown"):
            self.marked = (str(intent_id), str(reason))
            return {"state": "effect_unknown"}

    class Tool:
        name = "write_file"
        description = "test"
        parameters = {"type": "object", "properties": {}, "required": []}
        policy = ToolPolicy(read_only=True)

        def policy_dict(self):
            return self.policy.to_dict()

        def execute(self):
            return "done"

    tool_runtime = FailingSettlementRuntime()
    sdk_tool = OpenAIAgentsRuntime()._bridge_tool(Tool(), set(), tool_runtime=tool_runtime)
    with pytest.raises(RuntimeError, match="durably settled"):
        asyncio.run(
            sdk_tool.on_invoke_tool(
                SimpleNamespace(tool_call_id="sdk_settlement_failure"),
                "{}",
            )
        )
    assert tool_runtime.marked is not None
    assert tool_runtime.marked[1] == "settlement_persistence_failed"


def test_tool_runtime_does_not_start_effect_after_cancellation(tmp_path: Path):
    store, _thread, _message, turn, run = _run(tmp_path)
    runtime = ToolRuntime(
        store,
        run_id=run["id"],
        turn_id=turn["id"],
        cancel_requested=lambda: True,
    )
    intent = runtime.prepare_intent(tool_call_id="cancel_before_effect", tool_name="write_file", arguments={})

    with pytest.raises(RuntimeError, match="cancelled before it started"):
        runtime.begin_effect(intent["id"])
    assert store.get_tool_intent(intent["id"])["state"] == "intent"


def test_sdk_bridge_read_only_failure_is_settled_without_reconciliation(tmp_path: Path):
    store, _thread, _message, turn, run = _run(tmp_path)

    class FailingReadOnlyTool:
        name = "read_only_tool"
        description = "test"
        parameters = {"type": "object", "properties": {}, "required": []}
        policy = ToolPolicy(read_only=True)

        def policy_dict(self):
            return self.policy.to_dict()

        def execute(self):
            raise RuntimeError("read failed")

    runtime = ToolRuntime(store, run_id=run["id"], turn_id=turn["id"])
    sdk_tool = OpenAIAgentsRuntime()._bridge_tool(FailingReadOnlyTool(), set(), tool_runtime=runtime)
    output = asyncio.run(
        sdk_tool.on_invoke_tool(
            SimpleNamespace(tool_call_id="sdk_read_failure"),
            "{}",
        )
    )
    assert output == "工具执行错误: read failed"
    intent = store.get_tool_intent_by_call(run["id"], "sdk_read_failure")
    assert intent is not None
    assert intent["state"] == "settled"
    assert intent["settlement"]["effect_status"] == "failed"
    assert intent["needs_reconciliation"] is False


def test_sdk_bridge_side_effecting_timeout_fails_closed_as_unknown_effect(tmp_path: Path):
    store, _thread, _message, turn, run = _run(tmp_path)

    class SlowTool:
        name = "slow_tool"
        description = "test"
        parameters = {"type": "object", "properties": {}, "required": []}
        policy = ToolPolicy(read_only=False)
        timeout_seconds = 0.01

        def policy_dict(self):
            return self.policy.to_dict()

        def execute(self):
            time.sleep(0.1)
            return "late"

    runtime = ToolRuntime(store, run_id=run["id"], turn_id=turn["id"])
    sdk_tool = OpenAIAgentsRuntime()._bridge_tool(SlowTool(), set(), tool_runtime=runtime)
    with pytest.raises(RuntimeError, match="unknown"):
        asyncio.run(
            sdk_tool.on_invoke_tool(
                SimpleNamespace(tool_call_id="sdk_timeout"),
                "{}",
            )
        )
    intent = store.get_tool_intent_by_call(run["id"], "sdk_timeout")
    assert intent is not None
    assert intent["state"] == "effect_unknown"
    assert intent["needs_reconciliation"] is True


def test_replay_assessment_requires_explicit_downstream_idempotency_evidence():
    base = {
        "state": "settled",
        "idempotency_key": "tool:run_1:call_1",
        "settlement": {"effect_status": "applied"},
    }
    blocked = assess_replay({**base, "replay_policy": "never"})
    assert blocked.decision == ReplayDecision.DENY.value

    safe = assess_replay({**base, "replay_policy": "safe"})
    assert safe.allowed is True

    idempotent = assess_replay({**base, "replay_policy": "downstream_idempotent"})
    assert idempotent.decision == ReplayDecision.REQUIRE_VERIFICATION.value

    proven = assess_replay(
        {
            **base,
            "replay_policy": "downstream_idempotent",
            "settlement": {
                "effect_status": "applied",
                "metadata": {
                    "idempotency_key_enforced": True,
                    "idempotency_key": "tool:run_1:call_1",
                },
            },
        }
    )
    assert proven.allowed is True

    wrong_key = assess_replay(
        {
            **base,
            "replay_policy": "downstream_idempotent",
            "settlement": {
                "effect_status": "applied",
                "metadata": {
                    "idempotency_key_enforced": True,
                    "idempotency_key": "tool:run_1:other_call",
                },
            },
        }
    )
    assert wrong_key.decision == ReplayDecision.REQUIRE_VERIFICATION.value


def test_replay_assessment_requires_and_uses_verify_before_retry_verifier():
    intent = {
        "state": "settled",
        "replay_policy": "verify_before_retry",
        "settlement": {"effect_status": "not_applied"},
    }
    missing = assess_replay(intent)
    assert missing.decision == ReplayDecision.REQUIRE_VERIFICATION.value

    rejected = assess_replay(intent, verifier=lambda _intent: False)
    assert rejected.decision == ReplayDecision.DENY.value

    accepted = assess_replay(
        intent,
        verifier=lambda _intent: {"verified": True, "effect_status": "not_applied"},
    )
    assert accepted.allowed is True

    applied = assess_replay(
        {
            **intent,
            "settlement": {"effect_status": "not_applied"},
        },
        verifier=lambda _intent: {"verified": True, "effect_status": "applied"},
    )
    assert applied.decision == ReplayDecision.DENY.value

    reconciled = assess_replay(
        {
            **intent,
            "settlement": {"effect_status": "not_applied", "reconciled": True},
        }
    )
    assert reconciled.allowed is True


def test_retry_gate_blocks_failed_run_that_already_applied_never_tool(tmp_path: Path):
    store, _thread, _message, turn, run = _run(tmp_path)
    runtime = ToolRuntime(store, run_id=run["id"], turn_id=turn["id"])
    intent = runtime.prepare_intent(
        tool_call_id="applied_side_effect",
        tool_name="write_file",
        arguments={"path": "out.txt"},
        replay_policy="never",
    )
    runtime.begin_effect(intent["id"])
    runtime.settle(intent["id"], {"success": True, "output": "written"})
    store.fail_run(run["id"], "model failed after the write")

    with pytest.raises(InvalidState, match="replay blocked"):
        AgentHarness(store, runtime=_IdleRuntime(), executor=_ManualExecutor()).retry(run["id"])


def test_reducer_tool_started_reserves_intent_in_the_same_transaction(tmp_path: Path):
    store, _thread, _message, turn, run = _run(tmp_path)
    store.apply_reducer_actions(
        run["id"],
        (
            AppendEventAction(
                "tool.started",
                {"tool_call_id": "reducer_call", "tool": "calculator", "input": {"x": 1}},
            ),
        ),
    )
    intents = store.list_tool_intents(run["id"])
    assert len(intents) == 1
    assert intents[0]["item_id"]
    assert store.list_event_records(run["id"])[-1]["type"] == "item/started"


def test_duplicate_tool_call_is_idempotent_but_conflicting_arguments_are_rejected(tmp_path: Path):
    store, _thread, _message, turn, run = _run(tmp_path)
    runtime = ToolRuntime(store, run_id=run["id"], turn_id=turn["id"])
    first = runtime.prepare_intent(tool_call_id="same", tool_name="calculator", arguments={"x": 1})
    second = runtime.prepare_intent(tool_call_id="same", tool_name="calculator", arguments={"x": 1})
    assert second["id"] == first["id"]
    with pytest.raises(InvalidState, match="different arguments"):
        runtime.prepare_intent(tool_call_id="same", tool_name="calculator", arguments={"x": 2})


def test_logical_idempotency_key_is_reused_across_retry_attempts(tmp_path: Path):
    store, _thread, _message, turn, run = _run(tmp_path)
    first_runtime = ToolRuntime(store, run_id=run["id"], turn_id=turn["id"])
    first = first_runtime.prepare_intent(
        tool_call_id="provider_call_1",
        tool_name="write_file",
        arguments={"path": "out.txt", "content": "hello"},
        replay_policy="safe",
    )
    first_runtime.begin_effect(first["id"])
    first_runtime.settle(first["id"], {"success": True, "output": "written"})
    store.fail_run(run["id"], "transient model failure")

    retry = AgentHarness(
        store,
        runtime=_IdleRuntime(),
        executor=_ManualExecutor(),
    ).retry(run["id"])
    store.begin_run(retry["id"])
    retry_runtime = ToolRuntime(store, run_id=retry["id"], turn_id=turn["id"])
    second = retry_runtime.prepare_intent(
        tool_call_id="provider_call_2",
        tool_name="write_file",
        arguments={"path": "out.txt", "content": "hello"},
        replay_policy="safe",
    )

    assert second["logical_idempotency_key"] == first["logical_idempotency_key"]
    assert second["idempotency_key"] != first["idempotency_key"]


def test_identical_calls_in_one_attempt_receive_distinct_logical_keys(tmp_path: Path):
    store, _thread, _message, turn, run = _run(tmp_path)
    runtime = ToolRuntime(store, run_id=run["id"], turn_id=turn["id"])
    first = runtime.prepare_intent(
        tool_call_id="same_args_1",
        tool_name="calculator",
        arguments={"x": 1},
        replay_policy="safe",
    )
    second = runtime.prepare_intent(
        tool_call_id="same_args_2",
        tool_name="calculator",
        arguments={"x": 1},
        replay_policy="safe",
    )
    assert first["logical_idempotency_key"] != second["logical_idempotency_key"]


def test_identical_arguments_are_matched_fifo_for_distinct_call_ids(tmp_path: Path):
    store, _thread, _message, turn, run = _run(tmp_path)
    runtime = ToolRuntime(store, run_id=run["id"], turn_id=turn["id"])
    first = runtime.prepare_intent(tool_call_id="c1", tool_name="calculator", arguments={"x": 1})
    second = runtime.prepare_intent(tool_call_id="c2", tool_name="calculator", arguments={"x": 1})
    assert runtime.lookup_intent(tool_name="calculator", arguments={"x": 1})["id"] == first["id"]
    assert runtime.lookup_intent(tool_name="calculator", arguments={"x": 1})["id"] == second["id"]


def test_crash_after_effect_marks_interrupted_and_needs_reconciliation(tmp_path: Path):
    store, _thread, _message, turn, run = _run(tmp_path)
    runtime = ToolRuntime(store, run_id=run["id"], turn_id=turn["id"])
    intent = runtime.prepare_intent(
        tool_call_id="non_idempotent",
        tool_name="send_email",
        arguments={"to": "user@example.com"},
        policy={"destructive": True},
    )
    runtime.begin_effect(intent["id"])

    # Simulate process death: a fresh Harness/store owner performs startup
    # recovery and must not replay the external effect.
    recovered = store.recover_active_runs()
    assert recovered == []
    assert store.get_run(run["id"])["status"] == "failed"
    assert project_v1_run_status(store.get_run(run["id"])).value == "interrupted"
    recovered_intent = store.get_tool_intent(intent["id"])
    assert recovered_intent["state"] == "effect_unknown"
    assert recovered_intent["needs_reconciliation"] is True
    with pytest.raises(InvalidState, match="reconciliation"):
        AgentHarness(store).retry(run["id"])


def test_crash_before_effect_closes_intent_as_not_applied_and_allows_retry(tmp_path: Path):
    store, _thread, _message, turn, run = _run(tmp_path)
    runtime = ToolRuntime(store, run_id=run["id"], turn_id=turn["id"])
    intent = runtime.prepare_intent(
        tool_call_id="never_started",
        tool_name="write_file",
        arguments={"path": "out.txt"},
        policy={"destructive": True},
    )

    store.recover_active_runs()
    recovered_intent = store.get_tool_intent(intent["id"])
    assert recovered_intent["state"] == "settled"
    assert recovered_intent["settlement"]["effect_status"] == "not_applied"
    assert project_v1_run_status(store.get_run(run["id"])).value == "failed"
    retry = AgentHarness(store, runtime=_IdleRuntime(), executor=_ManualExecutor()).retry(run["id"])
    assert retry["retry_of_run_id"] == run["id"]


def test_effect_unknown_verifier_can_reconcile_not_applied_before_retry(tmp_path: Path):
    store, _thread, _message, turn, run = _run(tmp_path)
    runtime = ToolRuntime(store, run_id=run["id"], turn_id=turn["id"])
    intent = runtime.prepare_intent(
        tool_call_id="verifiable_unknown",
        tool_name="write_file",
        arguments={"path": "out.txt"},
        policy={"destructive": True},
    )
    runtime.begin_effect(intent["id"])
    store.recover_active_runs()

    verifier_calls = []

    def verifier(value):
        verifier_calls.append(value["id"])
        return {
            "disposition": "not_applied",
            "reference": "audit-123",
            "evidence": "downstream lookup",
        }

    harness = AgentHarness(
        store,
        runtime=_IdleRuntime(),
        executor=_ManualExecutor(),
        replay_verifiers={"write_file": verifier},
    )
    retry = harness.retry(run["id"])
    assert retry["retry_of_run_id"] == run["id"]
    assert verifier_calls == [intent["id"]]
    reconciled = store.get_tool_intent(intent["id"])
    assert reconciled["state"] == "settled"
    assert reconciled["settlement"]["effect_status"] == "not_applied"
    assert reconciled["settlement"]["metadata"]["verifier"]["disposition"] == "not_applied"


@pytest.mark.parametrize("disposition", ["applied", "unknown", "invalid"])
def test_effect_unknown_verifier_does_not_allow_uncertain_retry(tmp_path: Path, disposition: str):
    store, _thread, _message, turn, run = _run(tmp_path)
    runtime = ToolRuntime(store, run_id=run["id"], turn_id=turn["id"])
    intent = runtime.prepare_intent(
        tool_call_id="verifier_blocks",
        tool_name="write_file",
        arguments={"path": "out.txt"},
        policy={"destructive": True},
    )
    runtime.begin_effect(intent["id"])
    store.recover_active_runs()

    harness = AgentHarness(
        store,
        runtime=_IdleRuntime(),
        executor=_ManualExecutor(),
        replay_verifiers={"write_file": lambda _intent: {"disposition": disposition}},
    )
    with pytest.raises(InvalidState, match="replay"):
        harness.retry(run["id"])
    if disposition == "applied":
        assert store.get_tool_intent(intent["id"])["settlement"]["effect_status"] == "applied"
    else:
        assert store.get_tool_intent(intent["id"])["state"] == "effect_unknown"


def test_reconciling_not_applied_allows_a_new_attempt_without_reopening_run(tmp_path: Path):
    store, thread, message, turn, run = _run(tmp_path)
    runtime = ToolRuntime(store, run_id=run["id"], turn_id=turn["id"])
    intent = runtime.prepare_intent(
        tool_call_id="maybe_write",
        tool_name="write_file",
        arguments={"path": "out.txt"},
        policy={"destructive": True},
    )
    runtime.begin_effect(intent["id"])
    store.recover_active_runs()
    reconciled = store.reconcile_tool_intent(intent["id"], "not_applied", note="verified absent")
    assert reconciled["state"] == "settled"
    assert store.get_run(run["id"])["result"]["needs_reconciliation"] is False
    retry = AgentHarness(store, runtime=_IdleRuntime(), executor=_ManualExecutor()).retry(run["id"])
    assert retry["id"] != run["id"]
    assert retry["retry_of_run_id"] == run["id"]
    assert store.get_run(run["id"])["status"] == "failed"  # historical attempt stays closed
    replay_events = [
        event
        for event in store.list_event_records(run["id"])
        if event["type"] == "run/replayAssessed"
    ]
    assert replay_events
    assert replay_events[-1]["payload"]["assessment"]["decision"] == "allow"


def test_cancel_with_unsettled_effect_fails_closed_as_interrupted(tmp_path: Path):
    store, _thread, _message, turn, run = _run(tmp_path)
    runtime = ToolRuntime(store, run_id=run["id"], turn_id=turn["id"])
    intent = runtime.prepare_intent(
        tool_call_id="cancel_race",
        tool_name="write_file",
        arguments={"path": "out.txt"},
        policy={"destructive": True},
    )
    runtime.begin_effect(intent["id"])
    cancelled = store.cancel_run(run["id"])
    assert cancelled["status"] == "failed"
    assert project_v1_run_status(store.get_run(run["id"])).value == "interrupted"
    assert store.get_tool_intent(intent["id"])["state"] == "effect_unknown"


def test_cancel_before_effect_is_cleanly_cancelled(tmp_path: Path):
    store, _thread, _message, turn, run = _run(tmp_path)
    runtime = ToolRuntime(store, run_id=run["id"], turn_id=turn["id"])
    intent = runtime.prepare_intent(
        tool_call_id="cancel_before_start",
        tool_name="write_file",
        arguments={"path": "out.txt"},
    )

    cancelled = store.cancel_run(run["id"])
    assert cancelled["status"] == "cancelled"
    assert project_v1_run_status(cancelled).value == "cancelled"
    assert store.get_tool_intent(intent["id"])["settlement"]["effect_status"] == "not_applied"
