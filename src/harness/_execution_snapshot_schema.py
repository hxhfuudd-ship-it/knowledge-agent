"""Canonical JSON, secret redaction, and versioned snapshot validation."""

from __future__ import annotations

import hashlib
import hmac
import json
import math
import re
from collections.abc import Iterable, Mapping
from pathlib import Path
from types import MappingProxyType
from typing import Any
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit


LEGACY_EXECUTION_SNAPSHOT_SCHEMA_VERSION = "1"
EXECUTION_SNAPSHOT_SCHEMA_VERSION = "2"
MCP_SNAPSHOT_SCHEMA_VERSION = "1"
HOOK_SNAPSHOT_SCHEMA_VERSION = "1"
REDACTED_VALUE = "[REDACTED]"

_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
_CREDENTIAL_REFERENCE_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_.:/-]{0,255}$")
_SECRET_TOKENS = (
    "apikey",
    "accesstoken",
    "authtoken",
    "authorization",
    "bearertoken",
    "clientsecret",
    "credential",
    "password",
    "privatekey",
    "refreshtoken",
    "secret",
    "sessiontoken",
)
_REFERENCE_SUFFIXES = ("env", "name", "ref", "reference")
_URL_FIELD_TOKENS = ("baseurl", "endpoint", "proxyurl", "url")
_RESOURCE_GROUPS = frozenset({"references", "scripts", "assets", "evaluations"})

_TOP_LEVEL_FIELDS_V1 = {
    "schema_version",
    "harness_version",
    "event_schema_version",
    "base_instructions",
    "provider",
    "skills",
    "plugins",
    "tools",
    "policy_profile",
    "sandbox_profile",
    "limits",
    "mcp",
    "hooks",
}
_TOP_LEVEL_FIELDS_V2 = _TOP_LEVEL_FIELDS_V1 | {"project_context"}
_PROJECT_CONTEXT_FIELDS = {
    "project_id",
    "root_fingerprint",
    "revision_id",
    "revision_hash",
    "catalog_hash",
    "engine",
    "table_names",
}


class SnapshotValidationError(ValueError):
    """Snapshot material is incomplete, inconsistent, or non-canonical."""


def validate_snapshot_payload(payload: Mapping[str, Any]) -> None:
    schema_version = payload.get("schema_version")
    if schema_version == LEGACY_EXECUTION_SNAPSHOT_SCHEMA_VERSION:
        # Keep the v1 field contract byte-for-byte compatible. In particular,
        # do not inject a nullable v2 field before validating or hashing it.
        _exact_fields(payload, _TOP_LEVEL_FIELDS_V1, "ExecutionSnapshot")
    elif schema_version == EXECUTION_SNAPSHOT_SCHEMA_VERSION:
        _exact_fields(payload, _TOP_LEVEL_FIELDS_V2, "ExecutionSnapshot")
    else:
        raise SnapshotValidationError("Unsupported ExecutionSnapshot schema_version")
    required_text(payload["harness_version"], "harness_version")
    required_text(payload["event_schema_version"], "event_schema_version")

    if schema_version == EXECUTION_SNAPSHOT_SCHEMA_VERSION:
        _validate_project_context(payload["project_context"])

    base = required_mapping(payload["base_instructions"], "base_instructions")
    _exact_fields(base, {"version", "text", "sha256"}, "base_instructions")
    required_text(base["version"], "base_instructions.version")
    text = required_text(base["text"], "base_instructions.text", strip=False)
    _verify_digest(base["sha256"], sha256_text(text), "base_instructions.sha256")

    provider = required_mapping(payload["provider"], "provider")
    _exact_fields(
        provider,
        {
            "name",
            "model",
            "configuration",
            "model_settings",
            "credential_reference",
            "content_hash",
        },
        "provider",
    )
    required_text(provider["name"], "provider.name")
    required_text(provider["model"], "provider.model")
    configuration = required_mapping(provider["configuration"], "provider.configuration")
    model_settings = required_mapping(provider["model_settings"], "provider.model_settings")
    validate_credential_reference(provider["credential_reference"])
    assert_configuration_redacted(configuration, path="provider.configuration")
    assert_configuration_redacted(model_settings, path="provider.model_settings")
    _verify_record_hash(provider, "content_hash", "provider")

    skills = required_record_list(payload["skills"], "skills")
    plugins = required_record_list(payload["plugins"], "plugins")
    tools = required_record_list(payload["tools"], "tools")
    require_unique_names(skills, "Skill")
    require_unique_names(plugins, "Plugin")
    require_unique_names(tools, "Tool")
    for skill in skills:
        _validate_skill(skill)
    for plugin in plugins:
        _validate_plugin(plugin)
    for tool in tools:
        _validate_tool(tool)
    _validate_plugin_links(skills, plugins)

    _validate_profile(payload["policy_profile"], "policy_profile")
    sandbox = _validate_profile(payload["sandbox_profile"], "sandbox_profile")
    string_list(sandbox.get("enforceable_dimensions"), "sandbox_profile.enforceable_dimensions")

    limits = required_mapping(payload["limits"], "limits")
    _exact_fields(limits, {"context", "loop"}, "limits")
    _validate_limits(limits["context"], "context_limits")
    _validate_limits(limits["loop"], "loop_limits")

    if payload["mcp"] != {
        "schema_version": MCP_SNAPSHOT_SCHEMA_VERSION,
        "servers": [],
        "tools": [],
        "resources": [],
        "prompts": [],
    }:
        raise SnapshotValidationError("Phase 1B MCP snapshot must contain only empty versioned lists")
    if payload["hooks"] != {
        "schema_version": HOOK_SNAPSHOT_SCHEMA_VERSION,
        "definitions": [],
    }:
        raise SnapshotValidationError("Phase 1B Hook snapshot must contain only an empty versioned list")


