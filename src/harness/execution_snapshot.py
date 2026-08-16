"""Immutable, content-addressed execution capability snapshots.

This module owns snapshot construction and capability reconstruction only.
Persistence and runtime wiring are intentionally left to the Harness/Store
integration layer.
"""

from __future__ import annotations

import hmac
import inspect
import json
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from functools import lru_cache
from importlib import metadata as importlib_metadata
from pathlib import Path
from typing import TYPE_CHECKING, Any

from ..plugins.definition import PluginDefinition
from ..plugins.loader import load_plugin
from ..skills.definition import SkillDefinition, SkillInterfaceMetadata, SkillResources
from ..skills.registry import SkillRegistry
from .contracts import ProjectExecutionContext
from ._execution_snapshot_schema import (
    EXECUTION_SNAPSHOT_SCHEMA_VERSION,
    HOOK_SNAPSHOT_SCHEMA_VERSION,
    LEGACY_EXECUTION_SNAPSHOT_SCHEMA_VERSION,
    MCP_SNAPSHOT_SCHEMA_VERSION,
    SnapshotValidationError,
    canonical_json,
    deep_freeze,
    digest,
    json_ready,
    normalize_text,
    redact_configuration,
    require_unique_names,
    required_mapping,
    required_text,
    sha256_bytes,
    sha256_json,
    sha256_text,
    string_list,
    validate_credential_reference,
    validate_snapshot_payload,
)

if TYPE_CHECKING:
    from ..plugins.manager import PluginManager
    from ..tools.base import Tool


_RESOURCE_GROUPS = ("references", "scripts", "assets", "evaluations")


@dataclass(frozen=True, slots=True)
class CapabilityMismatch:
    """One structured difference between frozen and current capabilities."""

    capability_type: str
    capability_name: str
    component: str
    expected: str | None
    actual: str | None

    def to_dict(self) -> dict[str, str | None]:
        return {
            "capability_type": self.capability_type,
            "capability_name": self.capability_name,
            "component": self.component,
            "expected": self.expected,
            "actual": self.actual,
        }


class CapabilityMismatchError(RuntimeError):
    """Structured failure raised when a frozen capability cannot be resumed."""

    category = "capability_mismatch"
    code = "capability_mismatch"

    def __init__(self, mismatches: Iterable[CapabilityMismatch]):
        self.mismatches = tuple(mismatches)
        if not self.mismatches:
            raise ValueError("CapabilityMismatchError requires at least one mismatch")
        first = self.mismatches[0]
        self.capability_type = first.capability_type
        self.capability_name = first.capability_name
        self.component = first.component
        summary = ", ".join(
            "%s:%s:%s" % (item.capability_type, item.capability_name, item.component)
            for item in self.mismatches[:4]
        )
        if len(self.mismatches) > 4:
            summary += ", +%d more" % (len(self.mismatches) - 4)
        super().__init__("capability_mismatch (%s)" % summary)

    def to_dict(self) -> dict[str, Any]:
        return {
            "category": self.category,
            "code": self.code,
            "message": str(self),
            "mismatches": [item.to_dict() for item in self.mismatches],
        }


