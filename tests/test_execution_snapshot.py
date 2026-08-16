"""Authoritative ExecutionSnapshot construction and compatibility checks."""

from __future__ import annotations

import hashlib
import json
from dataclasses import FrozenInstanceError
from pathlib import Path

import pytest

from src.harness.execution_snapshot import (
    CapabilityMismatchError,
    ExecutionSnapshot,
    ProjectExecutionContext,
    SnapshotValidationError,
    build_execution_snapshot,
)
from src.permissions import ToolPolicy
from src.plugins import PluginManager
from src.sessions.store import SessionStore
from src.skills import SkillRegistry
from src.skills.definition import SkillDefinition
from src.tools.base import Tool


PROJECT_ROOT = Path(__file__).parent.parent
PLUGINS_DIR = PROJECT_ROOT / "plugins"
HOST_SKILLS_DIR = PROJECT_ROOT / "skills"


class SnapshotTool(Tool):
    name = "snapshot_tool"
    description = "A deterministic test Tool"
    parameters = {
        "type": "object",
        "properties": {"value": {"type": "integer"}},
        "required": ["value"],
        "additionalProperties": False,
    }
    policy = ToolPolicy(risk_level="low", read_only=True, idempotent=True)

    def execute(self, **kwargs) -> str:
        return str(kwargs["value"])


class ChangedSnapshotTool(Tool):
    name = "snapshot_tool"
    description = "A deterministic test Tool"
    parameters = {
        "type": "object",
        "properties": {"value": {"type": "string"}},
        "required": ["value"],
        "additionalProperties": False,
    }
    policy = ToolPolicy(risk_level="high", requires_confirmation=True)

    def execute(self, **kwargs) -> str:
        return "changed:%s" % kwargs["value"]


class ExtraTool(Tool):
    name = "extra_tool"
    description = "A newly installed Tool"
    parameters = {"type": "object", "properties": {}}
    policy = ToolPolicy(risk_level="low", read_only=True)

    def execute(self, **kwargs) -> str:
        del kwargs
        return "ok"


def _manager(tmp_path: Path, *, name: str = "agent") -> PluginManager:
    return PluginManager(
        SessionStore(str(tmp_path / (name + ".db"))),
        bundled_plugins_dir=PLUGINS_DIR,
        user_plugins_dir=tmp_path / (name + "-plugins"),
        host_skills_dir=HOST_SKILLS_DIR,
    )


def _snapshot(
    tmp_path: Path,
    *,
    manager: PluginManager | None = None,
    tools: list[Tool] | None = None,
    project_context: ProjectExecutionContext | None = None,
) -> tuple[ExecutionSnapshot, PluginManager]:
    plugin_manager = manager or _manager(tmp_path)
    snapshot = build_execution_snapshot(
        harness_version="0.2.0",
        event_schema_version="v1",
        base_instructions="System instructions\r\nwith normalized lines.",
        base_instructions_version="base-2026-08-14",
        provider="openai",
        model="gpt-test",
        provider_settings={
            "base_url": "https://user:password@example.test/v1?token=query-secret",
            "api_key": "top-secret",
            "api_key_env": "OPENAI_API_KEY",
            "headers": {"Authorization": "Bearer header-secret"},
        },
        model_settings={"temperature": 0, "max_tokens": 4096},
        credential_reference="OPENAI_API_KEY",
        skill_registry=plugin_manager.registry,
        plugin_manager=plugin_manager,
        tools=tools or [SnapshotTool()],
        policy_profile={
            "name": "default-tool-policy",
            "version": "1",
            "approval_mode": "run_state",
        },
        sandbox_profile={
            "name": "per-tool",
            "version": "1",
            "enforceable_dimensions": ["python_ast", "timeout", "filesystem_scope"],
        },
        context_limits={"max_characters": 80_000, "max_attachment_characters": 48_000},
        loop_limits={"max_turns": 10, "tool_timeout_seconds": 30},
        project_context=project_context,
    )
    return snapshot, plugin_manager


