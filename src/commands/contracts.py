"""Declarative user-invoked Command contracts.

Commands are explicit prompt/workflow entry points (for example ``/summarize``),
not model-selected Tools.  Expansion is deliberately pure: it produces a
normalized prompt request for the existing Harness and never starts a model
loop itself.
"""

from __future__ import annotations

import re
import shlex
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Any


_COMMAND_NAME_RE = re.compile(r"^[a-z0-9]+(?:[-._][a-z0-9]+)*$")
_ARGUMENT_NAME_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_-]*$")


def _freeze(value: Any) -> Any:
    if isinstance(value, Mapping):
        return MappingProxyType({str(key): _freeze(item) for key, item in value.items()})
    if isinstance(value, (list, tuple)):
        return tuple(_freeze(item) for item in value)
    if value is None or isinstance(value, (str, bool, int, float)):
        return value
    raise TypeError("Command metadata contains unsupported value: %s" % type(value).__name__)


def _json_ready(value: Any) -> Any:
    if isinstance(value, Mapping):
        return {str(key): _json_ready(item) for key, item in value.items()}
    if isinstance(value, tuple):
        return [_json_ready(item) for item in value]
    return value


class CommandError(ValueError):
    """Base error raised for invalid Command definitions or invocations."""


class CommandNotFound(CommandError):
    pass


@dataclass(frozen=True, slots=True)
class CommandArgument:
    """One named argument accepted by a Command template."""

    name: str
    description: str = ""
    required: bool = False
    default: str | None = None

    def __post_init__(self) -> None:
        name = str(self.name).strip()
        if _ARGUMENT_NAME_RE.fullmatch(name) is None:
            raise CommandError("Command argument name is invalid: %s" % self.name)
        object.__setattr__(self, "name", name)
        if not isinstance(self.description, str):
            raise CommandError("Command argument description must be a string")
        if self.default is not None:
            object.__setattr__(self, "default", str(self.default))

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "description": self.description,
            "required": self.required,
            "default": self.default,
        }


@dataclass(frozen=True, slots=True)
class CommandDefinition:
    """A deterministic slash Command backed by a prompt template."""

    name: str
    description: str
    prompt: str
    arguments: tuple[CommandArgument, ...] = ()
    allowed_tools: tuple[str, ...] = ()
    enabled: bool = True
    plugin_name: str | None = None
    metadata: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        raw_name = str(self.name).strip().removeprefix("/")
        if _COMMAND_NAME_RE.fullmatch(raw_name) is None:
            raise CommandError("Command name must use lowercase hyphen-case: %s" % self.name)
        object.__setattr__(self, "name", raw_name)
        if not isinstance(self.description, str) or not self.description.strip():
            raise CommandError("Command description must be a non-empty string")
        if not isinstance(self.prompt, str) or not self.prompt.strip():
            raise CommandError("Command prompt must be a non-empty string")
        if isinstance(self.arguments, (str, bytes)):
            raise CommandError("Command arguments must be a sequence of definitions")
        arguments = tuple(self.arguments)
        if any(not isinstance(argument, CommandArgument) for argument in arguments):
            raise TypeError("Command arguments must contain CommandArgument values")
        seen: set[str] = set()
        for argument in arguments:
            key = argument.name.casefold()
            if key in seen:
                raise CommandError("Duplicate Command argument: %s" % argument.name)
            seen.add(key)
        object.__setattr__(self, "arguments", arguments)
        if isinstance(self.allowed_tools, (str, bytes)):
            raise CommandError("Command allowed_tools must be a sequence of tool names")
        tools = tuple(str(tool).strip() for tool in self.allowed_tools)
        if any(not tool for tool in tools):
            raise CommandError("Command allowed_tools must contain non-empty names")
        object.__setattr__(self, "allowed_tools", tuple(dict.fromkeys(tools)))
        if self.plugin_name is not None:
            plugin = str(self.plugin_name).strip()
            if not plugin:
                raise CommandError("Command plugin_name must be non-empty when supplied")
            object.__setattr__(self, "plugin_name", plugin)
        object.__setattr__(self, "metadata", _freeze(self.metadata))

    @property
    def invocation_name(self) -> str:
        return "/" + self.name

    @property
    def template(self) -> str:
        """Alias used by command loaders that call the body a template."""

        return self.prompt

    def expand(self, values: Mapping[str, Any] | None = None, *, trailing: str = "") -> "CommandExpansion":
        """Expand ``$name``, ``${name}``, ``{{name}}`` and ``$ARGUMENTS``.

        Unknown placeholders are left untouched so a command can intentionally
        pass template syntax to the Agent.  Missing required arguments fail
        before the Harness receives a request.
        """

        supplied = {str(key): str(value) for key, value in (values or {}).items()}
        normalized: dict[str, str] = {}
        for argument in self.arguments:
            value = supplied.get(argument.name)
            if value is None or value == "":
                value = argument.default
            if argument.required and (value is None or value == ""):
                raise CommandError("Missing required Command argument: %s" % argument.name)
            if value is not None:
                normalized[argument.name] = value

        argument_text = trailing.strip()
        if argument_text:
            normalized.setdefault("ARGUMENTS", argument_text)
        normalized.setdefault("ARGUMENTS", argument_text)

        def replace(match: re.Match[str]) -> str:
            key = match.group(1) or match.group(2) or match.group(3)
            return normalized.get(key, match.group(0))

        expanded = re.sub(r"\$\{([A-Za-z_][A-Za-z0-9_-]*)\}|\$([A-Za-z_][A-Za-z0-9_-]*)|\{\{([A-Za-z_][A-Za-z0-9_-]*)\}\}", replace, self.prompt)
        return CommandExpansion(self.name, expanded, MappingProxyType(dict(normalized)), self.allowed_tools)

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "description": self.description,
            "prompt": self.prompt,
            "arguments": [argument.to_dict() for argument in self.arguments],
            "allowed_tools": list(self.allowed_tools),
            "enabled": self.enabled,
            "plugin_name": self.plugin_name,
            "metadata": _json_ready(self.metadata),
        }


