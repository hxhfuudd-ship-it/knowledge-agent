"""Deterministic runtime fixture for full system benchmark cases."""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

from src.harness.contracts import RuntimeEvent, TurnRequest
from src.harness.execution_snapshot import CapabilityMismatch, CapabilityMismatchError


class ScriptedRuntime:
    """Replay declared runtime phases while recording every Harness request."""

    approval_mode = "run_state"

    def __init__(self, script: dict[str, Any] | None = None):
        raw_script = script or {}
        phases = raw_script.get("phases")
        if phases is None:
            phases = [{"events": raw_script.get("events", [])}]
        self.phases = list(phases)
        self.calls: list[dict[str, Any]] = []

    def stream(
        self,
        *,
        thread_id: str,
        history: list[dict[str, Any]],
        prompt: str,
        approved_tools: set[str],
        resume_state: dict[str, Any] | None = None,
        approval_decisions: dict[str, dict[str, Any] | str] | None = None,
        cancel_requested=None,
    ) -> Iterator[RuntimeEvent]:
        return self._stream(
            thread_id=thread_id,
            history=history,
            prompt=prompt,
            approved_tools=approved_tools,
            resume_state=resume_state,
            approval_decisions=approval_decisions,
            cancel_requested=cancel_requested,
        )

    def execute(self, request: TurnRequest) -> Iterator[RuntimeEvent]:
        """Capture the managed request, including its frozen capabilities."""

        return self._stream(
            thread_id=request.thread_id,
            history=request.history,
            prompt=request.prompt,
            approved_tools=request.approved_tools,
            resume_state=request.resume_state,
            approval_decisions=request.approval_decisions,
            cancel_requested=request.cancel_requested,
            execution_snapshot=request.execution_snapshot,
            execution_snapshot_hash=request.execution_snapshot_hash,
        )

    def _stream(
        self,
        *,
        thread_id: str,
        history: list[dict[str, Any]],
        prompt: str,
        approved_tools: set[str],
        resume_state: dict[str, Any] | None = None,
        approval_decisions: dict[str, dict[str, Any] | str] | None = None,
        cancel_requested=None,
        execution_snapshot: dict[str, Any] | None = None,
        execution_snapshot_hash: str | None = None,
    ) -> Iterator[RuntimeEvent]:
        phase_index = len(self.calls)
        self.calls.append(
            {
                "phase": phase_index,
                "thread_id": thread_id,
                "history": history,
                "prompt": prompt,
                "approved_tools": sorted(approved_tools),
                "resume_state": resume_state,
                "approval_decisions": approval_decisions or {},
                "execution_snapshot": execution_snapshot,
                "execution_snapshot_hash": execution_snapshot_hash,
            }
        )
        if phase_index >= len(self.phases):
            raise RuntimeError("ScriptedRuntime has no phase %d" % phase_index)

        phase = self.phases[phase_index] or {}
        if phase.get("require_resume_state") and not resume_state:
            raise RuntimeError("ScriptedRuntime phase requires persisted resume state")
        if phase.get("require_approval_decisions") and not approval_decisions:
            raise RuntimeError("ScriptedRuntime phase requires persisted approval decisions")
        if phase.get("raise"):
            raise RuntimeError(str(phase["raise"]))
        if phase.get("capability_mismatch"):
            raw = phase["capability_mismatch"]
            if not isinstance(raw, dict):
                raw = {}
            raise CapabilityMismatchError(
                [
                    CapabilityMismatch(
                        capability_type=str(raw.get("capability_type") or "tool"),
                        capability_name=str(raw.get("capability_name") or "scripted-tool"),
                        component=str(raw.get("component") or "implementation"),
                        expected=str(raw.get("expected") or "frozen"),
                        actual=str(raw.get("actual") or "current"),
                    )
                ]
            )

        for raw_event in phase.get("events", []):
            if cancel_requested and cancel_requested():
                return
            if isinstance(raw_event, RuntimeEvent):
                yield raw_event
                continue
            yield RuntimeEvent(
                type=str(raw_event.get("type") or "runtime_event"),
                data=dict(raw_event.get("data") or {}),
            )


__all__ = ["ScriptedRuntime"]