def _validate_project_context(value: Any) -> None:
    if value is None:
        return
    context = required_mapping(value, "project_context")
    _exact_fields(context, _PROJECT_CONTEXT_FIELDS, "project_context")
    required_text(context["project_id"], "project_context.project_id")
    digest(context["root_fingerprint"], "project_context.root_fingerprint")
    required_text(context["revision_id"], "project_context.revision_id")
    digest(context["revision_hash"], "project_context.revision_hash")
    digest(context["catalog_hash"], "project_context.catalog_hash")
    if context["engine"] != "duckdb":
        raise SnapshotValidationError("project_context.engine must be duckdb")
    table_names = string_list(context["table_names"], "project_context.table_names")
    normalized_names = [name.casefold() for name in table_names]
    if len(normalized_names) != len(set(normalized_names)):
        raise SnapshotValidationError("project_context.table_names contains a duplicate name")


def _validate_skill(skill: Mapping[str, Any]) -> None:
    fields = {
        "name",
        "runtime_name",
        "description",
        "instructions",
        "instructions_sha256",
        "allowed_tools",
        "keywords",
        "compatibility_aliases",
        "plugin",
        "source",
        "metadata",
        "interface",
        "routing",
        "resources",
        "resources_sha256",
        "content_hash",
    }
    name = str(skill.get("name") or "unknown")
    _exact_fields(skill, fields, "Skill %s" % name)
    required_text(skill["name"], "Skill name")
    required_text(skill["runtime_name"], "Skill runtime_name")
    required_text(skill["description"], "Skill description")
    instructions = required_text(skill["instructions"], "Skill instructions", strip=False)
    _verify_digest(skill["instructions_sha256"], sha256_text(instructions), "Skill instructions")
    for key in ("allowed_tools", "keywords", "compatibility_aliases"):
        string_list(skill[key], "Skill %s" % key)
    if skill["plugin"] is not None:
        required_text(skill["plugin"], "Skill plugin")
    required_text(skill["source"], "Skill source")
    required_mapping(skill["metadata"], "Skill metadata")
    interface = required_mapping(skill["interface"], "Skill interface")
    _exact_fields(
        interface,
        {"display_name", "short_description", "default_prompt", "brand_color", "icon_small", "icon_large"},
        "Skill interface",
    )
    if any(value is not None and not isinstance(value, str) for value in interface.values()):
        raise SnapshotValidationError("Skill interface values must be strings or null")
    routing = required_mapping(skill["routing"], "Skill routing")
    _exact_fields(routing, {"examples", "negative_examples"}, "Skill routing")
    string_list(routing["examples"], "Skill routing examples")
    string_list(routing["negative_examples"], "Skill routing negative examples")

    resources = required_record_list(skill["resources"], "Skill resources")
    seen: set[tuple[str, str]] = set()
    for resource in resources:
        _exact_fields(resource, {"kind", "path", "size", "sha256"}, "Skill resource")
        if resource["kind"] not in _RESOURCE_GROUPS:
            raise SnapshotValidationError("Skill resource kind is invalid")
        path = Path(required_text(resource["path"], "Skill resource path"))
        if path.is_absolute() or ".." in path.parts:
            raise SnapshotValidationError("Skill resource path must stay relative")
        key = (resource["kind"], path.as_posix())
        if key in seen:
            raise SnapshotValidationError("Skill resources contain a duplicate path")
        seen.add(key)
        if isinstance(resource["size"], bool) or not isinstance(resource["size"], int) or resource["size"] < 0:
            raise SnapshotValidationError("Skill resource size is invalid")
        digest(resource["sha256"], "Skill resource sha256")
    _verify_digest(skill["resources_sha256"], sha256_json(resources), "Skill resources_sha256")
    _verify_record_hash(skill, "content_hash", "Skill %s" % name)