def test_snapshot_is_deterministic_complete_json_ready_and_secret_free(tmp_path):
    first, _manager_one = _snapshot(tmp_path / "first")
    second, _manager_two = _snapshot(tmp_path / "second")

    assert first.snapshot_hash == second.snapshot_hash
    assert first.canonical_payload_json == second.canonical_payload_json
    assert ExecutionSnapshot.from_json(first.to_json()) == first
    json.dumps(first.to_dict(), ensure_ascii=False)

    payload = first.to_dict()
    assert payload["schema_version"] == "2"
    assert payload["project_context"] is None
    assert payload["harness_version"] == "0.2.0"
    assert payload["event_schema_version"] == "v1"
    assert payload["base_instructions"]["text"] == "System instructions\nwith normalized lines."
    assert len(payload["base_instructions"]["sha256"]) == 64
    assert payload["provider"]["configuration"]["api_key"] == "[REDACTED]"
    assert payload["provider"]["configuration"]["api_key_env"] == "OPENAI_API_KEY"
    assert payload["provider"]["configuration"]["headers"]["Authorization"] == "[REDACTED]"
    assert payload["provider"]["model_settings"]["max_tokens"] == 4096
    assert payload["provider"]["credential_reference"] == "OPENAI_API_KEY"
    assert payload["mcp"] == {
        "schema_version": "1",
        "servers": [],
        "tools": [],
        "resources": [],
        "prompts": [],
    }
    assert payload["hooks"] == {"schema_version": "1", "definitions": []}

    serialized = first.to_json()
    for secret in ("top-secret", "password", "query-secret", "header-secret"):
        assert secret not in serialized

    assert [skill["name"] for skill in payload["skills"]] == [
        "doc-qa",
        "analyze-data",
        "query-data",
        "visualize-data",
        "write-analysis-report",
    ]
    analyze = next(skill for skill in payload["skills"] if skill["name"] == "analyze-data")
    assert analyze["instructions"]
    assert analyze["allowed_tools"]
    assert analyze["routing"]["examples"]
    assert analyze["routing"]["negative_examples"]
    assert {item["kind"] for item in analyze["resources"]} == {
        "references",
        "scripts",
        "evaluations",
    }
    assert all(item["sha256"] and item["size"] > 0 for item in analyze["resources"])

    plugin = payload["plugins"][0]
    assert plugin["name"] == "data-analyst"
    assert plugin["version"] == "0.1.0"
    assert plugin["origin"] == "bundled"
    assert plugin["manifest"]["interface"]["displayName"] == "数据分析工具包"
    assert plugin["declarative_content"]["skills"][0]["content_hash"]

    tool = payload["tools"][0]
    assert tool["input_schema"] == SnapshotTool.parameters
    assert tool["policy"] == SnapshotTool.policy.to_dict()
    assert tool["implementation"]["module"] == __name__
    assert tool["implementation"]["qualname"].endswith("SnapshotTool")
    assert len(tool["implementation"]["fingerprint"]) == 64

    returned = first.to_dict()
    returned["skills"][0]["instructions"] = "mutated"
    assert first.to_dict()["skills"][0]["instructions"] != "mutated"
    with pytest.raises(FrozenInstanceError):
        first.snapshot_hash = "0" * 64  # type: ignore[misc]


def test_v2_snapshot_freezes_exact_project_revision_context(tmp_path):
    context = ProjectExecutionContext(
        project_id="prj_olist",
        root_fingerprint="1" * 64,
        revision_id="rev_20260815",
        revision_hash="2" * 64,
        catalog_hash="3" * 64,
        engine="duckdb",
        table_names=["orders", "order_items"],  # type: ignore[arg-type]
    )

    snapshot, _manager_instance = _snapshot(tmp_path, project_context=context)

    assert context.table_names == ("orders", "order_items")
    assert snapshot.to_dict()["project_context"] == {
        "project_id": "prj_olist",
        "root_fingerprint": "1" * 64,
        "revision_id": "rev_20260815",
        "revision_hash": "2" * 64,
        "catalog_hash": "3" * 64,
        "engine": "duckdb",
        "table_names": ["orders", "order_items"],
    }
    with pytest.raises(FrozenInstanceError):
        context.revision_id = "rev_changed"  # type: ignore[misc]


