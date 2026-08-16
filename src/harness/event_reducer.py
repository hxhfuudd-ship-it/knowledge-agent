"""Pure reduction from normalized runtime events to current v1 store actions."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, TypeAlias

from .contracts import RuntimeEvent


@dataclass(frozen=True)
class AppendEventAction:
    event_type: str
    payload: dict[str, Any]


@dataclass(frozen=True)
class AddArtifactAction:
    artifact: dict[str, Any]


@dataclass(frozen=True)
class PauseForApprovalsAction:
    items: list[dict[str, Any]]
    runtime_state: dict[str, Any]


@dataclass(frozen=True)
class CompleteRunAction:
    response: str
    result: dict[str, Any]


@dataclass(frozen=True)
class FailRunAction:
    message: str
    details: dict[str, Any]


@dataclass(frozen=True)
class IgnoreAction:
    reason: str


ReducerAction: TypeAlias = (
    AppendEventAction
    | AddArtifactAction
    | PauseForApprovalsAction
    | CompleteRunAction
    | FailRunAction
    | IgnoreAction
)


class EventReducer:
    """Map one RuntimeEvent to deterministic v1 persistence actions."""

    def reduce(self, event: RuntimeEvent) -> tuple[ReducerAction, ...]:
        if event.type == "output_text_delta":
            return (AppendEventAction("message.delta", event.data),)
        if event.type == "skill_selected":
            return (AppendEventAction("skill.selected", event.data),)
        if event.type == "tool_started":
            return (AppendEventAction("tool.started", event.data),)
        if event.type == "tool_completed":
            event_type = "tool.completed" if event.data.get("success", True) else "tool.failed"
            return (AppendEventAction(event_type, event.data),)
        if event.type == "agent_updated":
            return self._reduce_agent_update(event)
        if event.type == "run_step":
            return (AppendEventAction("run.step", {"step": {"id": "reasoning", **event.data}}),)
        if event.type == "artifact":
            return (AddArtifactAction(event.data),)
        if event.type == "source":
            return (AppendEventAction("source.added", event.data),)
        if event.type == "approvals_required":
            return (
                PauseForApprovalsAction(
                    items=event.data.get("items") or [],
                    runtime_state=event.data.get("runtime_state") or {},
                ),
            )
        if event.type == "completed":
            actions: list[ReducerAction] = []
            if event.data.get("trace"):
                actions.append(AppendEventAction("trace.updated", event.data["trace"]))
            actions.append(
                CompleteRunAction(
                    response=str(event.data.get("response") or ""),
                    result=event.data,
                )
            )
            return tuple(actions)
        if event.type == "failed":
            return (
                FailRunAction(
                    message=str(event.data.get("message") or "Agent runtime failed"),
                    details=event.data,
                ),
            )
        return (
            AppendEventAction(
                "runtime_event",
                {"runtime_type": event.type, **event.data},
            ),
        )

    @staticmethod
    def _reduce_agent_update(event: RuntimeEvent) -> tuple[ReducerAction, ...]:
        from_agent = str(event.data.get("from") or "").strip()
        to_agent = str(event.data.get("to") or event.data.get("agent") or "").strip()
        if not from_agent or not to_agent or from_agent == to_agent:
            return (IgnoreAction("identity_only_agent_update"),)

        handoff_index = event.data.get("handoff_index")
        step_id = str(event.data.get("handoff_id") or "").strip()
        if not step_id:
            step_id = (
                "handoff-%s" % handoff_index
                if handoff_index is not None
                else "handoff-%s-%s" % (from_agent, to_agent)
            )
        return (
            AppendEventAction(
                "run.step",
                {
                    "step": {
                        "id": step_id,
                        "label": "切换 Agent：%s" % to_agent,
                        "detail": "%s → %s" % (from_agent, to_agent),
                        "status": "completed",
                        "handoff": True,
                        "from": from_agent,
                        "to": to_agent,
                    }
                },
            ),
        )


__all__ = [
    "AddArtifactAction",
    "AppendEventAction",
    "CompleteRunAction",
    "EventReducer",
    "FailRunAction",
    "IgnoreAction",
    "PauseForApprovalsAction",
    "ReducerAction",
]
