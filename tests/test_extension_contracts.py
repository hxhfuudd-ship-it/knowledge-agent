"""Conformance tests for declarative Hooks, Commands, and Subagents."""

from __future__ import annotations

import pytest

from src.commands import (
    CommandArgument,
    CommandDefinition,
    CommandError,
    CommandRegistry,
)
from src.hooks import HookContext, HookDefinition, HookRegistry, HookResult
from src.subagents import SubagentDefinition, SubagentRegistry, SubagentResult


def test_hook_registry_is_sorted_matched_and_aggregates_fail_closed_decisions():
    registry = HookRegistry(
        [
            HookDefinition("audit", "PreToolUse", ("audit-hook",), matcher="sql"),
            HookDefinition("policy", "PreToolUse", ("policy-hook",)),
            HookDefinition("ignored", "PostToolUse", ("ignored-hook",), enabled=False),
        ]
    )
    context = HookContext("PreToolUse", run_id="run-1", payload={"tool_name": "sql_query"})

    class Executor:
        def execute(self, definition, context):
            del context
            return HookResult(definition.name, definition.event, "ask" if definition.name == "audit" else "allow")

    dispatch = registry.dispatch(context, Executor())
    assert [result.hook_name for result in dispatch.results] == ["audit", "policy"]
    assert dispatch.decision == "ask"
    assert registry.snapshot()["definitions"][0]["content_hash"]


def test_hook_context_and_definition_reject_unknown_or_unsafe_values():
    with pytest.raises(ValueError, match="Unknown Hook event"):
        HookContext("Unknown")
    with pytest.raises(ValueError, match="argv"):
        HookDefinition("audit", "PreToolUse", ())
    with pytest.raises(ValueError, match="regex"):
        HookDefinition("audit", "PreToolUse", ("audit",), matcher="[")


def test_hook_executor_failure_is_fail_closed():
    registry = HookRegistry([HookDefinition("audit", "PreToolUse", ("audit",))])

    class BrokenExecutor:
        def execute(self, definition, context):
            del definition, context
            raise RuntimeError("broken")

    dispatch = registry.dispatch(HookContext("PreToolUse"), BrokenExecutor())
    assert dispatch.decision == "deny"
    assert dispatch.results[0].error == "executor_error:RuntimeError"


def test_command_registry_parses_named_and_positional_arguments_without_running_model():
    registry = CommandRegistry(
        [
            CommandDefinition(
                "/summarize",
                "Summarize a document",
                "Summarize $file with focus {{focus}}. Extra: $ARGUMENTS",
                arguments=(
                    CommandArgument("file", required=True),
                    CommandArgument("focus", default="key points"),
                ),
            )
        ]
    )

    expansion = registry.expand('/summarize report.md focus="risks" extra context')
    assert expansion.command_name == "summarize"
    assert expansion.arguments["file"] == "report.md"
    assert expansion.arguments["focus"] == "risks"
    assert "Extra: extra context" in expansion.prompt

    with pytest.raises(CommandError, match="Missing required"):
        registry.expand("/summarize")


def test_command_registry_is_case_insensitive_but_keeps_canonical_names():
    registry = CommandRegistry([CommandDefinition("hello-world", "Hello", "hello")])
    assert registry.get("/HELLO-WORLD").invocation_name == "/hello-world"
    assert [item.name for item in registry.list()] == ["hello-world"]


def test_subagent_registry_creates_explicit_traceable_request_and_normalizes_result():
    registry = SubagentRegistry(
        [
            SubagentDefinition(
                "researcher",
                "Find sources",
                "Use only approved sources.",
                allowed_tools=("search",),
                max_turns=3,
            )
        ]
    )
    request = registry.request(
        "researcher",
        prompt="Find references for this claim",
        parent_run_id="run-1",
        parent_turn_id="turn-1",
        context={"claim": "A"},
        request_id="subrun-1",
    )
    assert request.definition.name == "researcher"
    assert request.to_dict()["parent_run_id"] == "run-1"
    result = SubagentResult("completed", "done", request_id=request.request_id, usage={"turns": 1})
    assert result.to_dict()["status"] == "completed"


def test_subagent_registry_rejects_duplicate_names_and_invalid_budget():
    with pytest.raises(ValueError, match="max_turns"):
        SubagentDefinition("researcher", "Find", "Instructions", max_turns=0)
    definition = SubagentDefinition("researcher", "Find", "Instructions")
    with pytest.raises(ValueError, match="Duplicate"):
        SubagentRegistry([definition, definition])
    with pytest.raises(ValueError, match="parent_run_id"):
        SubagentRegistry([definition]).request("researcher", prompt="work", parent_run_id="")