def test_v1_snapshot_validation_and_hash_remain_compatible():
    payload = _legacy_v1_payload()

    snapshot = ExecutionSnapshot.from_payload(payload)

    assert snapshot.snapshot_hash == "180937dcfa952d6623f8b32c268b7db1213413cad45b5b1f3412c394449b6979"
    assert snapshot.to_dict()["schema_version"] == "1"
    assert "project_context" not in snapshot.to_dict()
    assert ExecutionSnapshot.from_json(snapshot.to_json()) == snapshot

    with_v2_field = dict(payload)
    with_v2_field["project_context"] = None
    with pytest.raises(SnapshotValidationError, match="fields are invalid"):
        ExecutionSnapshot.from_payload(with_v2_field)


@pytest.mark.parametrize(
    ("mutate", "message"),
    [
        (lambda payload: payload.pop("project_context"), "fields are invalid"),
        (
            lambda payload: payload["project_context"].update({"unexpected": True}),
            "fields are invalid",
        ),
        (
            lambda payload: payload["project_context"].update({"catalog_hash": "invalid"}),
            "must be a SHA-256 digest",
        ),
        (
            lambda payload: payload["project_context"].update({"engine": "sqlite"}),
            "must be duckdb",
        ),
        (
            lambda payload: payload["project_context"].update(
                {"table_names": ["orders", "ORDERS"]}
            ),
            "duplicate name",
        ),
    ],
)
def test_v2_project_context_validation_is_exact(tmp_path, mutate, message):
    context = ProjectExecutionContext(
        project_id="prj_olist",
        root_fingerprint="1" * 64,
        revision_id="rev_20260815",
        revision_hash="2" * 64,
        catalog_hash="3" * 64,
        engine="duckdb",
        table_names=("orders",),
    )
    snapshot, _manager_instance = _snapshot(tmp_path, project_context=context)
    payload = snapshot.to_dict()
    payload.pop("snapshot_hash")

    mutate(payload)

    with pytest.raises(SnapshotValidationError, match=message):
        ExecutionSnapshot.from_payload(payload)


def test_snapshot_builder_requires_the_immutable_project_context_contract(tmp_path):
    with pytest.raises(SnapshotValidationError, match="ProjectExecutionContext or null"):
        _snapshot(tmp_path, project_context={})  # type: ignore[arg-type]


def test_snapshot_rebuilds_skill_registry_after_live_plugin_state_changes(tmp_path):
    snapshot, manager = _snapshot(tmp_path)
    manager.disable("data-analyst")
    assert [skill.name for skill in manager.registry.list_skills()] == ["doc-qa"]

    rebuilt = snapshot.rebuild_skill_registry()
    assert [skill.name for skill in rebuilt.list_skills()] == [
        "doc-qa",
        "analyze-data",
        "query-data",
        "visualize-data",
        "write-analysis-report",
    ]
    assert rebuilt.get("sql_expert").name == "query-data"
    assert rebuilt.match("知识库里怎么定义 GMV").name == "doc-qa"
    analyze = rebuilt.get("analyze-data")
    assert analyze.instructions
    assert analyze.routing_examples
    assert analyze.resources.references
    assert ".execution-snapshots" in analyze.resources.references[0].as_posix()
    with pytest.raises(TypeError):
        analyze.metadata["changed"] = True  # type: ignore[index]


def test_tool_verification_reports_structured_capability_mismatches(tmp_path):
    snapshot, _manager_instance = _snapshot(tmp_path)

    snapshot.verify_tools([SnapshotTool()])
    snapshot.verify_tools([SnapshotTool(), ExtraTool()])

    with pytest.raises(CapabilityMismatchError) as changed:
        snapshot.verify_tools([ChangedSnapshotTool()])
    assert changed.value.category == "capability_mismatch"
    assert changed.value.capability_name == "snapshot_tool"
    assert {item.component for item in changed.value.mismatches} == {
        "input_schema",
        "policy",
        "implementation",
    }
    details = changed.value.to_dict()
    assert details["code"] == "capability_mismatch"
    assert details["mismatches"][0]["capability_type"] == "tool"

    with pytest.raises(CapabilityMismatchError) as missing:
        snapshot.verify_tools([])
    assert missing.value.mismatches[0].component == "availability"
    assert missing.value.mismatches[0].actual == "missing"

    with pytest.raises(CapabilityMismatchError) as unexpected:
        snapshot.verify_tools([SnapshotTool(), ExtraTool()], reject_unexpected=True)
    assert unexpected.value.mismatches[0].capability_name == "extra_tool"
    assert unexpected.value.mismatches[0].actual == "present"