@dataclass(frozen=True, slots=True)
class ExecutionSnapshot:
    """Canonical immutable payload plus its SHA-256 content identity."""

    _payload_json: str = field(repr=False)
    snapshot_hash: str

    def __post_init__(self) -> None:
        try:
            payload = json.loads(self._payload_json)
        except json.JSONDecodeError as exc:  # pragma: no cover - direct-constructor guard
            raise SnapshotValidationError("ExecutionSnapshot payload is not valid JSON") from exc
        if canonical_json(payload) != self._payload_json:
            raise SnapshotValidationError("ExecutionSnapshot payload is not canonical JSON")
        validate_snapshot_payload(payload)
        if not hmac.compare_digest(sha256_text(self._payload_json), self.snapshot_hash):
            raise SnapshotValidationError("ExecutionSnapshot hash does not match its payload")

    @classmethod
    def from_payload(cls, payload: Mapping[str, Any]) -> "ExecutionSnapshot":
        normalized = json_ready(payload, path="snapshot")
        if not isinstance(normalized, dict):  # pragma: no cover - Mapping guarantees this
            raise SnapshotValidationError("ExecutionSnapshot payload must be an object")
        if "snapshot_hash" in normalized:
            raise SnapshotValidationError("Use ExecutionSnapshot.from_dict for a hashed payload")
        validate_snapshot_payload(normalized)
        payload_json = canonical_json(normalized)
        return cls(payload_json, sha256_text(payload_json))

    @classmethod
    def from_dict(cls, value: Mapping[str, Any]) -> "ExecutionSnapshot":
        normalized = json_ready(value, path="snapshot")
        if not isinstance(normalized, dict):  # pragma: no cover - Mapping guarantees this
            raise SnapshotValidationError("ExecutionSnapshot must be an object")
        claimed_hash = digest(normalized.pop("snapshot_hash", None), "snapshot_hash")
        validate_snapshot_payload(normalized)
        payload_json = canonical_json(normalized)
        if not hmac.compare_digest(claimed_hash, sha256_text(payload_json)):
            raise SnapshotValidationError("ExecutionSnapshot hash does not match its payload")
        return cls(payload_json, claimed_hash)

    @classmethod
    def from_json(cls, value: str) -> "ExecutionSnapshot":
        try:
            payload = json.loads(value)
        except json.JSONDecodeError as exc:
            raise SnapshotValidationError("ExecutionSnapshot is not valid JSON") from exc
        if not isinstance(payload, dict):
            raise SnapshotValidationError("ExecutionSnapshot must be a JSON object")
        return cls.from_dict(payload)

    @property
    def canonical_payload_json(self) -> str:
        """Canonical JSON covered by ``snapshot_hash`` (without the hash field)."""

        return self._payload_json

    def to_dict(self) -> dict[str, Any]:
        payload = json.loads(self._payload_json)
        payload["snapshot_hash"] = self.snapshot_hash
        return payload

    def to_json(self) -> str:
        return canonical_json(self.to_dict())

    def rebuild_skill_registry(self) -> SkillRegistry:
        return _rebuild_skill_registry(self)

    def verify_tools(self, tools: Iterable["Tool"], *, reject_unexpected: bool = False) -> None:
        _verify_tool_capabilities(self, tools, reject_unexpected=reject_unexpected)


def build_execution_snapshot(
    *,
    harness_version: str,
    event_schema_version: str,
    base_instructions: str,
    base_instructions_version: str,
    provider: str,
    model: str,
    skill_registry: SkillRegistry,
    tools: Iterable["Tool"],
    policy_profile: Mapping[str, Any],
    sandbox_profile: Mapping[str, Any],
    context_limits: Mapping[str, Any],
    loop_limits: Mapping[str, Any],
    provider_settings: Mapping[str, Any] | None = None,
    model_settings: Mapping[str, Any] | None = None,
    credential_reference: str | None = None,
    plugin_manager: "PluginManager | None" = None,
    project_context: ProjectExecutionContext | None = None,
) -> ExecutionSnapshot:
    """Freeze the exact declarative catalog and executable Tool identities."""

    instructions = normalize_text(base_instructions)
    required_text(instructions, "base_instructions", strip=False)
    skills = [_skill_record(skill) for skill in skill_registry.list_skills()]
    require_unique_names(skills, "Skill")
    plugins = _plugin_records(plugin_manager, skills)
    tool_records = [_tool_record(tool) for tool in tools]
    require_unique_names(tool_records, "Tool")

    provider_record: dict[str, Any] = {
        "name": required_text(provider, "provider"),
        "model": required_text(model, "model"),
        "configuration": redact_configuration(provider_settings or {}, path="provider_settings"),
        "model_settings": redact_configuration(model_settings or {}, path="model_settings"),
        "credential_reference": _credential_reference(credential_reference),
    }
    provider_record["content_hash"] = sha256_json(provider_record)

    payload = {
        "schema_version": EXECUTION_SNAPSHOT_SCHEMA_VERSION,
        "harness_version": required_text(harness_version, "harness_version"),
        "event_schema_version": required_text(event_schema_version, "event_schema_version"),
        "base_instructions": {
            "version": required_text(base_instructions_version, "base_instructions_version"),
            "text": instructions,
            "sha256": sha256_text(instructions),
        },
        "provider": provider_record,
        "skills": skills,
        "plugins": plugins,
        "tools": tool_records,
        "policy_profile": _profile(policy_profile, "policy_profile"),
        "sandbox_profile": _sandbox_profile(sandbox_profile),
        "limits": {
            "context": _limits(context_limits, "context_limits"),
            "loop": _limits(loop_limits, "loop_limits"),
        },
        "mcp": {
            "schema_version": MCP_SNAPSHOT_SCHEMA_VERSION,
            "servers": [],
            "tools": [],
            "resources": [],
            "prompts": [],
        },
        "hooks": {"schema_version": HOOK_SNAPSHOT_SCHEMA_VERSION, "definitions": []},
        "project_context": _project_context_record(project_context),
    }
    return ExecutionSnapshot.from_payload(payload)


