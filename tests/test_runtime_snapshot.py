"""Focused runtime tests for immutable ExecutionSnapshot execution."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from src.agent.runtime import OpenAIAgentsRuntime, runtime_failure_details
from src.harness.contracts import RuntimeEvent, TurnRequest
from src.harness.execution_snapshot import (
    CapabilityMismatch,
    CapabilityMismatchError,
    ExecutionSnapshot,
    build_execution_snapshot,
)
from src.permissions import ToolPolicy
from src.skills import SkillRegistry
from src.skills.definition import SkillDefinition
from src.tools.base import Tool


class FrozenTool(Tool):
    name = "frozen_tool"
    description = "Frozen Tool"
    parameters = {
        "type": "object",
        "properties": {"value": {"type": "string"}},
        "required": ["value"],
        "additionalProperties": False,
    }
    policy = ToolPolicy(risk_level="low", read_only=True, idempotent=True)

    def execute(self, **kwargs) -> str:
        return str(kwargs["value"])


class ChangedFrozenTool(Tool):
    name = "frozen_tool"
    description = "Frozen Tool"
    parameters = {
        "type": "object",
        "properties": {"value": {"type": "integer"}},
        "required": ["value"],
        "additionalProperties": False,
    }
    policy = ToolPolicy(risk_level="high", requires_confirmation=True)

    def execute(self, **kwargs) -> str:
        return "changed:%s" % kwargs["value"]


class ExtraTool(Tool):
    name = "extra_tool"
    description = "Installed after the Run started"
    parameters = {"type": "object", "properties": {}}
    policy = ToolPolicy(risk_level="low", read_only=True)

    def execute(self, **kwargs) -> str:
        del kwargs
        return "extra"


class EmptyResult:
    interruptions = []
    final_output = "frozen response"
    run_loop_exception = None

    async def stream_events(self):
        if False:  # pragma: no cover - keeps this an async generator
            yield None


class CapturingRunner:
    calls: list[dict] = []

    @classmethod
    def run_streamed(cls, agent, run_input, **kwargs):
        cls.calls.append({"agent": agent, "run_input": run_input, "kwargs": kwargs})
        return EmptyResult()


def _skill(tmp_path: Path, name: str, instructions: str) -> SkillDefinition:
    return SkillDefinition(
        name=name,
        description="Skill %s" % name,
        instructions=instructions,
        allowed_tools=("frozen_tool",),
        keywords=(name,),
        compatibility_aliases=(),
        source_path=tmp_path / name / "SKILL.md",
        metadata={"keywords": [name]},
    )


def _snapshot(tmp_path: Path):
    registry = SkillRegistry([_skill(tmp_path, "frozen-skill", "FROZEN SKILL INSTRUCTIONS")])
    return build_execution_snapshot(
        harness_version="0.2.0",
        event_schema_version="1",
        base_instructions="FROZEN BASE INSTRUCTIONS",
        base_instructions_version="frozen-base",
        provider="openai",
        model="frozen-model",
        skill_registry=registry,
        tools=[FrozenTool()],
        provider_settings={},
        model_settings={"temperature": 0.25, "max_tokens": 123},
        policy_profile={"name": "default", "version": "1"},
        sandbox_profile={"name": "per-tool", "version": "1", "enforceable_dimensions": []},
        context_limits={"max_characters": 1000},
        loop_limits={"max_turns": 7},
    )


def _request(snapshot, *, snapshot_hash: str | None = None, prompt: str = "$frozen-skill run"):
    return TurnRequest(
        thread_id="thread_snapshot",
        history=[],
        prompt=prompt,
        approved_tools=set(),
        execution_snapshot=json.loads(snapshot.canonical_payload_json),
        execution_snapshot_hash=snapshot_hash or snapshot.snapshot_hash,
    )


def test_execute_rejects_incomplete_or_mismatched_snapshot_hash(tmp_path):
    snapshot = _snapshot(tmp_path)
    runtime = OpenAIAgentsRuntime(tool_factory=lambda: [FrozenTool()])

    with pytest.raises(CapabilityMismatchError) as missing:
        runtime.execute(
            TurnRequest(
                thread_id="thread_snapshot",
                history=[],
                prompt="run",
                approved_tools=set(),
                execution_snapshot=json.loads(snapshot.canonical_payload_json),
            )
        )
    assert missing.value.component == "hash_pair"

    with pytest.raises(CapabilityMismatchError) as wrong:
        runtime.execute(_request(snapshot, snapshot_hash="0" * 64))
    assert wrong.value.component == "hash"


def test_execute_accepts_an_existing_v1_snapshot_without_upgrading_it(tmp_path):
    current = _snapshot(tmp_path)
    payload = json.loads(current.canonical_payload_json)
    payload["schema_version"] = "1"
    payload.pop("project_context")
    legacy = ExecutionSnapshot.from_payload(payload)
    CapturingRunner.calls.clear()
    runtime = OpenAIAgentsRuntime(
        runner=CapturingRunner,
        run_state_class=object,
        tool_factory=lambda: [FrozenTool()],
    )

    events = list(runtime.execute(_request(legacy)))

    assert events[-1].type == "completed"
    assert json.loads(legacy.canonical_payload_json)["schema_version"] == "1"
    assert "project_context" not in json.loads(legacy.canonical_payload_json)


def test_execute_freezes_skill_registry_tools_prompt_model_settings_and_loop(tmp_path):
    snapshot = _snapshot(tmp_path)
    CapturingRunner.calls.clear()
    live_registry = SkillRegistry([_skill(tmp_path, "live-skill", "LIVE SKILL INSTRUCTIONS")])
    runtime = OpenAIAgentsRuntime(
        runner=CapturingRunner,
        run_state_class=object,
        skill_registry=live_registry,
        model="live-model",
        tool_factory=lambda: [FrozenTool(), ExtraTool()],
    )

    events = list(runtime.execute(_request(snapshot)))

    assert [event.type for event in events] == ["skill_selected", "completed"]
    assert events[0].data["canonical_name"] == "frozen-skill"
    assert events[-1].data["model"] == "frozen-model"
    captured = CapturingRunner.calls[-1]
    assert captured["kwargs"]["max_turns"] == 7
    agent = captured["agent"]
    assert agent.model == "frozen-model"
    assert agent.model_settings.temperature == 0.25
    assert agent.model_settings.max_tokens == 123
    assert {tool.name for tool in agent.tools} == {"activate_skill", "frozen_tool"}

    from agents.run_context import RunContextWrapper

    system_prompt = asyncio.run(agent.get_system_prompt(RunContextWrapper(captured["kwargs"]["context"])))
    assert "FROZEN BASE INSTRUCTIONS" in system_prompt
    assert "FROZEN SKILL INSTRUCTIONS" in system_prompt
    assert "LIVE SKILL INSTRUCTIONS" not in system_prompt


def test_execute_rejects_changed_frozen_tool_capabilities(tmp_path):
    snapshot = _snapshot(tmp_path)
    runtime = OpenAIAgentsRuntime(tool_factory=lambda: [ChangedFrozenTool()])

    with pytest.raises(CapabilityMismatchError) as mismatch:
        runtime.execute(_request(snapshot))

    assert mismatch.value.category == "capability_mismatch"
    assert {item.component for item in mismatch.value.mismatches} == {
        "input_schema",
        "policy",
        "implementation",
    }


def test_runtime_failure_details_classifies_capability_mismatch():
    error = CapabilityMismatchError(
        [CapabilityMismatch("tool", "frozen_tool", "policy", "expected", "actual")]
    )

    details = runtime_failure_details(error, provider="openai", model="frozen-model")

    assert details["category"] == "capability_mismatch"
    assert details["retryable"] is False
    assert details["provider"] == "openai"
    assert details["model"] == "frozen-model"
    assert details["mismatches"][0]["component"] == "policy"