def test_snapshot_validation_rejects_tampering_unredacted_secrets_and_future_placeholders(tmp_path):
    snapshot, _manager_instance = _snapshot(tmp_path)

    tampered = snapshot.to_dict()
    tampered["base_instructions"]["text"] = "changed after hashing"
    with pytest.raises(SnapshotValidationError, match="does not match"):
        ExecutionSnapshot.from_dict(tampered)

    unredacted = snapshot.to_dict()
    unredacted.pop("snapshot_hash")
    unredacted["provider"]["configuration"]["api_key"] = "raw-secret"
    provider = dict(unredacted["provider"])
    provider.pop("content_hash")
    unredacted["provider"]["content_hash"] = __import__("hashlib").sha256(
        json.dumps(
            provider,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
    ).hexdigest()
    with pytest.raises(SnapshotValidationError, match="not redacted"):
        ExecutionSnapshot.from_payload(unredacted)

    speculative = snapshot.to_dict()
    speculative.pop("snapshot_hash")
    speculative["mcp"]["servers"] = [{"name": "not-implemented"}]
    with pytest.raises(SnapshotValidationError, match="empty versioned lists"):
        ExecutionSnapshot.from_payload(speculative)


def test_plugin_backed_skills_require_plugin_manager_for_manifest_and_origin(tmp_path):
    skill = SkillDefinition(
        name="plugin-skill",
        description="Plugin Skill",
        instructions="Follow this workflow.",
        allowed_tools=(),
        keywords=(),
        compatibility_aliases=(),
        source_path=tmp_path / "plugin-skill" / "SKILL.md",
        metadata={},
        plugin_name="missing-plugin",
    )
    with pytest.raises(SnapshotValidationError, match="plugin_manager is required"):
        build_execution_snapshot(
            harness_version="0.2.0",
            event_schema_version="v1",
            base_instructions="System instructions",
            base_instructions_version="1",
            provider="openai",
            model="gpt-test",
            skill_registry=SkillRegistry([skill]),
            tools=[SnapshotTool()],
            policy_profile={"name": "default", "version": "1"},
            sandbox_profile={
                "name": "none",
                "version": "1",
                "enforceable_dimensions": [],
            },
            context_limits={"max_characters": 1},
            loop_limits={"max_turns": 1},
        )


def _legacy_v1_payload() -> dict:
    base_text = "Legacy instructions"
    provider = {
        "name": "openai",
        "model": "gpt-legacy",
        "configuration": {},
        "model_settings": {},
        "credential_reference": None,
    }
    provider["content_hash"] = _sha256_json(provider)
    return {
        "schema_version": "1",
        "harness_version": "0.2.0",
        "event_schema_version": "1",
        "base_instructions": {
            "version": "legacy-base",
            "text": base_text,
            "sha256": hashlib.sha256(base_text.encode("utf-8")).hexdigest(),
        },
        "provider": provider,
        "skills": [],
        "plugins": [],
        "tools": [],
        "policy_profile": {"name": "legacy-policy", "version": "1"},
        "sandbox_profile": {
            "name": "legacy-sandbox",
            "version": "1",
            "enforceable_dimensions": [],
        },
        "limits": {
            "context": {"max_characters": 1000},
            "loop": {"max_turns": 3},
        },
        "mcp": {
            "schema_version": "1",
            "servers": [],
            "tools": [],
            "resources": [],
            "prompts": [],
        },
        "hooks": {"schema_version": "1", "definitions": []},
    }


def _sha256_json(value: object) -> str:
    encoded = json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()