def _rebuild_skill_registry(snapshot: ExecutionSnapshot) -> SkillRegistry:
    """Rebuild declarative Skills without consulting the live filesystem."""

    payload = json.loads(snapshot.canonical_payload_json)
    root = Path(".execution-snapshots") / snapshot.snapshot_hash / "skills"
    definitions: list[SkillDefinition] = []
    for record in payload["skills"]:
        skill_root = root / record["name"]
        interface = record["interface"]
        resources: dict[str, list[Path]] = {kind: [] for kind in _RESOURCE_GROUPS}
        for resource in record["resources"]:
            resources[resource["kind"]].append(skill_root / Path(resource["path"]))
        definitions.append(
            SkillDefinition(
                name=record["name"],
                description=record["description"],
                instructions=record["instructions"],
                allowed_tools=tuple(record["allowed_tools"]),
                keywords=tuple(record["keywords"]),
                compatibility_aliases=tuple(record["compatibility_aliases"]),
                source_path=skill_root / "SKILL.md",
                metadata=deep_freeze(record["metadata"]),
                plugin_name=record["plugin"],
                interface=SkillInterfaceMetadata(
                    display_name=interface["display_name"],
                    short_description=interface["short_description"],
                    default_prompt=interface["default_prompt"],
                    brand_color=interface["brand_color"],
                    icon_small=_snapshot_path(skill_root, interface["icon_small"]),
                    icon_large=_snapshot_path(skill_root, interface["icon_large"]),
                ),
                resources=SkillResources(
                    references=tuple(resources["references"]),
                    scripts=tuple(resources["scripts"]),
                    assets=tuple(resources["assets"]),
                    evaluations=tuple(resources["evaluations"]),
                ),
                routing_examples=tuple(record["routing"]["examples"]),
                routing_negative_examples=tuple(record["routing"]["negative_examples"]),
            )
        )
    return SkillRegistry(definitions)