def _validate_plugin(plugin: Mapping[str, Any]) -> None:
    fields = {
        "name",
        "version",
        "description",
        "origin",
        "manifest",
        "manifest_sha256",
        "declarative_content",
        "content_hash",
    }
    name = required_text(plugin.get("name"), "Plugin name")
    _exact_fields(plugin, fields, "Plugin %s" % name)
    version = required_text(plugin["version"], "Plugin version")
    required_text(plugin["description"], "Plugin description")
    required_text(plugin["origin"], "Plugin origin")
    manifest = required_mapping(plugin["manifest"], "Plugin manifest")
    if manifest.get("name") != name or manifest.get("version") != version:
        raise SnapshotValidationError("Plugin manifest identity does not match its record")
    assert_configuration_redacted(manifest, path="Plugin manifest")
    _verify_digest(plugin["manifest_sha256"], sha256_json(manifest), "Plugin manifest_sha256")
    declarative = required_mapping(plugin["declarative_content"], "Plugin declarative_content")
    _exact_fields(declarative, {"interface", "metadata", "skills"}, "Plugin declarative_content")
    required_mapping(declarative["interface"], "Plugin interface")
    required_mapping(declarative["metadata"], "Plugin metadata")
    assert_configuration_redacted(declarative["interface"], path="Plugin interface")
    assert_configuration_redacted(declarative["metadata"], path="Plugin metadata")
    references = required_record_list(declarative["skills"], "Plugin skills")
    for reference in references:
        _exact_fields(reference, {"name", "content_hash"}, "Plugin Skill reference")
        required_text(reference["name"], "Plugin Skill name")
        digest(reference["content_hash"], "Plugin Skill content_hash")
    _verify_record_hash(plugin, "content_hash", "Plugin %s" % name)


def _validate_tool(tool: Mapping[str, Any]) -> None:
    fields = {
        "name",
        "description",
        "input_schema",
        "schema_sha256",
        "policy",
        "policy_sha256",
        "implementation",
        "content_hash",
    }
    name = required_text(tool.get("name"), "Tool name")
    _exact_fields(tool, fields, "Tool %s" % name)
    required_text(tool["description"], "Tool description")
    schema = required_mapping(tool["input_schema"], "Tool input_schema")
    policy = required_mapping(tool["policy"], "Tool policy")
    _verify_digest(tool["schema_sha256"], sha256_json(schema), "Tool schema_sha256")
    _verify_digest(tool["policy_sha256"], sha256_json(policy), "Tool policy_sha256")
    implementation = required_mapping(tool["implementation"], "Tool implementation")
    _exact_fields(
        implementation,
        {
            "module",
            "qualname",
            "distribution",
            "distribution_version",
            "module_sha256",
            "class_sha256",
            "execute_sha256",
            "fingerprint",
        },
        "Tool implementation",
    )
    required_text(implementation["module"], "Tool implementation module")
    required_text(implementation["qualname"], "Tool implementation qualname")
    for key in ("module_sha256", "class_sha256", "execute_sha256"):
        if implementation[key] is not None:
            digest(implementation[key], "Tool implementation %s" % key)
    _verify_record_hash(implementation, "fingerprint", "Tool implementation")
    _verify_record_hash(tool, "content_hash", "Tool %s" % name)


