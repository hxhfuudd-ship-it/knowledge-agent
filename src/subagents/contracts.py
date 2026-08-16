"""Declarative Subagent contracts.

Subagents are isolated Agent *requests*, not a second model/tool loop hidden in
an extension package.  The Harness may later provide a host-owned runner; this
module only validates definitions, builds requests, and normalizes results so
delegation remains explicit, traceable, and testable.
"""

from __future__ import annotations

import math
import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Any, Literal, Protocol


_NAME_RE = re.compile(r"^[a-z0-9]+(?:[-._][a-z0-9]+)*$")
SubagentStatus = Literal["completed", "failed", "cancelled"]


def _freeze(value: Any) -> Any:
    if isinstance(value, Mapping):
        return MappingProxyType({str(key): _freeze(item) for key, item in value.items()})
    if isinstance(value, (list, tuple)):
        return tuple(_freeze(item) for item in value)
    if value is None or isinstance(value, (str, bool, int)):
        return value
    if isinstance(value, float) and math.isfinite(value):
        return value
    raise TypeError("Subagent metadata contains unsupported value: %s" % type(value).__name__)


def _json_ready(value: Any) -> Any:
    if isinstance(value, Mapping):
        return {str(key): _json_ready(item) for key, item in value.items()}
    if isinstance(value, tuple):
        return [_json_ready(item) for item in value]
    return value


@dataclass(frozen=True, slots=True)
class SubagentDefinition:
    """Host-approved declarative configuration for one specialist Agent."""

    name: str
    description: str
    instructions: str
    model: str | None = None
    allowed_tools: tuple[str, ...] = ()
    max_turns: int = 8
    isolation: Literal["context", "session", "worktree"] = "context"
    enabled: bool = True
    plugin_name: str | None = None
    metadata: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        name = str(self.name).strip()
        if _NAME_RE.fullmatch(name) is None:
            raise ValueError("Subagent name must use lowercase hyphen-case: %s" % self.name)
        object.__setattr__(self, "name", name)
        if not isinstance(self.description, str) or not self.description.strip():
            raise ValueError("Subagent description must be a non-empty string")
        if not isinstance(self.instructions, str) or not self.instructions.strip():
            raise ValueError("Subagent instructions must be a non-empty string")
        if self.model is not None:
            model = str(self.model).strip()
            if not model:
                raise ValueError("Subagent model must be non-empty when supplied")
            object.__setattr__(self, "model", model)
        if isinstance(self.allowed_tools, (str, bytes)):
            raise ValueError("Subagent allowed_tools must be a sequence of tool names")
        tools = tuple(str(tool).strip() for tool in self.allowed_tools)
        if any(not tool for tool in tools):
            raise ValueError("Subagent allowed_tools must contain non-empty names")
        object.__setattr__(self, "allowed_tools", tuple(dict.fromkeys(tools)))
        if isinstance(self.max_turns, bool) or not isinstance(self.max_turns, int) or self.max_turns <= 0:
            raise ValueError("Subagent max_turns must be a positive integer")
        if self.isolation not in {"context", "session", "worktree"}:
            raise ValueError("Subagent isolation must be context, session, or worktree")
        if self.plugin_name is not None:
            plugin = str(self.plugin_name).strip()
            if not plugin:
                raise ValueError("Subagent plugin_name must be non-empty when supplied")
            object.__setattr__(self, "plugin_name", plugin)
        object.__setattr__(self, "metadata", _freeze(self.metadata))

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "description": self.description,
            "instructions": self.instructions,
            "model": self.model,
            "allowed_tools": list(self.allowed_tools),
            "max_turns": self.max_turns,
            "isolation": self.isolation,
            "enabled": self.enabled,
            "plugin_name": self.plugin_name,
            "metadata": _json_ready(self.metadata),
        }