def _verify_tool_capabilities(
    snapshot: ExecutionSnapshot,
    tools: Iterable["Tool"],
    *,
    reject_unexpected: bool = False,
) -> None:
    """Verify schema, policy, description, and executable identity for resume."""

    expected_records = json.loads(snapshot.canonical_payload_json)["tools"]
    expected = {record["name"]: record for record in expected_records}
    actual: dict[str, dict[str, Any]] = {}
    mismatches: list[CapabilityMismatch] = []

    for tool in tools:
        name_hint = str(getattr(tool, "name", None) or type(tool).__name__ or "unknown")
        if name_hint not in expected and not reject_unexpected:
            continue
        try:
            record = _tool_record(tool)
        except SnapshotValidationError as exc:
            mismatches.append(CapabilityMismatch("tool", name_hint, "definition", "valid", "invalid:%s" % exc))
            continue
        name = record["name"]
        if name in actual:
            mismatches.append(CapabilityMismatch("tool", name, "duplicate_name", "unique", "duplicate"))
        else:
            actual[name] = record

    for name, frozen in expected.items():
        current = actual.get(name)
        if current is None:
            mismatches.append(CapabilityMismatch("tool", name, "availability", "present", "missing"))
            continue
        _compare(mismatches, name, "input_schema", frozen["schema_sha256"], current["schema_sha256"])
        _compare(mismatches, name, "policy", frozen["policy_sha256"], current["policy_sha256"])
        _compare(
            mismatches,
            name,
            "implementation",
            frozen["implementation"]["fingerprint"],
            current["implementation"]["fingerprint"],
        )
        _compare(
            mismatches,
            name,
            "description",
            sha256_text(frozen["description"]),
            sha256_text(current["description"]),
        )

    if reject_unexpected:
        for name in sorted(set(actual) - set(expected)):
            mismatches.append(CapabilityMismatch("tool", name, "availability", "absent", "present"))
    if mismatches:
        raise CapabilityMismatchError(mismatches)


def _skill_record(skill: SkillDefinition) -> dict[str, Any]:
    root = skill.root_path.resolve()
    resources: list[dict[str, Any]] = []
    for kind in _RESOURCE_GROUPS:
        for path in getattr(skill.resources, kind):
            resolved = Path(path).resolve()
            if not resolved.is_relative_to(root) or not resolved.is_file():
                raise SnapshotValidationError("Skill resource must stay inside %s: %s" % (skill.name, path))
            try:
                content = resolved.read_bytes()
            except OSError as exc:
                raise SnapshotValidationError("Unable to read Skill resource: %s" % path) from exc
            resources.append(
                {
                    "kind": kind,
                    "path": resolved.relative_to(root).as_posix(),
                    "size": len(content),
                    "sha256": sha256_bytes(content),
                }
            )
    resources.sort(key=lambda item: (item["kind"], item["path"]))
    instructions = normalize_text(skill.instructions)
    record: dict[str, Any] = {
        "name": required_text(skill.name, "Skill name"),
        "runtime_name": required_text(skill.runtime_name, "Skill runtime_name"),
        "description": required_text(skill.description, "Skill description"),
        "instructions": instructions,
        "instructions_sha256": sha256_text(instructions),
        "allowed_tools": list(skill.allowed_tools),
        "keywords": list(skill.keywords),
        "compatibility_aliases": list(skill.compatibility_aliases),
        "plugin": skill.plugin_name,
        "source": (
            "plugins/%s/skills/%s/SKILL.md" % (skill.plugin_name, skill.name)
            if skill.plugin_name
            else "skills/%s/SKILL.md" % skill.name
        ),
        "metadata": json_ready(skill.metadata, path="Skill metadata"),
        "interface": {
            "display_name": skill.interface.display_name,
            "short_description": skill.interface.short_description,
            "default_prompt": skill.interface.default_prompt,
            "brand_color": skill.interface.brand_color,
            "icon_small": _relative_skill_path(skill, skill.interface.icon_small),
            "icon_large": _relative_skill_path(skill, skill.interface.icon_large),
        },
        "routing": {
            "examples": list(skill.routing_examples),
            "negative_examples": list(skill.routing_negative_examples),
        },
        "resources": resources,
        "resources_sha256": sha256_json(resources),
    }
    record["content_hash"] = sha256_json(record)
    return record


