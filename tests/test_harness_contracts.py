"""Contracts for the production Harness runtime boundary."""

from src.harness.contracts import (
    LegacyRuntimeAdapter,
    RuntimeEvent,
    TurnRequest,
    as_managed_runtime,
)


class LegacyRuntime:
    def __init__(self):
        self.received = None

    def stream(self, **kwargs):
        self.received = kwargs
        yield RuntimeEvent("completed", {"response": "ok"})


class ManagedRuntimeDouble:
    def execute(self, request):
        yield RuntimeEvent("completed", {"response": request.prompt})


def test_legacy_runtime_adapter_forwards_turn_request_without_changing_shape():
    runtime = LegacyRuntime()
    cancelled = lambda: False
    request = TurnRequest(
        thread_id="thread-1",
        history=[{"role": "user", "content": "before"}],
        prompt="now",
        approved_tools={"calculator"},
        resume_state={"checkpoint": 1},
        approval_decisions={"call-1": {"status": "approved"}},
        cancel_requested=cancelled,
    )

    managed = as_managed_runtime(runtime)

    assert isinstance(managed, LegacyRuntimeAdapter)
    assert list(managed.execute(request)) == [RuntimeEvent("completed", {"response": "ok"})]
    assert runtime.received == {
        "thread_id": request.thread_id,
        "history": request.history,
        "prompt": request.prompt,
        "approved_tools": request.approved_tools,
        "resume_state": request.resume_state,
        "approval_decisions": request.approval_decisions,
        "cancel_requested": cancelled,
    }


def test_as_managed_runtime_preserves_native_managed_runtime():
    runtime = ManagedRuntimeDouble()
    request = TurnRequest(
        thread_id="thread-1",
        history=[],
        prompt="answer",
        approved_tools=set(),
    )

    assert as_managed_runtime(runtime) is runtime
    assert list(runtime.execute(request)) == [RuntimeEvent("completed", {"response": "answer"})]