@dataclass(frozen=True, slots=True)
class SubagentRequest:
    """Explicit child execution request handed to a host-owned runner."""

    definition: SubagentDefinition
    prompt: str
    parent_run_id: str
    parent_turn_id: str | None = None
    context: Mapping[str, Any] = field(default_factory=dict)
    request_id: str | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.definition, SubagentDefinition):
            raise TypeError("SubagentRequest.definition must be SubagentDefinition")
        if not isinstance(self.prompt, str) or not self.prompt.strip():
            raise ValueError("Subagent request prompt must be a non-empty string")
        if not isinstance(self.parent_run_id, str) or not self.parent_run_id.strip():
            raise ValueError("parent_run_id must be a non-empty string")
        object.__setattr__(self, "parent_run_id", self.parent_run_id.strip())
        for label in ("parent_turn_id", "request_id"):
            value = getattr(self, label)
            if value is not None:
                if not isinstance(value, str) or not value.strip():
                    raise ValueError("%s must be a non-empty string or None" % label)
                object.__setattr__(self, label, value.strip())
        if not isinstance(self.context, Mapping):
            raise TypeError("Subagent request context must be a mapping")
        object.__setattr__(self, "context", _freeze(self.context))

    def to_dict(self) -> dict[str, Any]:
        return {
            "definition": self.definition.to_dict(),
            "prompt": self.prompt,
            "parent_run_id": self.parent_run_id,
            "parent_turn_id": self.parent_turn_id,
            "context": _json_ready(self.context),
            "request_id": self.request_id,
        }


@dataclass(frozen=True, slots=True)
class SubagentResult:
    """Normalized result returned by a host-owned Subagent runner."""

    status: SubagentStatus
    response: str = ""
    request_id: str | None = None
    error: str | None = None
    usage: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if self.status not in {"completed", "failed", "cancelled"}:
            raise ValueError("Unknown Subagent status: %s" % self.status)
        if not isinstance(self.response, str):
            raise ValueError("Subagent response must be a string")
        if self.request_id is not None:
            object.__setattr__(self, "request_id", str(self.request_id).strip() or None)
        if not isinstance(self.usage, Mapping):
            raise TypeError("Subagent usage must be a mapping")
        object.__setattr__(self, "usage", _freeze(self.usage))
        if self.error is not None:
            object.__setattr__(self, "error", str(self.error))

    def to_dict(self) -> dict[str, Any]:
        return {
            "status": self.status,
            "response": self.response,
            "request_id": self.request_id,
            "error": self.error,
            "usage": _json_ready(self.usage),
        }


class SubagentRunner(Protocol):
    """Host-owned execution adapter; implementations must not nest loops."""

    def run(self, request: SubagentRequest) -> SubagentResult:
        ...


class SubagentNotFound(KeyError):
    """Raised when an explicitly requested Subagent is unavailable."""


class SubagentRegistry:
    """Immutable registry of explicitly addressable Subagent definitions."""

    def __init__(self, definitions: Iterable[SubagentDefinition] = ()):
        normalized = tuple(definitions)
        if any(not isinstance(item, SubagentDefinition) for item in normalized):
            raise TypeError("SubagentRegistry accepts SubagentDefinition values only")
        seen: set[str] = set()
        for definition in normalized:
            key = definition.name.casefold()
            if key in seen:
                raise ValueError("Duplicate Subagent name: %s" % definition.name)
            seen.add(key)
        self._definitions = tuple(sorted(normalized, key=lambda item: item.name.casefold()))

    def list(self) -> tuple[SubagentDefinition, ...]:
        return tuple(definition for definition in self._definitions if definition.enabled)

    def all(self) -> tuple[SubagentDefinition, ...]:
        """Return enabled and disabled definitions in canonical order."""

        return self._definitions

    def get(self, name: str) -> SubagentDefinition:
        normalized = str(name).strip().removeprefix("/").casefold()
        for definition in self._definitions:
            if definition.name.casefold() == normalized and definition.enabled:
                return definition
        raise SubagentNotFound("Subagent not found: %s" % name)

    def request(
        self,
        name: str,
        *,
        prompt: str,
        parent_run_id: str,
        parent_turn_id: str | None = None,
        context: Mapping[str, Any] | None = None,
        request_id: str | None = None,
    ) -> SubagentRequest:
        return SubagentRequest(
            definition=self.get(name),
            prompt=prompt,
            parent_run_id=parent_run_id,
            parent_turn_id=parent_turn_id,
            context=context or {},
            request_id=request_id,
        )


# ``AgentDefinition`` is the terminology used by several Agent runtimes.  The
# alias keeps this host contract easy to map to those adapters without hiding
# that the execution is still an explicit Subagent request.
AgentDefinition = SubagentDefinition
AgentRequest = SubagentRequest
AgentResult = SubagentResult


__all__ = [
    "AgentDefinition",
    "AgentRequest",
    "AgentResult",
    "SubagentDefinition",
    "SubagentRegistry",
    "SubagentNotFound",
    "SubagentRequest",
    "SubagentResult",
    "SubagentRunner",
    "SubagentStatus",
]