def _validate_plugin_links(skills: list[dict[str, Any]], plugins: list[dict[str, Any]]) -> None:
    skills_by_name = {skill["name"]: skill for skill in skills}
    plugins_by_name = {plugin["name"]: plugin for plugin in plugins}
    for skill in skills:
        if skill["plugin"] is not None and skill["plugin"] not in plugins_by_name:
            raise SnapshotValidationError("Skill references a missing Plugin: %s" % skill["plugin"])
    for name, plugin in plugins_by_name.items():
        expected = {skill["name"] for skill in skills if skill["plugin"] == name}
        references = plugin["declarative_content"]["skills"]
        actual = [reference["name"] for reference in references]
        if len(actual) != len(set(actual)) or set(actual) != expected:
            raise SnapshotValidationError("Plugin Skill references do not match the visible catalog: %s" % name)
        for reference in references:
            if reference["content_hash"] != skills_by_name[reference["name"]]["content_hash"]:
                raise SnapshotValidationError("Plugin Skill content hash does not match: %s" % reference["name"])


def _validate_profile(value: Any, label: str) -> dict[str, Any]:
    profile = required_mapping(value, label)
    required_text(profile.get("name"), "%s.name" % label)
    required_text(profile.get("version"), "%s.version" % label)
    return profile


def _validate_limits(value: Any, label: str) -> None:
    limits = required_mapping(value, label)
    if not limits:
        raise SnapshotValidationError("%s must not be empty" % label)
    for key, item in limits.items():
        if isinstance(item, bool) or not isinstance(item, (int, float)) or item < 0:
            raise SnapshotValidationError("%s.%s must be a non-negative number" % (label, key))


def redact_configuration(value: Mapping[str, Any], *, path: str) -> dict[str, Any]:
    normalized = json_ready(value, path=path)
    if not isinstance(normalized, dict):  # pragma: no cover - Mapping guarantees this
        raise SnapshotValidationError("%s must be an object" % path)

    def redact(item: Any, field_name: str | None = None) -> Any:
        if field_name is not None and _is_secret_key(field_name):
            return REDACTED_VALUE
        if isinstance(item, dict):
            return {key: redact(child, key) for key, child in item.items()}
        if isinstance(item, list):
            return [redact(child) for child in item]
        if isinstance(item, str) and field_name is not None and _is_url_key(field_name):
            return _redact_url(item)
        return item

    return redact(normalized)


def assert_configuration_redacted(value: Mapping[str, Any], *, path: str) -> None:
    for key, item in value.items():
        child_path = "%s.%s" % (path, key)
        if _is_secret_key(key) and item != REDACTED_VALUE:
            raise SnapshotValidationError("Secret field is not redacted: %s" % child_path)
        if isinstance(item, str) and _is_url_key(key) and item != _redact_url(item):
            raise SnapshotValidationError("URL credentials or secret query values are not redacted: %s" % child_path)
        if isinstance(item, Mapping):
            assert_configuration_redacted(item, path=child_path)
        elif isinstance(item, list):
            for index, child in enumerate(item):
                if isinstance(child, Mapping):
                    assert_configuration_redacted(child, path="%s[%d]" % (child_path, index))


def validate_credential_reference(value: Any) -> None:
    if value is None:
        return
    if not isinstance(value, str) or _CREDENTIAL_REFERENCE_RE.fullmatch(value) is None:
        raise SnapshotValidationError("credential_reference must be a safe reference, not a secret value")


def json_ready(value: Any, *, path: str) -> Any:
    if value is None or isinstance(value, (str, bool, int)):
        return value
    if isinstance(value, float):
        if not math.isfinite(value):
            raise SnapshotValidationError("%s contains a non-finite number" % path)
        return value
    if isinstance(value, Path):
        return value.as_posix()
    if isinstance(value, Mapping):
        result: dict[str, Any] = {}
        for key, item in value.items():
            if not isinstance(key, str):
                raise SnapshotValidationError("%s contains a non-string object key" % path)
            result[key] = json_ready(item, path="%s.%s" % (path, key))
        return result
    if isinstance(value, (list, tuple)):
        return [json_ready(item, path="%s[]" % path) for item in value]
    if isinstance(value, (set, frozenset)):
        normalized = [json_ready(item, path="%s[]" % path) for item in value]
        return sorted(normalized, key=canonical_json)
    raise SnapshotValidationError("%s contains unsupported value %s" % (path, type(value).__name__))


def deep_freeze(value: Any) -> Any:
    if isinstance(value, dict):
        return MappingProxyType({key: deep_freeze(item) for key, item in value.items()})
    if isinstance(value, list):
        return tuple(deep_freeze(item) for item in value)
    return value


def required_text(value: Any, label: str, *, strip: bool = True) -> str:
    if not isinstance(value, str) or not value.strip():
        raise SnapshotValidationError("%s must be a non-empty string" % label)
    return value.strip() if strip else value


