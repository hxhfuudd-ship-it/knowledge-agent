"""Declarative lifecycle Hook contracts.

Hooks are host-owned extension points.  This module deliberately stops at the
host contract: a Hook can be discovered, matched, snapshotted, and dispatched
through an injected executor, but it cannot create another model loop or write
Harness state directly.  A production executor should run the declared command
inside the active sandbox and return a :class:`HookResult`.
"""

from __future__ import annotations

import hashlib
import json
import math
import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Any, Literal, Protocol


HOOK_EVENTS = (
    "SessionStart",
    "UserPromptSubmit",
    "PreToolUse",
    "PermissionRequest",
    "PostToolUse",
    "SubagentStart",
    "SubagentStop",
    "Stop",
    "SessionEnd",
)
HookEventName = Literal[
    "SessionStart",
    "UserPromptSubmit",
    "PreToolUse",
    "PermissionRequest",
    "PostToolUse",
    "SubagentStart",
    "SubagentStop",
    "Stop",
    "SessionEnd",
]
HookDecision = Literal["continue", "allow", "ask", "deny"]

_NAME_RE = re.compile(r"^[a-z0-9]+(?:[-._][a-z0-9]+)*$")
_MATCH_DECISIONS = {"continue", "allow", "ask", "deny"}
_DECISION_PRIORITY = {"continue": 0, "allow": 1, "ask": 2, "deny": 3}


def _freeze(value: Any) -> Any:
    if isinstance(value, Mapping):
        return MappingProxyType({str(key): _freeze(item) for key, item in value.items()})
    if isinstance(value, (list, tuple)):
        return tuple(_freeze(item) for item in value)
    if isinstance(value, (set, frozenset)):
        return tuple(sorted((_freeze(item) for item in value), key=_canonical_json))
    if value is None or isinstance(value, (str, bool, int)):
        return value
    if isinstance(value, float) and math.isfinite(value):
        return value
    raise TypeError("Hook payload contains unsupported value: %s" % type(value).__name__)


def _json_ready(value: Any) -> Any:
    if isinstance(value, Mapping):
        return {str(key): _json_ready(item) for key, item in value.items()}
    if isinstance(value, (tuple, list)):
        return [_json_ready(item) for item in value]
    return value


def _canonical_json(value: Any) -> str:
    return json.dumps(_json_ready(value), ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _validate_id(value: str | None, label: str) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str) or not value.strip():
        raise ValueError("%s must be a non-empty string or None" % label)
    return value.strip()


@dataclass(frozen=True, slots=True)
class HookContext:
    """Immutable, JSON-safe facts supplied to one Hook invocation."""

    event: str
    session_id: str | None = None
    thread_id: str | None = None
    turn_id: str | None = None
    run_id: str | None = None
    payload: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if self.event not in HOOK_EVENTS:
            raise ValueError("Unknown Hook event: %s" % self.event)
        for label in ("session_id", "thread_id", "turn_id", "run_id"):
            object.__setattr__(self, label, _validate_id(getattr(self, label), label))
        if not isinstance(self.payload, Mapping):
            raise TypeError("Hook payload must be a mapping")
        object.__setattr__(self, "payload", _freeze(self.payload))

    def to_dict(self) -> dict[str, Any]:
        return {
            "event": self.event,
            "session_id": self.session_id,
            "thread_id": self.thread_id,
            "turn_id": self.turn_id,
            "run_id": self.run_id,
            "payload": _json_ready(self.payload),
        }


@dataclass(frozen=True, slots=True)
class HookDefinition:
    """A bounded, declarative Hook command owned by the host.

    ``command`` is an argv tuple, never a shell string.  The host executor is
    responsible for applying its sandbox, environment allowlist, and policy.
    """

    name: str
    event: str
    command: tuple[str, ...]
    matcher: str | None = None
    timeout_seconds: float = 10.0
    max_output_bytes: int = 64 * 1024
    enabled: bool = True
    trust: Literal["local", "trusted"] = "local"
    metadata: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        name = str(self.name).strip()
        if _NAME_RE.fullmatch(name) is None:
            raise ValueError("Hook name must use lowercase hyphen-case: %s" % self.name)
        object.__setattr__(self, "name", name)
        if self.event not in HOOK_EVENTS:
            raise ValueError("Unknown Hook event: %s" % self.event)
        command = tuple(str(part) for part in self.command)
        if not command or any(not part.strip() for part in command):
            raise ValueError("Hook command must be a non-empty argv tuple")
        object.__setattr__(self, "command", command)
        if self.matcher is not None:
            matcher = str(self.matcher)
            try:
                re.compile(matcher)
            except re.error as exc:
                raise ValueError("Hook matcher is not valid regex: %s" % matcher) from exc
            object.__setattr__(self, "matcher", matcher)
        timeout = float(self.timeout_seconds)
        if not math.isfinite(timeout) or timeout <= 0:
            raise ValueError("Hook timeout_seconds must be a positive finite number")
        object.__setattr__(self, "timeout_seconds", timeout)
        if (
            isinstance(self.max_output_bytes, bool)
            or not isinstance(self.max_output_bytes, int)
            or self.max_output_bytes <= 0
        ):
            raise ValueError("Hook max_output_bytes must be a positive integer")
        object.__setattr__(self, "max_output_bytes", self.max_output_bytes)
        if self.trust not in {"local", "trusted"}:
            raise ValueError("Hook trust must be 'local' or 'trusted'")
        object.__setattr__(self, "metadata", _freeze(self.metadata))

    def matches(self, context: HookContext) -> bool:
        """Return whether this enabled Hook applies to ``context``."""

        if not self.enabled or context.event != self.event:
            return False
        if self.matcher is None:
            return True
        values = [
            context.payload.get("tool"),
            context.payload.get("tool_name"),
            context.payload.get("command"),
            context.payload.get("name"),
        ]
        return any(isinstance(value, str) and re.search(self.matcher, value) for value in values)

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "event": self.event,
            "command": list(self.command),
            "matcher": self.matcher,
            "timeout_seconds": self.timeout_seconds,
            "max_output_bytes": self.max_output_bytes,
            "enabled": self.enabled,
            "trust": self.trust,
            "metadata": _json_ready(self.metadata),
        }

    @property
    def content_hash(self) -> str:
        return hashlib.sha256(_canonical_json(self.to_dict()).encode("utf-8")).hexdigest()