@dataclass(frozen=True, slots=True)
class CommandExpansion:
    """Harness-ready result of expanding a user Command invocation."""

    command_name: str
    prompt: str
    arguments: Mapping[str, str]
    allowed_tools: tuple[str, ...] = ()

    @property
    def invocation_name(self) -> str:
        return "/" + self.command_name

    def to_dict(self) -> dict[str, Any]:
        return {
            "command_name": self.command_name,
            "prompt": self.prompt,
            "arguments": dict(self.arguments),
            "allowed_tools": list(self.allowed_tools),
        }


@dataclass(frozen=True, slots=True)
class CommandInvocation:
    """Parsed slash invocation before template expansion."""

    name: str
    arguments: Mapping[str, str] = field(default_factory=dict)
    trailing: str = ""


class CommandRegistry:
    """Immutable registry with deterministic name resolution and expansion."""

    def __init__(self, definitions: Iterable[CommandDefinition] = ()):
        normalized = tuple(definitions)
        if any(not isinstance(item, CommandDefinition) for item in normalized):
            raise TypeError("CommandRegistry accepts CommandDefinition values only")
        seen: set[str] = set()
        for definition in normalized:
            key = definition.name.casefold()
            if key in seen:
                raise CommandError("Duplicate Command name: %s" % definition.name)
            seen.add(key)
        self._definitions = tuple(sorted(normalized, key=lambda item: item.name.casefold()))

    def list(self) -> tuple[CommandDefinition, ...]:
        return tuple(definition for definition in self._definitions if definition.enabled)

    def all(self) -> tuple[CommandDefinition, ...]:
        """Return enabled and disabled definitions in canonical order."""

        return self._definitions

    def get(self, name: str) -> CommandDefinition:
        normalized = str(name).strip().removeprefix("/").casefold()
        for definition in self._definitions:
            if definition.name.casefold() == normalized and definition.enabled:
                return definition
        raise CommandNotFound("Command not found: %s" % name)

    def parse(self, text: str) -> CommandInvocation:
        if not isinstance(text, str) or not text.strip().startswith("/"):
            raise CommandError("Command invocation must start with '/'")
        try:
            tokens = shlex.split(text.strip())
        except ValueError as exc:
            raise CommandError("Invalid Command invocation: %s" % exc) from exc
        if not tokens or not tokens[0].startswith("/"):
            raise CommandError("Command invocation must start with '/'")
        definition = self.get(tokens[0])
        positional = tokens[1:]
        values: dict[str, str] = {}
        for token in positional:
            if "=" in token:
                key, value = token.split("=", 1)
                if not any(argument.name == key for argument in definition.arguments):
                    raise CommandError("Unknown Command argument: %s" % key)
                values[key] = value
        positional_values = [token for token in positional if "=" not in token]
        remaining = iter(positional_values)
        for argument in definition.arguments:
            if argument.name not in values:
                try:
                    values[argument.name] = next(remaining)
                except StopIteration:
                    break
        trailing = " ".join(remaining)
        return CommandInvocation(definition.name, MappingProxyType(values), trailing)

    def expand(self, text: str) -> CommandExpansion:
        invocation = self.parse(text)
        definition = self.get(invocation.name)
        return definition.expand(invocation.arguments, trailing=invocation.trailing)


__all__ = [
    "CommandArgument",
    "CommandDefinition",
    "CommandError",
    "CommandExpansion",
    "CommandInvocation",
    "CommandNotFound",
    "CommandRegistry",
]