def required_mapping(value: Any, label: str) -> dict[str, Any]:
    if not isinstance(value, Mapping):
        raise SnapshotValidationError("%s must be an object" % label)
    return dict(value)


def required_record_list(value: Any, label: str) -> list[dict[str, Any]]:
    if not isinstance(value, list) or not all(isinstance(item, dict) for item in value):
        raise SnapshotValidationError("%s must be a list of objects" % label)
    return value


def string_list(value: Any, label: str) -> list[str]:
    if not isinstance(value, list) or not all(isinstance(item, str) and item for item in value):
        raise SnapshotValidationError("%s must be a list of non-empty strings" % label)
    return value


def require_unique_names(records: Iterable[Mapping[str, Any]], label: str) -> None:
    seen: set[str] = set()
    for record in records:
        name = required_text(record.get("name"), "%s name" % label)
        normalized = name.casefold()
        if normalized in seen:
            raise SnapshotValidationError("Duplicate %s name: %s" % (label, name))
        seen.add(normalized)


def normalize_text(value: Any) -> str:
    if not isinstance(value, str):
        raise SnapshotValidationError("Snapshot instruction text must be a string")
    return value.replace("\r\n", "\n").replace("\r", "\n")


def canonical_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def sha256_json(value: Any) -> str:
    return sha256_text(canonical_json(value))


def sha256_text(value: str) -> str:
    return sha256_bytes(value.encode("utf-8"))


def sha256_bytes(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def digest(value: Any, label: str) -> str:
    if not isinstance(value, str) or _SHA256_RE.fullmatch(value) is None:
        raise SnapshotValidationError("%s must be a SHA-256 digest" % label)
    return value


def _verify_digest(value: Any, expected: str, label: str) -> None:
    if not hmac.compare_digest(digest(value, label), expected):
        raise SnapshotValidationError("%s does not match its content" % label)


def _verify_record_hash(record: Mapping[str, Any], field: str, label: str) -> None:
    core = {key: value for key, value in record.items() if key != field}
    _verify_digest(record.get(field), sha256_json(core), "%s %s" % (label, field))


def _exact_fields(value: Mapping[str, Any], expected: set[str], label: str) -> None:
    if set(value) != expected:
        raise SnapshotValidationError("%s fields are invalid" % label)


def _is_secret_key(key: str) -> bool:
    normalized = re.sub(r"[^a-z0-9]", "", str(key).casefold())
    if normalized.endswith(_REFERENCE_SUFFIXES):
        return False
    return normalized == "token" or any(token in normalized for token in _SECRET_TOKENS)


def _is_url_key(key: str) -> bool:
    normalized = re.sub(r"[^a-z0-9]", "", str(key).casefold())
    return any(normalized.endswith(token) for token in _URL_FIELD_TOKENS)


def _redact_url(value: str) -> str:
    try:
        parsed = urlsplit(value)
    except ValueError:
        return REDACTED_VALUE
    if not parsed.scheme or not parsed.netloc:
        return value
    hostname = parsed.hostname or ""
    if ":" in hostname and not hostname.startswith("["):
        hostname = "[%s]" % hostname
    netloc = hostname
    try:
        if parsed.port is not None:
            netloc += ":%d" % parsed.port
    except ValueError:
        return REDACTED_VALUE
    query = [
        (key, REDACTED_VALUE if _is_secret_key(key) else item)
        for key, item in parse_qsl(parsed.query, keep_blank_values=True)
    ]
    return urlunsplit((parsed.scheme, netloc, parsed.path, urlencode(query), ""))


__all__ = [
    "EXECUTION_SNAPSHOT_SCHEMA_VERSION",
    "HOOK_SNAPSHOT_SCHEMA_VERSION",
    "LEGACY_EXECUTION_SNAPSHOT_SCHEMA_VERSION",
    "MCP_SNAPSHOT_SCHEMA_VERSION",
    "REDACTED_VALUE",
    "SnapshotValidationError",
    "canonical_json",
    "deep_freeze",
    "digest",
    "json_ready",
    "normalize_text",
    "redact_configuration",
    "require_unique_names",
    "required_mapping",
    "required_record_list",
    "required_text",
    "sha256_bytes",
    "sha256_json",
    "sha256_text",
    "string_list",
    "validate_credential_reference",
    "validate_snapshot_payload",
]