def _plugin_records(
    manager: "PluginManager | None",
    skills: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    required_plugins = {skill["plugin"] for skill in skills if skill["plugin"] is not None}
    if manager is None:
        if required_plugins:
            raise SnapshotValidationError(
                "plugin_manager is required for Plugin-backed Skills: %s"
                % ", ".join(sorted(required_plugins))
            )
        return []

    skill_hashes = {skill["name"]: skill["content_hash"] for skill in skills}
    records: list[dict[str, Any]] = []
    discovered: set[str] = set()
    for item in manager.list_plugins():
        if not item.get("enabled"):
            continue
        name = required_text(item.get("name"), "Plugin name")
        origin = required_text(item.get("origin"), "Plugin origin")
        if origin not in {"bundled", "user"}:
            raise SnapshotValidationError("Unsupported Plugin origin: %s" % origin)
        base = manager.bundled_plugins_dir if origin == "bundled" else manager.user_plugins_dir
        definition = load_plugin(Path(base) / name)
        if item.get("version") != definition.version:
            raise SnapshotValidationError("Plugin Manager projection changed during snapshot construction")
        records.append(_plugin_record(definition, origin, skill_hashes))
        discovered.add(name)

    missing = required_plugins - discovered
    if missing:
        raise SnapshotValidationError(
            "Visible Plugin Skills are missing enabled manifests: %s" % ", ".join(sorted(missing))
        )
    records.sort(key=lambda record: record["name"])
    require_unique_names(records, "Plugin")
    return records


def _plugin_record(
    definition: PluginDefinition,
    origin: str,
    skill_hashes: Mapping[str, str],
) -> dict[str, Any]:
    try:
        manifest = json.loads(definition.manifest_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:  # pragma: no cover - loader already checked it
        raise SnapshotValidationError("Unable to snapshot Plugin manifest: %s" % definition.name) from exc
    references: list[dict[str, str]] = []
    for skill in definition.skills:
        content_hash = skill_hashes.get(skill.name)
        if content_hash is None:
            raise SnapshotValidationError(
                "Enabled Plugin Skill is missing from the visible registry: %s/%s"
                % (definition.name, skill.name)
            )
        references.append({"name": skill.name, "content_hash": content_hash})

    normalized_manifest = redact_configuration(manifest, path="Plugin manifest")
    record: dict[str, Any] = {
        "name": definition.name,
        "version": definition.version,
        "description": definition.description,
        "origin": origin,
        "manifest": normalized_manifest,
        "manifest_sha256": sha256_json(normalized_manifest),
        "declarative_content": {
            "interface": redact_configuration(definition.interface, path="Plugin interface"),
            "metadata": redact_configuration(definition.metadata, path="Plugin metadata"),
            "skills": references,
        },
    }
    record["content_hash"] = sha256_json(record)
    return record


def _tool_record(tool: "Tool") -> dict[str, Any]:
    name = required_text(getattr(tool, "name", None), "Tool name")
    description = required_text(getattr(tool, "description", None), "Tool description")
    schema = required_mapping(
        json_ready(getattr(tool, "parameters", None), path="Tool schema"),
        "Tool schema",
    )
    policy_method = getattr(tool, "policy_dict", None)
    if callable(policy_method):
        raw_policy = policy_method()
    else:
        to_dict = getattr(getattr(tool, "policy", None), "to_dict", None)
        raw_policy = to_dict() if callable(to_dict) else getattr(tool, "policy", None)
    policy = required_mapping(json_ready(raw_policy, path="Tool policy"), "Tool policy")
    record: dict[str, Any] = {
        "name": name,
        "description": description,
        "input_schema": schema,
        "schema_sha256": sha256_json(schema),
        "policy": policy,
        "policy_sha256": sha256_json(policy),
        "implementation": _tool_implementation_fingerprint(tool),
    }
    record["content_hash"] = sha256_json(record)
    return record


def _tool_implementation_fingerprint(tool: "Tool") -> dict[str, Any]:
    tool_type = type(tool)
    module_name = str(getattr(tool_type, "__module__", "") or "")
    qualname = str(getattr(tool_type, "__qualname__", "") or tool_type.__name__)
    distribution, distribution_version = _distribution_identity(module_name)
    module_hash: str | None = None
    source_file = inspect.getsourcefile(tool_type)
    if source_file:
        try:
            path = Path(source_file)
            module_hash = sha256_bytes(path.read_bytes()) if path.is_file() else None
        except OSError:
            module_hash = None
    identity = {
        "module": required_text(module_name, "Tool implementation module"),
        "qualname": required_text(qualname, "Tool implementation qualname"),
        "distribution": distribution,
        "distribution_version": distribution_version,
        "module_sha256": module_hash,
        "class_sha256": _source_hash(tool_type),
        "execute_sha256": _source_hash(getattr(tool, "execute", None)),
    }
    identity["fingerprint"] = sha256_json(identity)
    return identity


def _profile(value: Mapping[str, Any], label: str) -> dict[str, Any]:
    profile = required_mapping(json_ready(value, path=label), label)
    required_text(profile.get("name"), "%s.name" % label)
    required_text(profile.get("version"), "%s.version" % label)
    return profile


def _sandbox_profile(value: Mapping[str, Any]) -> dict[str, Any]:
    profile = _profile(value, "sandbox_profile")
    string_list(profile.get("enforceable_dimensions"), "sandbox_profile.enforceable_dimensions")
    return profile


def _limits(value: Mapping[str, Any], label: str) -> dict[str, Any]:
    limits = required_mapping(json_ready(value, path=label), label)
    if not limits:
        raise SnapshotValidationError("%s must not be empty" % label)
    for key, item in limits.items():
        if isinstance(item, bool) or not isinstance(item, (int, float)) or item < 0:
            raise SnapshotValidationError("%s.%s must be a non-negative number" % (label, key))
    return limits


def _credential_reference(value: str | None) -> str | None:
    if value is None:
        return None
    reference = value.strip()
    validate_credential_reference(reference)
    return reference


def _project_context_record(
    value: ProjectExecutionContext | None,
) -> dict[str, Any] | None:
    if value is None:
        return None
    if not isinstance(value, ProjectExecutionContext):
        raise SnapshotValidationError(
            "project_context must be a ProjectExecutionContext or null"
        )
    return value.to_snapshot_record()


def _relative_skill_path(skill: SkillDefinition, value: Path | None) -> str | None:
    if value is None:
        return None
    root = skill.root_path.resolve()
    path = Path(value).resolve()
    if not path.is_relative_to(root) or not path.is_file():
        raise SnapshotValidationError("Skill interface asset must stay inside %s" % skill.name)
    return path.relative_to(root).as_posix()


def _snapshot_path(root: Path, value: str | None) -> Path | None:
    return None if value is None else root / Path(value)


def _compare(
    mismatches: list[CapabilityMismatch],
    name: str,
    component: str,
    expected: str,
    actual: str,
) -> None:
    if not hmac.compare_digest(expected, actual):
        mismatches.append(CapabilityMismatch("tool", name, component, expected, actual))


def _source_hash(value: Any) -> str | None:
    if value is None:
        return None
    try:
        return sha256_text(normalize_text(inspect.getsource(value)))
    except (OSError, TypeError):
        return None


@lru_cache(maxsize=None)
def _distribution_identity(module_name: str) -> tuple[str | None, str | None]:
    top_level = module_name.partition(".")[0]
    distributions = sorted(importlib_metadata.packages_distributions().get(top_level, ()))
    if not distributions:
        return None, None
    distribution = distributions[0]
    try:
        return distribution, importlib_metadata.version(distribution)
    except importlib_metadata.PackageNotFoundError:  # pragma: no cover - stale metadata
        return distribution, None


__all__ = [
    "CapabilityMismatch",
    "CapabilityMismatchError",
    "EXECUTION_SNAPSHOT_SCHEMA_VERSION",
    "ExecutionSnapshot",
    "LEGACY_EXECUTION_SNAPSHOT_SCHEMA_VERSION",
    "ProjectExecutionContext",
    "SnapshotValidationError",
    "build_execution_snapshot",
]
