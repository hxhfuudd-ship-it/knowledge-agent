"""Canonical Event contracts and the single v1 compatibility projection.

The database owns one append-only Event vocabulary.  Older REST/SSE clients
still receive the historical dot-delimited names through this pure projector;
they do not get a second persisted event stream.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Mapping


CANONICAL_EVENT_SCHEMA_VERSION = 2


@dataclass(frozen=True)
class CanonicalEvent:
    """The transport-neutral immutable Event envelope.

    ``id`` is the global SQLite cursor.  ``sequence`` is monotonic within a
    Run and is deliberately separate so a future partitioned store can keep
    replay ordering without changing the v1 SSE cursor.
    """

    id: int
    sequence: int
    schema_version: int
    type: str
    thread_id: str
    turn_id: str | None
    run_id: str
    item_id: str | None
    created_at: str
    payload: dict[str, Any]

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "sequence": self.sequence,
            "schema_version": self.schema_version,
            "type": self.type,
            "thread_id": self.thread_id,
            "turn_id": self.turn_id,
            "run_id": self.run_id,
            "item_id": self.item_id,
            "created_at": self.created_at,
            "payload": dict(self.payload),
        }


# Dot aliases are accepted at the Store boundary during the strangler
# migration.  New code should use the slash names directly.
_DOT_TO_CANONICAL = {
    "run.created": "run/created",
    "run.status": "run/status",
    "run.completed": "run/completed",
    "run.failed": "run/failed",
    "run.cancelled": "run/cancelled",
    "run.cancelling": "run/cancelling",
    "run.interrupted": "run/interrupted",
    "message.delta": "item/agentMessage/delta",
    "message.completed": "item/completed",
    "tool.started": "item/started",
    "tool.completed": "item/completed",
    "tool.failed": "item/failed",
    "tool.cancelled": "item/failed",
    "tool.intent": "tool/intent",
    "tool.effect": "tool/effect",
    "tool.settled": "tool/settled",
    "approval.required": "approval/requested",
    "approval.resolved": "approval/resolved",
    "skill.selected": "capability/skillSelected",
    "trace.updated": "trace/updated",
    "source.added": "item/completed",
    "artifact.created": "item/completed",
    "run.step": "runtime/compatibilityEvent",
    "runtime_event": "runtime/compatibilityEvent",
}

_CANONICAL_TO_DOT = {
    "run/created": "run.created",
    "run/status": "run.status",
    "run/completed": "run.completed",
    "run/failed": "run.failed",
    "run/cancelled": "run.cancelled",
    "run/cancelling": "run.status",
    "run/interrupted": "run.failed",
    "item/agentMessage/delta": "message.delta",
    "approval/requested": "approval.required",
    "approval/resolved": "approval.resolved",
    "capability/skillSelected": "skill.selected",
    "trace/updated": "trace.updated",
    "runtime/compatibilityEvent": "runtime_event",
    "tool/intent": "tool.intent",
    "tool/effect": "tool.effect",
    "tool/settled": "tool.settled",
}

_ITEM_EVENT_TYPES = {
    "message.delta": ("agent_message", "in_progress"),
    "message.completed": ("agent_message", "completed"),
    "tool.started": ("tool_call", "in_progress"),
    "tool.completed": ("tool_call", "completed"),
    "tool.failed": ("tool_call", "failed"),
    "tool.cancelled": ("tool_call", "cancelled"),
    "tool.intent": ("tool_call", "intent"),
    "tool.effect": ("tool_call", "effect"),
    "tool.settled": ("tool_call", "settled"),
    "source.added": ("source", "completed"),
    "artifact.created": ("artifact", "completed"),
    "approval.required": ("approval_request", "waiting_for_approval"),
    "approval.resolved": ("approval_request", "completed"),
}


def canonical_event_type(event_type: str) -> str:
    """Normalize a legacy dot event or a canonical slash event."""

    value = str(event_type or "runtime/compatibilityEvent").strip()
    if value in _DOT_TO_CANONICAL:
        return _DOT_TO_CANONICAL[value]
    if value in _CANONICAL_TO_DOT:
        return value
    # A future slash event is already canonical and must remain observable.
    if "/" in value:
        return value
    return "runtime/compatibilityEvent"


def canonicalize_legacy_event(
    event_type: str,
    payload: Mapping[str, Any],
) -> tuple[str, dict[str, Any]]:
    """Translate one existing Store write into a canonical Event fact.

    This helper is the temporary strangler boundary: existing lifecycle code
    may still name a dot event, but the persisted row is canonical.  Item
    metadata is added without changing the v1 payload reconstructed later.
    """

    legacy_type = str(event_type or "runtime_event").strip() or "runtime_event"
    canonical_type = canonical_event_type(legacy_type)
    original = dict(payload)
    item_contract = _ITEM_EVENT_TYPES.get(legacy_type)
    if item_contract:
        item_type, status = item_contract
        return canonical_type, {
            **original,
            "item_type": item_type,
            "status": original.get("status") or status,
        }
    if canonical_type == "runtime/compatibilityEvent":
        return canonical_type, {
            "compatibility_type": legacy_type,
            "compatibility_payload": original,
        }
    return canonical_type, original


def _item_type(payload: Mapping[str, Any], event: CanonicalEvent) -> str:
    value = payload.get("item_type") or payload.get("itemType")
    if value:
        return str(value)
    if event.type == "item/agentMessage/delta":
        return "agent_message"
    if event.type in {"tool/intent", "tool/effect", "tool/settled"}:
        return "tool_call"
    if event.type in {"approval/requested", "approval/resolved"}:
        return "approval_request"
    return ""


def _v1_type(event: CanonicalEvent) -> str:
    direct = _CANONICAL_TO_DOT.get(event.type)
    if direct:
        return direct
    if event.type == "item/started":
        return "tool.started" if _item_type(event.payload, event) == "tool_call" else "run.step"
    if event.type == "item/failed":
        item_type = _item_type(event.payload, event)
        if item_type == "tool_call":
            status = str(event.payload.get("status") or "failed")
            return "tool.cancelled" if status == "cancelled" else "tool.failed"
        return "run.failed"
    if event.type == "item/completed":
        item_type = _item_type(event.payload, event)
        return {
            "agent_message": "message.completed",
            "tool_call": "tool.completed",
            "source": "source.added",
            "artifact": "artifact.created",
        }.get(item_type, "runtime_event")
    return "runtime_event"


def project_v1_event(event: CanonicalEvent | Mapping[str, Any]) -> dict[str, Any]:
    """Project one canonical Event to the exact v1 event envelope.

    The projection intentionally omits canonical-only fields.  This keeps the
    existing REST/SSE payload shape stable while allowing v2 callers to read
    the complete Event record separately.
    """

    if not isinstance(event, CanonicalEvent):
        event = canonical_event_from_row(dict(event))

    payload = dict(event.payload)
    if event.type == "runtime/compatibilityEvent":
        compatibility_payload = payload.get("compatibility_payload")
        if isinstance(compatibility_payload, Mapping):
            payload = dict(compatibility_payload)
        else:
            runtime_type = str(payload.get("runtime_type") or payload.get("runtimeType") or "runtime_event")
            payload.setdefault("runtime_type", runtime_type)
    else:
        payload.pop("item_type", None)
        payload.pop("itemType", None)
        # The v1 payload did not have a synthetic lifecycle status for Item
        # events. Preserve a real status supplied by the runtime, but remove
        # the canonical default added by ``canonicalize_legacy_event``.
        original_type = _v1_type(event)
        item_contract = _ITEM_EVENT_TYPES.get(original_type)
        if item_contract and payload.get("status") == item_contract[1]:
            payload.pop("status", None)
    return {
        "id": event.id,
        "run_id": event.run_id,
        "type": (
            str(event.payload.get("compatibility_type") or "runtime_event")
            if event.type == "runtime/compatibilityEvent"
            else _v1_type(event)
        ),
        "payload": payload,
        "created_at": event.created_at,
    }


def legacy_event_type(event_type: str, payload: Mapping[str, Any] | None = None) -> str:
    """Return the v1 name for a canonical type/payload pair.

    Store-side Item materialization uses this helper when a new caller writes
    slash-delimited names directly, so canonical and compatibility inputs
    share one mapping.
    """

    value = str(event_type or "runtime_event").strip()
    # A legacy caller's type is already authoritative even when its payload
    # predates the canonical ``item_type`` discriminator.
    if value in _DOT_TO_CANONICAL:
        return value
    projected = project_v1_event(
        CanonicalEvent(
            id=0,
            sequence=0,
            schema_version=CANONICAL_EVENT_SCHEMA_VERSION,
            type=canonical_event_type(value),
            thread_id="",
            turn_id=None,
            run_id="",
            item_id=None,
            created_at="",
            payload=dict(payload or {}),
        )
    )
    return str(projected["type"])


def canonical_event_from_row(row: Mapping[str, Any]) -> CanonicalEvent:
    """Build a canonical envelope from a SQLite row or internal record."""

    payload = row.get("payload")
    if payload is None:
        payload = row.get("payload_json") or {}
    if isinstance(payload, str):
        import json

        try:
            payload = json.loads(payload)
        except json.JSONDecodeError:
            payload = {}
    raw_type = str(row.get("type") or "runtime/compatibilityEvent")
    # Rows created before v3 still contain dot names and their original
    # payload shape. Normalize both pieces together so v2 replay sees the
    # same canonical contract as newly written rows.
    if raw_type in _DOT_TO_CANONICAL:
        canonical_type, canonical_payload = canonicalize_legacy_event(
            raw_type,
            payload if isinstance(payload, Mapping) else {},
        )
    else:
        canonical_type = canonical_event_type(raw_type)
        canonical_payload = payload if isinstance(payload, dict) else {}
    return CanonicalEvent(
        id=int(row.get("id") or 0),
        sequence=int(row.get("sequence") or 0),
        schema_version=int(row.get("schema_version") or CANONICAL_EVENT_SCHEMA_VERSION),
        type=canonical_type,
        thread_id=str(row.get("thread_id") or ""),
        turn_id=(str(row["turn_id"]) if row.get("turn_id") is not None else None),
        run_id=str(row.get("run_id") or ""),
        item_id=(str(row["item_id"]) if row.get("item_id") is not None else None),
        created_at=str(row.get("created_at") or ""),
        payload=canonical_payload,
    )


__all__ = [
    "CANONICAL_EVENT_SCHEMA_VERSION",
    "CanonicalEvent",
    "canonical_event_from_row",
    "canonical_event_type",
    "canonicalize_legacy_event",
    "legacy_event_type",
    "project_v1_event",
]