@dataclass(frozen=True, slots=True)
class HookResult:
    """Normalized result returned by a host Hook executor."""

    hook_name: str
    event: str
    decision: HookDecision = "continue"
    output: Mapping[str, Any] = field(default_factory=dict)
    error: str | None = None
    timed_out: bool = False
    exit_code: int | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.hook_name, str) or not self.hook_name.strip():
            raise ValueError("HookResult hook_name must be a non-empty string")
        if self.event not in HOOK_EVENTS:
            raise ValueError("Unknown Hook event: %s" % self.event)
        if self.decision not in _MATCH_DECISIONS:
            raise ValueError("Unknown Hook decision: %s" % self.decision)
        if not isinstance(self.output, Mapping):
            raise TypeError("HookResult output must be a mapping")
        object.__setattr__(self, "output", _freeze(self.output))
        if self.error is not None:
            object.__setattr__(self, "error", str(self.error))

    def to_dict(self) -> dict[str, Any]:
        return {
            "hook_name": self.hook_name,
            "event": self.event,
            "decision": self.decision,
            "output": _json_ready(self.output),
            "error": self.error,
            "timed_out": self.timed_out,
            "exit_code": self.exit_code,
        }


class HookExecutor(Protocol):
    """Host adapter for executing one bounded Hook command."""

    def execute(self, definition: HookDefinition, context: HookContext) -> HookResult:
        ...


@dataclass(frozen=True, slots=True)
class HookDispatch:
    """Deterministic aggregate of all matching Hook results."""

    event: str
    decision: HookDecision
    results: tuple[HookResult, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "event": self.event,
            "decision": self.decision,
            "results": [result.to_dict() for result in self.results],
        }


class HookRegistry:
    """Immutable, deterministic catalog of Hook definitions."""

    def __init__(self, definitions: Iterable[HookDefinition] = ()):
        normalized = tuple(definitions)
        if any(not isinstance(item, HookDefinition) for item in normalized):
            raise TypeError("HookRegistry accepts HookDefinition values only")
        seen: set[str] = set()
        for definition in normalized:
            key = definition.name.casefold()
            if key in seen:
                raise ValueError("Duplicate Hook name: %s" % definition.name)
            seen.add(key)
        self._definitions = tuple(sorted(normalized, key=lambda item: (item.event, item.name.casefold())))

    def list(self) -> tuple[HookDefinition, ...]:
        return self._definitions

    def for_event(self, context: HookContext) -> tuple[HookDefinition, ...]:
        return tuple(definition for definition in self._definitions if definition.matches(context))

    def snapshot(self) -> dict[str, Any]:
        return {
            "schema_version": "1",
            "definitions": [
                {**definition.to_dict(), "content_hash": definition.content_hash}
                for definition in self._definitions
            ],
        }

    def dispatch(self, context: HookContext, executor: HookExecutor) -> HookDispatch:
        results: list[HookResult] = []
        for definition in self.for_event(context):
            try:
                result = executor.execute(definition, context)
            except Exception as exc:  # pragma: no cover - defensive host boundary
                # A Hook failure must not silently weaken a PreToolUse or
                # PermissionRequest decision.  The executor can still expose
                # richer diagnostics through its own durable trace.
                result = HookResult(
                    definition.name,
                    definition.event,
                    "deny",
                    error="executor_error:%s" % type(exc).__name__,
                )
            if not isinstance(result, HookResult):
                raise TypeError("Hook executor must return HookResult")
            if result.hook_name != definition.name or result.event != definition.event:
                raise ValueError("Hook executor returned a mismatched HookResult")
            results.append(result)
        decision = "continue"
        if results:
            decision = max((result.decision for result in results), key=_DECISION_PRIORITY.get)
        return HookDispatch(context.event, decision, tuple(results))  # type: ignore[arg-type]


__all__ = [
    "HOOK_EVENTS",
    "HookContext",
    "HookDecision",
    "HookDefinition",
    "HookDispatch",
    "HookEventName",
    "HookExecutor",
    "HookRegistry",
    "HookResult",
]
