"""Contract tests for the Harness-managed production runtime boundary."""

from src.agent.runtime import (
    AgentRuntime as CompatibilityAgentRuntime,
    OpenAIAgentsRuntime,
    RuntimeEvent as CompatibilityRuntimeEvent,
)
from src.harness.contracts import AgentRuntime, RuntimeEvent, TurnRequest


def test_legacy_runtime_types_are_canonical_harness_exports():
    assert CompatibilityAgentRuntime is AgentRuntime
    assert CompatibilityRuntimeEvent is RuntimeEvent


def test_openai_agents_runtime_execute_delegates_to_stream(monkeypatch):
    runtime = OpenAIAgentsRuntime()

    def cancellation_check():
        return False

    request = TurnRequest(
        thread_id="thr_contract",
        history=[{"role": "user", "content": "earlier"}],
        prompt="continue",
        approved_tools={"rag_search"},
        resume_state={"checkpoint": "state"},
        approval_decisions={"call_1": "approved"},
        cancel_requested=cancellation_check,
    )
    expected = [RuntimeEvent("completed", {"response": "done"})]
    captured = {}

    def fake_stream(**kwargs):
        captured.update(kwargs)
        return iter(expected)

    monkeypatch.setattr(runtime, "stream", fake_stream)

    assert list(runtime.execute(request)) == expected
    assert captured == {
        "thread_id": request.thread_id,
        "history": request.history,
        "prompt": request.prompt,
        "approved_tools": request.approved_tools,
        "resume_state": request.resume_state,
        "approval_decisions": request.approval_decisions,
        "cancel_requested": cancellation_check,
    }
