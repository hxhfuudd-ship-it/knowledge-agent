"""The single production Agent runtime for the desktop application.

``AgentRuntime`` is deliberately small: persistence and HTTP code do not know
which Agent framework is running.  ``OpenAIAgentsRuntime`` is the production
implementation and uses serializable OpenAI Agents SDK ``RunState`` objects
for human-in-the-loop continuation.
"""

from __future__ import annotations

import asyncio
import hashlib
import inspect
import json
import logging
import os
import re
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Iterator
from urllib.parse import urlparse

from .. import config
from ..harness.contracts import (
    ApprovalDecisions,
    AgentRuntime,
    ProjectExecutionContext,
    RuntimeEvent,
    TurnRequest,
)
from ..harness.execution_snapshot import (
    CapabilityMismatch,
    CapabilityMismatchError,
    ExecutionSnapshot,
    SnapshotValidationError,
)
from ..permissions import PermissionService
from .instructions import (
    BASE_SYSTEM_PROMPT,
    format_active_skills,
    format_runtime_capabilities,
    format_skill_catalog,
)
from .tool_adapter import build_project_tools, tool_output_is_error
from ..harness.tool_runtime import (
    ToolEffectStatus,
    ToolRuntime,
    effect_status_for_exception,
    normalize_tool_outcome,
    outcome_from_exception,
    replay_policy_for_tool,
)

logger = logging.getLogger(__name__)

_SKILL_ACTIVATION_TOOL = "activate_skill"
_ACTIVE_SKILLS_KEY = "active_skills"
_SKILL_CATALOG_KEY = "skill_catalog"
_AVAILABLE_TOOLS_KEY = "available_tools"
_SKILL_PROTOCOL_VERSION = 1
_PROJECT_DATA_TOOLS = frozenset({"list_tables", "describe_table", "sql_query"})


@dataclass(frozen=True)
class _FrozenExecution:
    registry: Any
    tools: tuple[Any, ...]
    base_instructions: str
    provider: str
    model_name: str
    sdk_model: Any
    model_settings: dict[str, Any]
    max_turns: int


# Keep provider/SDK exception details out of the durable user-facing message.
# LiteLLM frequently wraps a transport error in ``InternalServerError`` (for
# example ``OpenAIException - Connection error``), so checking only the class
# name would incorrectly present a network outage as a provider 500.
_RUNTIME_ERROR_MESSAGES = {
    "configuration": "模型服务配置不完整，请检查 provider、model、API 地址和凭据配置。",
    "authentication": "模型服务认证失败，请检查 API Key 是否有效后重试。",
    "connection": "无法连接模型服务，请检查网络、代理或 API 地址后重试。",
    "timeout": "模型服务响应超时，请稍后重试。",
    "rate_limit": "模型服务暂时限流，请稍后重试。",
    "provider_unavailable": "模型服务暂时不可用，请稍后重试。",
    "bad_request": "模型请求参数不被当前服务支持，请检查模型或 Provider 配置。",
    "tool_unavailable": "当前任务需要的工具不可用；请先打开对应的数据项目后重试。",
    "capability_mismatch": "执行环境与任务的冻结能力快照不一致，无法安全继续。",
    "unknown": "模型运行失败，请稍后重试。",
}

_RETRYABLE_RUNTIME_ERROR_CATEGORIES = {
    "connection",
    "timeout",
    "rate_limit",
    "provider_unavailable",
}


def runtime_failure_details(
    exc: BaseException,
    *,
    provider: str | None = None,
    model: str | None = None,
) -> dict[str, Any]:
    """Return a safe, structured description of a model/runtime failure.

    Provider SDKs can include request URLs, response bodies, and occasionally
    credential material in ``str(exc)``.  The returned ``message`` is an
    intentionally stable Chinese explanation suitable for persistence and the
    UI; the complete exception remains available in the server log only.
    """

    category = _classify_runtime_error(exc)
    provider = provider or _configured_provider()
    model = model or _configured_model_name()
    details: dict[str, Any] = {
        "message": _RUNTIME_ERROR_MESSAGES[category],
        "category": category,
        "retryable": category in _RETRYABLE_RUNTIME_ERROR_CATEGORIES,
        "provider": provider,
        "model": model,
    }
    if category == "configuration":
        credential_env = _configured_credential_env(provider)
        if credential_env:
            details["credential_env"] = credential_env
    mismatch = next(
        (item for item in _exception_chain(exc) if isinstance(item, CapabilityMismatchError)),
        None,
    )
    if mismatch is not None:
        details["mismatches"] = [item.to_dict() for item in mismatch.mismatches]
    return details


def _classify_runtime_error(exc: BaseException) -> str:
    chain = list(_exception_chain(exc))
    if any(isinstance(item, CapabilityMismatchError) for item in chain):
        return "capability_mismatch"
    text = " ".join(
        "%s %s" % (type(item).__name__, str(item))
        for item in chain
    ).lower()
    status_codes = [code for item in chain if (code := _exception_status_code(item)) is not None]

    # Missing/invalid credentials are configuration or authentication errors,
    # not generic provider outages.  Check these before transport keywords.
    if any(code in {401, 403} for code in status_codes) or any(
        token in text for token in ("authenticationerror", "unauthorized", "invalid api key", "incorrect api key")
    ):
        return "authentication"
    if re.search(r"(?:api[_ -]?key|credential).{0,80}(?:not set|missing|required|must be set)", text):
        return "configuration"

    if any(
        token in text
        for token in (
            "timeout",
            "timed out",
            "readtimeout",
            "connecttimeout",
            "deadline exceeded",
        )
    ):
        return "timeout"
    if any(code == 429 for code in status_codes) or any(
        token in text for token in ("ratelimit", "rate limit", "too many requests", "quota exceeded")
    ):
        return "rate_limit"
    if any(
        token in text
        for token in (
            "connection error",
            "connection refused",
            "connecterror",
            "network is unreachable",
            "name or service not known",
            "temporary failure in name resolution",
            "nodename nor servname provided",
            "remoteprotocolerror",
            "dns error",
            "ssl error",
            "proxyerror",
        )
    ):
        return "connection"
    if any(code is not None and 500 <= code <= 599 for code in status_codes) or any(
        token in text for token in ("internalservererror", "serviceunavailable", "bad gateway", "gateway timeout")
    ):
        return "provider_unavailable"
    if any(code is not None and 400 <= code <= 499 for code in status_codes) or any(
        token in text for token in ("badrequesterror", "invalid request", "unsupported parameter", "model not found")
    ):
        return "bad_request"
    if "tool" in text and "not found in agent" in text:
        return "tool_unavailable"
    if any(
        token in text
        for token in ("configuration error", "configurationerror", "provider is required", "model is required")
    ):
        return "configuration"
    return "unknown"


def _exception_chain(exc: BaseException) -> Iterator[BaseException]:
    seen: set[int] = set()
    pending: list[BaseException] = [exc]
    while pending:
        current = pending.pop(0)
        if id(current) in seen:
            continue
        seen.add(id(current))
        yield current
        if isinstance(current, BaseExceptionGroup):
            pending.extend(current.exceptions)
        cause = current.__cause__ or current.__context__
        if cause is not None:
            pending.append(cause)


def _exception_status_code(exc: BaseException) -> int | None:
    for value in (
        getattr(exc, "status_code", None),
        getattr(exc, "exception_status_code", None),
        getattr(getattr(exc, "response", None), "status_code", None),
    ):
        try:
            if value is not None:
                return int(value)
        except (TypeError, ValueError):
            continue
    return None


def _configured_provider() -> str:
    try:
        return str(config.get("llm.provider", "openai") or "openai").strip().lower()
    except Exception:
        return "unknown"


def _configured_credential_env(provider: str | None = None) -> str | None:
    provider = provider or _configured_provider()
    try:
        configured = str(config.get("llm.api_key_env", "") or "").strip()
    except Exception:
        configured = ""
    if configured:
        return configured
    return "ANTHROPIC_API_KEY" if provider == "anthropic" else "OPENAI_API_KEY"


class OpenAIAgentsRuntime:
    """OpenAI Agents SDK runtime with durable HITL pause and resume.

    SDK imports are lazy so health checks and database-only tests do not pay the
    model/runtime import cost.  Tests can inject a runner, RunState class and
    agent factory without making network calls.
    """

    approval_mode = "run_state"

    def __init__(
        self,
        *,
        agent_factory: Callable[..., Any] | None = None,
        runner: Any | None = None,
        run_state_class: Any | None = None,
        tool_factory: Callable[..., list[Any]] | None = None,
        skill_registry: Any | None = None,
        skill_registry_provider: Callable[[], Any] | None = None,
        model: Any | None = None,
        permission_service: PermissionService | None = None,
    ):
        self._agent_factory = agent_factory
        self._runner = runner
        self._run_state_class = run_state_class
        self._tool_factory = tool_factory or build_project_tools
        self._skill_registry = skill_registry
        self._skill_registry_provider = skill_registry_provider
        self._model = model
        self._permissions = permission_service or PermissionService()

    def execute(self, request: TurnRequest) -> Iterator[RuntimeEvent]:
        """Execute a request, freezing capabilities when a snapshot is supplied."""

        frozen = self._prepare_frozen_execution(request)
        kwargs: dict[str, Any] = {
            "thread_id": request.thread_id,
            "history": request.history,
            "prompt": request.prompt,
            "approved_tools": request.approved_tools,
            "resume_state": request.resume_state,
            "approval_decisions": request.approval_decisions,
            "cancel_requested": request.cancel_requested,
        }
        if frozen is not None:
            kwargs["_frozen"] = frozen
        # Keep compatibility runtimes' historical call shape unchanged.  The
        # native production runtime receives the durable Tool adapter only
        # when the Harness supplied one.
        if request.tool_runtime is not None:
            kwargs["tool_runtime"] = request.tool_runtime
        return self.stream(**kwargs)

    def _prepare_frozen_execution(self, request: TurnRequest) -> _FrozenExecution | None:
        payload = request.execution_snapshot
        claimed_hash = request.execution_snapshot_hash
        if payload is None and claimed_hash is None:
            return None
        if payload is None or not isinstance(claimed_hash, str) or not claimed_hash:
            raise CapabilityMismatchError(
                [
                    CapabilityMismatch(
                        "snapshot",
                        request.thread_id,
                        "hash_pair",
                        "payload_and_hash",
                        "incomplete",
                    )
                ]
            )
        try:
            snapshot = ExecutionSnapshot.from_payload(payload)
        except SnapshotValidationError as exc:
            raise CapabilityMismatchError(
                [CapabilityMismatch("snapshot", request.thread_id, "payload", "valid", type(exc).__name__)]
            ) from exc
        if snapshot.snapshot_hash != claimed_hash:
            raise CapabilityMismatchError(
                [
                    CapabilityMismatch(
                        "snapshot",
                        request.thread_id,
                        "hash",
                        claimed_hash,
                        snapshot.snapshot_hash,
                    )
                ]
            )

        snapshot_payload = snapshot.to_dict()
        project_record = snapshot_payload.get("project_context")
        project_context = (
            ProjectExecutionContext(
                project_id=str(project_record["project_id"]),
                root_fingerprint=str(project_record["root_fingerprint"]),
                revision_id=str(project_record["revision_id"]),
                revision_hash=str(project_record["revision_hash"]),
                catalog_hash=str(project_record["catalog_hash"]),
                engine=str(project_record["engine"]),
                table_names=tuple(str(name) for name in project_record["table_names"]),
            )
            if isinstance(project_record, dict)
            else None
        )
        tools = tuple(self._tools_for_context(project_context))
        snapshot.verify_tools(tools)
        tool_names = [record["name"] for record in snapshot_payload["tools"]]
        tools_by_name = {tool.name: tool for tool in tools}
        frozen_tools = tuple(tools_by_name[name] for name in tool_names)
        provider = snapshot_payload["provider"]
        loop_limits = snapshot_payload["limits"]["loop"]
        max_turns = loop_limits.get("max_turns")
        if isinstance(max_turns, bool) or not isinstance(max_turns, int) or max_turns <= 0:
            raise CapabilityMismatchError(
                [CapabilityMismatch("snapshot", request.thread_id, "loop.max_turns", "positive_integer", str(max_turns))]
            )
        model_settings = dict(provider["model_settings"])
        return _FrozenExecution(
            registry=snapshot.rebuild_skill_registry(),
            tools=frozen_tools,
            base_instructions=snapshot_payload["base_instructions"]["text"],
            provider=provider["name"],
            model_name=provider["model"],
            sdk_model=_snapshot_sdk_model(provider),
            model_settings=model_settings,
            max_turns=max_turns,
        )

    def _tools_for_context(self, project_context: ProjectExecutionContext | None) -> list[Any]:
        """Build Tools for one frozen Project while preserving legacy factories."""

        factory = self._tool_factory
        try:
            parameters = inspect.signature(factory).parameters.values()
            accepts_context = any(
                parameter.kind
                in {
                    inspect.Parameter.POSITIONAL_ONLY,
                    inspect.Parameter.POSITIONAL_OR_KEYWORD,
                    inspect.Parameter.VAR_POSITIONAL,
                }
                for parameter in parameters
            )
        except (TypeError, ValueError):
            accepts_context = False
        return list(factory(project_context) if accepts_context else factory())

    def stream(
        self,
        *,
        thread_id: str,
        history: list[dict[str, Any]],
        prompt: str,
        approved_tools: set[str],
        resume_state: dict[str, Any] | None = None,
        approval_decisions: ApprovalDecisions | None = None,
        cancel_requested: Callable[[], bool] | None = None,
        _frozen: _FrozenExecution | None = None,
        tool_runtime: ToolRuntime | None = None,
    ) -> Iterator[RuntimeEvent]:
        del thread_id
        started_at = time.perf_counter()
        runner, run_state_class = self._sdk_bindings()
        registry = _frozen.registry if _frozen is not None else self._skills()
        provider_name = _frozen.provider if _frozen is not None else _configured_provider()
        model_name = _frozen.model_name if _frozen is not None else _configured_model_name()
        bound_tools = list(_frozen.tools if _frozen is not None else self._tools_for_context(None))
        available_tool_names = {str(tool.name) for tool in bound_tools}
        run_context = _new_skill_context(registry, available_tools=available_tool_names)
        if resume_state:
            run_context = _context_from_state_json(resume_state) or run_context
        run_context[_AVAILABLE_TOOLS_KEY] = sorted(available_tool_names)
        explicit_activations: list[dict[str, Any]] = []
        if not resume_state:
            for name in _explicit_skill_names(prompt, registry):
                activation = _activate_skill_context(
                    run_context,
                    registry,
                    name,
                    available_tools=available_tool_names,
                )
                if activation.get("activated"):
                    explicit_activations.append(activation)

        agent, tool_policies, tool_names = self._build_agent(
            approved_tools,
            registry,
            project_tools=bound_tools,
            available_tool_names=available_tool_names,
            base_instructions=_frozen.base_instructions if _frozen is not None else BASE_SYSTEM_PROMPT,
            model=_frozen.sdk_model if _frozen is not None else None,
            model_settings=_frozen.model_settings if _frozen is not None else None,
            tool_runtime=tool_runtime,
        )
        loop = asyncio.new_event_loop()
        result = None
        calls: dict[str, dict[str, Any]] = {}
        current_agent_name: str | None = None
        handoff_index = 0
        try:
            asyncio.set_event_loop(loop)
            for activation in explicit_activations:
                yield RuntimeEvent("skill_selected", _skill_event_payload(activation))
            if resume_state:
                state = loop.run_until_complete(run_state_class.from_json(agent, resume_state))
                interruptions = list(state.get_interruptions())
                run_context = _context_from_run_state(state) or run_context
                run_context[_AVAILABLE_TOOLS_KEY] = sorted(available_tool_names)
                self._validate_resume_interruptions(interruptions, run_context, tool_names)
                calls = self._calls_from_interruptions(
                    interruptions,
                    approval_decisions or {},
                    tool_policies,
                )
                self._apply_approval_decisions(state, approval_decisions or {})
                run_input: Any = state
            else:
                run_input = [
                    {"role": item["role"], "content": item["content"]}
                    for item in history
                    if item.get("role") in {"user", "assistant", "system"}
                ]
                run_input.append({"role": "user", "content": prompt})

            async def start_run():
                kwargs: dict[str, Any] = {
                    "max_turns": (
                        _frozen.max_turns
                        if _frozen is not None
                        else int(config.get("agent.max_iterations", 10))
                    ),
                }
                if not resume_state:
                    kwargs["context"] = run_context
                try:
                    from agents import RunConfig

                    kwargs["run_config"] = RunConfig(
                        tracing_disabled=not bool(os.getenv("OPENAI_API_KEY")),
                        tool_not_found_behavior="return_error_to_model",
                    )
                except ImportError:
                    pass
                return runner.run_streamed(agent, run_input, **kwargs)

            result = loop.run_until_complete(start_run())
            sources: list[dict[str, Any]] = []
            stream_iterator = result.stream_events().__aiter__()
            while True:
                try:
                    sdk_event = loop.run_until_complete(
                        _next_sdk_event(stream_iterator, result, cancel_requested)
                    )
                except StopAsyncIteration:
                    break
                except _RunCancelled:
                    return
                for normalized in self._normalize_sdk_event(
                    sdk_event,
                    calls,
                    tool_policies=tool_policies,
                    approved_tools=approved_tools,
                    tool_runtime=tool_runtime,
                ):
                    if normalized.type == "agent_updated":
                        next_agent_name = str(normalized.data.get("agent") or "Agent")
                        if current_agent_name is None:
                            # The SDK always announces the initial/current agent at the
                            # beginning of each invocation, including resumed runs.  It
                            # is identity metadata, not an execution step or handoff.
                            current_agent_name = next_agent_name
                            continue
                        if next_agent_name == current_agent_name:
                            continue
                        handoff_index += 1
                        previous_agent_name = current_agent_name
                        current_agent_name = next_agent_name
                        yield RuntimeEvent(
                            "agent_updated",
                            {
                                "agent": next_agent_name,
                                "from": previous_agent_name,
                                "to": next_agent_name,
                                "handoff": True,
                                "handoff_index": handoff_index,
                            },
                        )
                        continue
                    if normalized.type == "source":
                        sources.append(normalized.data)
                    yield normalized

            run_error = getattr(result, "run_loop_exception", None)
            if run_error:
                raise run_error

            interruptions = list(getattr(result, "interruptions", []) or [])
            if interruptions:
                state = result.to_state()
                items = [self._approval_item(item, tool_policies) for item in interruptions]
                yield RuntimeEvent(
                    "approvals_required",
                    {"items": items, "runtime_state": state.to_json()},
                )
                return

            final_output = getattr(result, "final_output", "")
            run_context = _context_from_result(result) or run_context
            active_names = _active_skill_names(run_context)
            public_calls = {
                call_id: call
                for call_id, call in calls.items()
                if call.get("tool") != _SKILL_ACTIVATION_TOOL
            }
            yield RuntimeEvent(
                "completed",
                {
                    "response": "" if final_output is None else str(final_output),
                    # ``skill`` remains for older clients; durable events and
                    # ``skills`` preserve the full ordered activation sequence.
                    "skill": active_names[-1] if active_names else None,
                    "skills": active_names,
                    "model": model_name,
                    "sources": sources,
                    "trace": _trace_summary(
                        result,
                        public_calls,
                        duration_ms=(time.perf_counter() - started_at) * 1_000,
                    ),
                },
            )
        except Exception as exc:
            failure = runtime_failure_details(exc, provider=provider_name, model=model_name)
            logger.error(
                "OpenAI Agents SDK run failed: category=%s provider=%s model=%s exception=%s",
                failure["category"],
                failure["provider"],
                failure["model"],
                type(exc).__name__,
            )
            yield RuntimeEvent(
                "failed",
                {"runtime": "openai-agents", **failure},
            )
        finally:
            if result is not None and cancel_requested and cancel_requested():
                cancel = getattr(result, "cancel", None)
                if cancel:
                    cancel()
            _close_event_loop(loop)
            asyncio.set_event_loop(None)

    def _sdk_bindings(self) -> tuple[Any, Any]:
        if self._runner is not None and self._run_state_class is not None:
            return self._runner, self._run_state_class
        from agents import RunState, Runner

        return self._runner or Runner, self._run_state_class or RunState

    def _skills(self):
        if self._skill_registry is not None:
            return self._skill_registry
        if self._skill_registry_provider is not None:
            return self._skill_registry_provider()
        from ..skills import default_skill_registry

        return default_skill_registry()

    def _build_agent(
        self,
        approved_tools: set[str],
        registry: Any,
        *,
        project_tools: list[Any] | tuple[Any, ...] | None = None,
        base_instructions: str = BASE_SYSTEM_PROMPT,
        model: Any | None = None,
        model_settings: dict[str, Any] | None = None,
        tool_runtime: ToolRuntime | None = None,
        available_tool_names: set[str] | None = None,
    ):
        if self._agent_factory:
            return (
                self._agent_factory(
                    approved_tools=set(approved_tools),
                    matched_skill=None,
                ),
                {},
                set(),
            )

        from agents import Agent, FunctionTool, ModelSettings

        project_tools = list(self._tools_for_context(None) if project_tools is None else project_tools)
        tool_policies = {tool.name: tool.policy_dict() for tool in project_tools}
        sdk_tools = [self._bridge_tool(tool, approved_tools, tool_runtime=tool_runtime) for tool in project_tools]
        catalog = _skill_catalog(registry)

        async def activate_skill(context: Any, input_json: str) -> str:
            try:
                arguments = json.loads(input_json) if input_json else {}
            except json.JSONDecodeError as exc:
                return json.dumps({"ok": False, "error": "invalid_json", "detail": str(exc)})
            name = str(arguments.get("name") or "").strip()
            runtime_context = _context_mapping(context)
            activation = _activate_skill_context(
                runtime_context,
                registry,
                name,
                available_tools=available_tool_names,
            )
            return json.dumps(activation, ensure_ascii=False, sort_keys=True)

        sdk_tools.append(
            FunctionTool(
                name=_SKILL_ACTIVATION_TOOL,
                description=(
                    "Activate one installed Skill before using its business tools. "
                    "Call this tool alone, then follow the returned Skill instructions."
                ),
                params_json_schema={
                    "type": "object",
                    "properties": {
                        "name": {
                            "type": "string",
                            "description": "Canonical Skill name from the system Skill catalog.",
                        }
                    },
                    "required": ["name"],
                    "additionalProperties": False,
                },
                on_invoke_tool=activate_skill,
                strict_json_schema=False,
                needs_approval=False,
            )
        )

        def instructions(context: Any, _agent: Any) -> str:
            runtime_context = _context_mapping(context)
            available_tools = runtime_context.get(_AVAILABLE_TOOLS_KEY)
            capability_text = (
                format_runtime_capabilities(available_tools)
                if isinstance(available_tools, (list, tuple, set))
                else ""
            )
            return (
                base_instructions
                + format_skill_catalog(runtime_context.get(_SKILL_CATALOG_KEY) or catalog)
                + capability_text
                + format_active_skills(runtime_context.get(_ACTIVE_SKILLS_KEY) or [])
            )

        effective_model_settings = (
            {
                "temperature": float(config.get("llm.temperature", 0)),
                "max_tokens": int(config.get("llm.max_tokens", 4096)),
            }
            if model_settings is None
            else dict(model_settings)
        )

        agent = Agent(
            name="Veyrin",
            instructions=instructions,
            model=model if model is not None else self._model or _configured_sdk_model(),
            model_settings=ModelSettings(**effective_model_settings),
            tools=sdk_tools,
        )
        return agent, tool_policies, {tool.name for tool in project_tools}

    def _bridge_tool(
        self,
        tool: Any,
        approved_tools: set[str],
        *,
        tool_runtime: ToolRuntime | None = None,
    ):
        from agents import FunctionTool

        async def invoke(_context: Any, input_json: str) -> str:
            try:
                arguments = json.loads(input_json) if input_json else {}
            except json.JSONDecodeError as exc:
                return "工具输入 JSON 无效: %s" % exc
            provider_call_id = str(
                getattr(_context, "tool_call_id", None)
                or _value(_context, "tool_call_id")
                or _value(_context, "call_id")
                or ""
            )
            intent: dict[str, Any] | None = None
            intent_id: str | None = None
            effect_started = False
            started_at = time.perf_counter()
            try:
                if tool_runtime is not None:
                    intent = tool_runtime.lookup_intent(
                        tool_name=tool.name,
                        arguments=arguments,
                        tool_call_id=provider_call_id or None,
                    )
                    if intent is None:
                        # Some provider adapters invoke a Tool without a
                        # preceding observable ``tool_called`` event. Reserve
                        # a deterministic fallback identity rather than
                        # executing outside the durable boundary.
                        fallback_call_id = provider_call_id or ("sdk-call-%s" % hashlib.sha256(
                            json.dumps(
                                {"tool": tool.name, "arguments": arguments},
                                ensure_ascii=False,
                                sort_keys=True,
                                default=str,
                            ).encode("utf-8")
                        ).hexdigest()[:24])
                        intent = tool_runtime.prepare_intent(
                            tool_call_id=fallback_call_id,
                            tool_name=tool.name,
                            arguments=arguments,
                            replay_policy=replay_policy_for_tool(tool.policy_dict()),
                            policy=tool.policy_dict(),
                        )
                    intent_id = str(intent.get("id") or "") or None
                    if intent_id:
                        tool_runtime.begin_effect(intent_id)
                        effect_started = True
                execute_task = asyncio.to_thread(tool.execute, **arguments)
                raw_timeout = getattr(tool, "timeout_seconds", None)
                if raw_timeout is None:
                    try:
                        raw_timeout = tool.policy_dict().get("timeout_seconds")
                    except Exception:
                        raw_timeout = None
                try:
                    timeout_seconds = float(raw_timeout) if raw_timeout is not None else None
                except (TypeError, ValueError):
                    timeout_seconds = None
                if timeout_seconds is not None and timeout_seconds > 0:
                    try:
                        result = await asyncio.wait_for(execute_task, timeout=timeout_seconds)
                    except asyncio.TimeoutError as exc:
                        raise TimeoutError("工具执行超过 %.2f 秒" % timeout_seconds) from exc
                else:
                    result = await execute_task
                normalized = normalize_tool_outcome(result, started_at=started_at)
                if normalized.success and tool_output_is_error(normalized.output):
                    normalized = normalize_tool_outcome(
                        {
                            "success": False,
                            "output": normalized.output,
                            "error": normalized.output,
                            "error_category": "tool_error",
                            "effect_status": ToolEffectStatus.FAILED.value,
                            "duration_ms": normalized.duration_ms,
                        }
                    )
            except Exception as exc:
                logger.exception("Tool %s failed", tool.name)
                policy = tool.policy_dict()
                normalized = outcome_from_exception(
                    exc,
                    started_at=started_at,
                    effect_status=effect_status_for_exception(
                        effect_started=effect_started,
                        policy=policy,
                    ),
                    error_category="timeout" if isinstance(exc, TimeoutError) else "tool_error",
                )
            if tool_runtime is not None and intent_id:
                try:
                    settled = tool_runtime.settle(intent_id, normalized)
                except Exception as settlement_error:
                    # A local Tool result is not safe to expose as successful
                    # until the Harness has durably settled it.  Fail closed
                    # and leave an explicit reconciliation boundary instead of
                    # allowing the model to continue after a persistence loss.
                    logger.exception("Could not settle Tool intent %s", intent_id)
                    try:
                        tool_runtime.mark_effect_unknown(
                            intent_id,
                            reason="settlement_persistence_failed",
                        )
                    except Exception:
                        logger.exception("Could not mark Tool intent %s as effect_unknown", intent_id)
                    raise RuntimeError("Tool outcome could not be durably settled") from settlement_error
                if (
                    normalized.effect_status == ToolEffectStatus.UNKNOWN.value
                    or settled.get("state") == "effect_unknown"
                ):
                    raise RuntimeError("Tool effect status is unknown; reconciliation is required")
            if normalized.success:
                return normalized.output
            return "工具执行错误: %s" % (normalized.error or normalized.output or "unknown error")

        permission = self._permissions.evaluate(tool.policy, approved=tool.name in approved_tools)

        def is_enabled(context: Any, _agent: Any) -> bool:
            runtime_context = _context_mapping(context)
            # Direct SDK unit tests and compatibility callers may not supply
            # the Harness Skill context. Production runs always do.
            if runtime_context.get("skill_protocol_version") != _SKILL_PROTOCOL_VERSION:
                return True
            allowed = _active_tool_names(runtime_context)
            return allowed is None or tool.name in allowed

        return FunctionTool(
            name=tool.name,
            description=tool.description,
            params_json_schema=tool.parameters,
            on_invoke_tool=invoke,
            strict_json_schema=False,
            is_enabled=is_enabled,
            needs_approval=permission.decision == "ask",
        )

    def _validate_resume_interruptions(
        self,
        interruptions: list[Any],
        runtime_context: dict[str, Any],
        tool_names: set[str],
    ) -> None:
        if not tool_names:
            return
        allowed = _active_tool_names(runtime_context)
        invalid: list[str] = []
        for interruption in interruptions:
            raw_item = getattr(interruption, "raw_item", {})
            name = str(getattr(interruption, "name", None) or _value(raw_item, "name") or "unknown")
            if name not in tool_names or (allowed is not None and name not in allowed):
                invalid.append(name)
        catalog_names = {
            str(item.get("name"))
            for item in runtime_context.get(_SKILL_CATALOG_KEY) or []
            if isinstance(item, dict) and item.get("name")
        }
        active_names = {
            str(item.get("name"))
            for item in runtime_context.get(_ACTIVE_SKILLS_KEY) or []
            if isinstance(item, dict) and item.get("name")
        }
        if not active_names.issubset(catalog_names):
            invalid.extend(sorted(active_names - catalog_names))
        if invalid:
            raise RuntimeError(
                "Cannot safely resume approvals because Tool availability changed: %s"
                % ", ".join(sorted(set(invalid)))
            )

    def _apply_approval_decisions(self, state: Any, decisions: ApprovalDecisions) -> None:
        missing: list[str] = []
        for interruption in state.get_interruptions():
            call_id = _approval_call_id(interruption)
            decision = decisions.get(call_id)
            if decision is None:
                missing.append(call_id)
                continue
            if isinstance(decision, str):
                status = decision
                remember = False
                note = None
            else:
                status = str(decision.get("status") or "")
                remember = bool(decision.get("remember"))
                note = decision.get("note")
            if status == "approved":
                state.approve(interruption, always_approve=remember)
            elif status == "rejected":
                state.reject(
                    interruption,
                    always_reject=remember,
                    rejection_message=str(note) if note else None,
                )
            else:
                missing.append(call_id)
        if missing:
            raise RuntimeError("Missing decisions for tool approvals: %s" % ", ".join(missing))

    def _calls_from_interruptions(
        self,
        interruptions: list[Any],
        decisions: ApprovalDecisions,
        tool_policies: dict[str, dict[str, Any]],
    ) -> dict[str, dict[str, Any]]:
        calls: dict[str, dict[str, Any]] = {}
        for interruption in interruptions:
            approval = self._approval_item(interruption, tool_policies)
            call_id = approval["tool_call_id"]
            policy = dict(approval.get("policy") or {})
            decision = decisions.get(call_id)
            status = _decision_status(decision) if decision is not None else "pending"
            policy.update(
                {
                    "permission_enforced": True,
                    "permission_allowed": status == "approved",
                    "permission_reason": "user_%s" % status,
                }
            )
            calls[call_id] = {
                "id": call_id,
                "tool_call_id": call_id,
                "name": approval["tool"],
                "tool": approval["tool"],
                "input": approval.get("input") or {},
                "status": "running" if status == "approved" else status,
                "policy": policy,
                "started_at": _utc_timestamp(),
                "_started_perf": time.perf_counter(),
            }
        return calls

    def _normalize_sdk_event(
        self,
        sdk_event: Any,
        calls: dict[str, dict[str, Any]],
        *,
        tool_policies: dict[str, dict[str, Any]],
        approved_tools: set[str],
        tool_runtime: ToolRuntime | None = None,
    ) -> list[RuntimeEvent]:
        event_type = getattr(sdk_event, "type", "")
        if event_type == "raw_response_event":
            data = getattr(sdk_event, "data", None)
            raw_type = _value(data, "type")
            if raw_type in {"response.output_text.delta", "response.refusal.delta"}:
                delta = _value(data, "delta") or ""
                return [RuntimeEvent("output_text_delta", {"delta": str(delta)})]
            return []

        if event_type == "agent_updated_stream_event":
            agent = getattr(sdk_event, "new_agent", None)
            return [RuntimeEvent("agent_updated", {"agent": getattr(agent, "name", "Agent")})]

        if event_type != "run_item_stream_event":
            return []
        name = getattr(sdk_event, "name", "")
        item = getattr(sdk_event, "item", None)
        if name == "tool_called":
            tool_call = self._tool_started(
                item,
                tool_policies=tool_policies,
                approved_tools=approved_tools,
            )
            calls[tool_call["tool_call_id"]] = {
                **tool_call,
                "_started_perf": time.perf_counter(),
            }
            if tool_call["tool"] == _SKILL_ACTIVATION_TOOL:
                return []
            if tool_runtime is not None:
                tool_runtime.prepare_intent(
                    tool_call_id=str(tool_call["tool_call_id"]),
                    tool_name=str(tool_call["tool"]),
                    arguments=tool_call.get("input") or {},
                    replay_policy=replay_policy_for_tool(tool_call.get("policy") or {}),
                    policy=tool_call.get("policy") or {},
                    event_payload=tool_call,
                )
            return [RuntimeEvent("tool_started", tool_call)]
        if name == "tool_output":
            completed = self._tool_completed(item, calls)
            calls[completed["tool_call_id"]] = completed
            if completed["tool"] == _SKILL_ACTIVATION_TOOL:
                activation = _activation_from_output(completed.get("output"))
                if not activation or not activation.get("activated"):
                    return []
                return [RuntimeEvent("skill_selected", _skill_event_payload(activation))]
            events = [RuntimeEvent("tool_completed", completed)]
            events.extend(RuntimeEvent("source", source) for source in _sources_from_tool_call(completed))
            artifact = _artifact_from_tool_call(completed)
            if artifact:
                events.append(RuntimeEvent("artifact", artifact))
            return events
        if name == "reasoning_item_created":
            return [RuntimeEvent("run_step", {"label": "模型推理", "status": "completed"})]
        return []

    def _tool_started(
        self,
        item: Any,
        *,
        tool_policies: dict[str, dict[str, Any]] | None = None,
        approved_tools: set[str] | None = None,
    ) -> dict[str, Any]:
        raw_item = getattr(item, "raw_item", {})
        call_id = str(getattr(item, "call_id", None) or _value(raw_item, "call_id") or _value(raw_item, "id"))
        tool_name = str(getattr(item, "tool_name", None) or _value(raw_item, "name") or "unknown")
        arguments = _value(raw_item, "arguments") or _value(raw_item, "input") or {}
        if isinstance(arguments, str):
            try:
                arguments = json.loads(arguments)
            except json.JSONDecodeError:
                arguments = {"raw": arguments}
        policies = tool_policies if tool_policies is not None else getattr(self, "_tool_policies", {})
        approvals = approved_tools if approved_tools is not None else getattr(self, "_approved_tools", set())
        policy = dict(policies.get(tool_name, {}))
        preapproved = tool_name in approvals
        permission = self._permissions.evaluate(policy, approved=preapproved)
        policy.update(
            {
                "permission_enforced": True,
                "permission_allowed": permission.allowed,
                "permission_reason": "preapproved" if preapproved else permission.reason,
                "approved": preapproved,
            }
        )
        return {
            "id": call_id,
            "tool_call_id": call_id,
            "name": tool_name,
            "tool": tool_name,
            "input": arguments if isinstance(arguments, dict) else {"value": arguments},
            "status": "running",
            "policy": policy,
            "started_at": _utc_timestamp(),
        }

    def _tool_completed(self, item: Any, calls: dict[str, dict[str, Any]]) -> dict[str, Any]:
        raw_item = getattr(item, "raw_item", {})
        call_id = str(getattr(item, "call_id", None) or _value(raw_item, "call_id") or _value(raw_item, "id"))
        started = calls.get(call_id, {})
        public_started = {key: value for key, value in started.items() if not key.startswith("_")}
        output = getattr(item, "output", None)
        output_text = "" if output is None else str(output)
        success = not tool_output_is_error(output_text)
        return {
            **public_started,
            "id": call_id,
            "tool_call_id": call_id,
            "name": started.get("name", "unknown"),
            "tool": started.get("tool", "unknown"),
            "output": output_text,
            "status": "completed" if success else "failed",
            "success": success,
            "duration_ms": round(
                (time.perf_counter() - float(started.get("_started_perf", time.perf_counter()))) * 1_000,
                2,
            ),
            "completed_at": _utc_timestamp(),
        }

    def _approval_item(
        self,
        item: Any,
        tool_policies: dict[str, dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        raw_item = getattr(item, "raw_item", {})
        call_id = _approval_call_id(item)
        tool_name = str(getattr(item, "name", None) or _value(raw_item, "name") or "unknown")
        arguments = _value(raw_item, "arguments") or _value(raw_item, "input") or {}
        if isinstance(arguments, str):
            try:
                arguments = json.loads(arguments)
            except json.JSONDecodeError:
                arguments = {"raw": arguments}
        policies = tool_policies if tool_policies is not None else getattr(self, "_tool_policies", {})
        policy = dict(policies.get(tool_name, {}))
        policy.update({"permission_enforced": True, "permission_allowed": False})
        return {
            "tool_call_id": call_id,
            "tool": tool_name,
            "tool_name": tool_name,
            "input": arguments if isinstance(arguments, dict) else {"value": arguments},
            "reason": policy.get("description") or "该工具需要用户确认后才能执行。",
            "risk_level": policy.get("risk_level", "high"),
            "policy": policy,
        }


class _RunCancelled(Exception):
    pass


async def _next_sdk_event(iterator: Any, result: Any, cancel_requested: Callable[[], bool] | None):
    next_task = asyncio.create_task(anext(iterator))
    while True:
        done, _pending = await asyncio.wait({next_task}, timeout=0.1)
        if done:
            return next_task.result()
        if cancel_requested and cancel_requested():
            cancel = getattr(result, "cancel", None)
            if cancel:
                cancel()
            next_task.cancel()
            await asyncio.gather(next_task, return_exceptions=True)
            raise _RunCancelled


def _close_event_loop(loop: asyncio.AbstractEventLoop) -> None:
    if loop.is_closed():
        return
    pending = asyncio.all_tasks(loop)
    for task in pending:
        task.cancel()
    if pending:
        loop.run_until_complete(asyncio.gather(*pending, return_exceptions=True))
    loop.close()


def _configured_sdk_model() -> Any:
    provider = str(config.get("llm.provider", "openai")).lower()
    model_name = _configured_model_name()
    base_url = str(config.get("llm.base_url", "") or "") or None
    api_key_env = str(config.get("llm.api_key_env", "") or "")
    return _sdk_model_for_provider(
        provider,
        model_name,
        base_url=base_url,
        credential_reference=api_key_env or None,
    )


def _snapshot_sdk_model(provider_record: dict[str, Any]) -> Any:
    provider = str(provider_record["name"]).lower()
    model_name = str(provider_record["model"])
    configuration = provider_record.get("configuration") or {}
    base_url = str(configuration.get("base_url") or "") or None
    credential_reference = str(
        provider_record.get("credential_reference")
        or configuration.get("api_key_env")
        or ""
    ) or None
    return _sdk_model_for_provider(
        provider,
        model_name,
        base_url=base_url,
        credential_reference=credential_reference,
    )


def _sdk_model_for_provider(
    provider: str,
    model_name: str,
    *,
    base_url: str | None,
    credential_reference: str | None,
) -> Any:
    if provider == "openai" and not base_url and not credential_reference:
        return model_name

    from agents.extensions.models.litellm_model import LitellmModel

    if "/" not in model_name:
        prefix = "anthropic" if provider == "anthropic" else "openai"
        model_name = "%s/%s" % (prefix, model_name)
    default_key_env = "ANTHROPIC_API_KEY" if provider == "anthropic" else "OPENAI_API_KEY"
    api_key = os.getenv(credential_reference or default_key_env)
    if not api_key and base_url and _is_local_model_endpoint(base_url):
        # The OpenAI client requires a non-empty key even when a local
        # OpenAI-compatible endpoint (for example Ollama) does not authenticate.
        api_key = "local-runtime"
    return LitellmModel(model=model_name, base_url=base_url, api_key=api_key)


def _is_local_model_endpoint(base_url: str) -> bool:
    try:
        return (urlparse(base_url).hostname or "").lower() in {"localhost", "127.0.0.1", "::1"}
    except ValueError:
        return False


def _configured_model_name() -> str:
    return str(config.get("llm.model", "gpt-5-mini"))


def _skill_catalog(registry: Any) -> list[dict[str, str]]:
    return [
        {"name": skill.name, "description": skill.description}
        for skill in registry.list_skills()
    ]


def _new_skill_context(
    registry: Any,
    *,
    available_tools: set[str] | None = None,
) -> dict[str, Any]:
    context = {
        "skill_protocol_version": _SKILL_PROTOCOL_VERSION,
        _SKILL_CATALOG_KEY: _skill_catalog(registry),
        _ACTIVE_SKILLS_KEY: [],
    }
    if available_tools is not None:
        context[_AVAILABLE_TOOLS_KEY] = sorted(available_tools)
    return context


def _context_mapping(value: Any) -> dict[str, Any]:
    context = getattr(value, "context", value)
    return context if isinstance(context, dict) else {}


def _context_from_state_json(state_json: dict[str, Any]) -> dict[str, Any] | None:
    context_entry = state_json.get("context")
    if not isinstance(context_entry, dict):
        return None
    serialized = context_entry.get("context")
    return dict(serialized) if isinstance(serialized, dict) else None


def _context_from_run_state(state: Any) -> dict[str, Any] | None:
    return _context_mapping(getattr(state, "_context", None)) or None


def _context_from_result(result: Any) -> dict[str, Any] | None:
    return _context_mapping(getattr(result, "context_wrapper", None)) or None


_EXPLICIT_SKILL_PATTERN = re.compile(r"(?<![\w-])\$([a-z0-9]+(?:-[a-z0-9]+)*)\b", re.IGNORECASE)


def _explicit_skill_names(prompt: str, registry: Any) -> list[str]:
    names: list[str] = []
    seen: set[str] = set()
    for match in _EXPLICIT_SKILL_PATTERN.finditer(prompt):
        skill = registry.get(match.group(1))
        if skill is None or skill.name in seen:
            continue
        names.append(skill.name)
        seen.add(skill.name)
    return names


def _activate_skill_context(
    runtime_context: dict[str, Any],
    registry: Any,
    name: str,
    *,
    available_tools: set[str] | None = None,
) -> dict[str, Any]:
    skill = registry.get(name)
    if skill is None:
        return {
            "ok": False,
            "activated": False,
            "error": "unknown_skill",
            "name": name,
        }

    if available_tools is None:
        context_tools = runtime_context.get(_AVAILABLE_TOOLS_KEY)
        if isinstance(context_tools, (list, tuple, set)):
            available_tools = {str(tool_name) for tool_name in context_tools}
    required_tools = _skill_required_tools(skill)
    missing_tools = sorted(required_tools - available_tools) if available_tools is not None else []
    if missing_tools:
        project_required = skill.requires_project or bool(required_tools & _PROJECT_DATA_TOOLS)
        return {
            "ok": False,
            "activated": False,
            "error": "project_required" if project_required else "missing_required_tools",
            "name": skill.name,
            "required_tools": sorted(required_tools),
            "missing_tools": missing_tools,
            "message": "当前对话没有打开可查询的数据项目；请先在左侧“项目”打开数据文件夹。",
        }

    active = runtime_context.setdefault(_ACTIVE_SKILLS_KEY, [])
    if not isinstance(active, list):
        active = []
        runtime_context[_ACTIVE_SKILLS_KEY] = active
    for snapshot in active:
        if isinstance(snapshot, dict) and snapshot.get("name") == skill.name:
            return {
                "ok": True,
                "activated": False,
                "already_active": True,
                "skill": snapshot,
            }

    effective_allowed_tools = tuple(
        tool_name
        for tool_name in skill.allowed_tools
        if available_tools is None or tool_name in available_tools
    )
    content_hash = hashlib.sha256(
        json.dumps(
            {
                "name": skill.name,
                "description": skill.description,
                "instructions": skill.instructions,
                "allowed_tools": list(effective_allowed_tools),
            },
            ensure_ascii=False,
            sort_keys=True,
        ).encode("utf-8")
    ).hexdigest()
    snapshot = {
        "name": skill.name,
        "runtime_name": skill.runtime_name,
        "description": skill.description,
        "instructions": skill.instructions,
        "allowed_tools": list(effective_allowed_tools),
        "content_hash": content_hash,
        "plugin": skill.plugin_name,
    }
    active.append(snapshot)
    return {"ok": True, "activated": True, "skill": snapshot}


def _skill_required_tools(skill: Any) -> set[str]:
    required = {
        str(tool_name)
        for tool_name in getattr(skill, "required_tools", ())
        if isinstance(tool_name, str) and tool_name
    }
    if required:
        return required
    # Existing frozen snapshots predate ``runtime.required_tools``. Their
    # allowed-tool declaration is enough to infer the project dependency.
    declared = {
        str(tool_name)
        for tool_name in getattr(skill, "allowed_tools", ())
        if isinstance(tool_name, str)
    }
    return declared & _PROJECT_DATA_TOOLS


def _activation_from_output(output: Any) -> dict[str, Any] | None:
    if isinstance(output, dict):
        return output
    try:
        value = json.loads(str(output))
    except (json.JSONDecodeError, TypeError, ValueError):
        return None
    return value if isinstance(value, dict) else None


def _skill_event_payload(activation: dict[str, Any]) -> dict[str, Any]:
    snapshot = activation.get("skill")
    if not isinstance(snapshot, dict):
        snapshot = activation
    name = str(snapshot.get("name") or "")
    runtime_name = str(snapshot.get("runtime_name") or name)
    return {
        "name": runtime_name,
        "skill": runtime_name,
        "canonical_name": name,
        "plugin": snapshot.get("plugin"),
        "content_hash": snapshot.get("content_hash"),
    }


def _active_skill_names(runtime_context: dict[str, Any]) -> list[str]:
    names: list[str] = []
    for skill in runtime_context.get(_ACTIVE_SKILLS_KEY) or []:
        if not isinstance(skill, dict):
            continue
        name = str(skill.get("runtime_name") or skill.get("name") or "").strip()
        if name and name not in names:
            names.append(name)
    return names


def _active_tool_names(runtime_context: dict[str, Any]) -> set[str] | None:
    active = runtime_context.get(_ACTIVE_SKILLS_KEY) or []
    if not active:
        return None
    allowed = {
        str(tool_name)
        for skill in active
        if isinstance(skill, dict)
        for tool_name in skill.get("allowed_tools") or []
    }
    available_tools = runtime_context.get(_AVAILABLE_TOOLS_KEY)
    if isinstance(available_tools, (list, tuple, set)):
        return allowed & {str(tool_name) for tool_name in available_tools}
    return allowed


def _trace_summary(
    result: Any,
    calls: dict[str, dict[str, Any]],
    *,
    duration_ms: float,
) -> dict[str, Any]:
    usage = getattr(getattr(result, "context_wrapper", None), "usage", None)
    trace = getattr(result, "trace", None)
    trace_id = getattr(trace, "trace_id", None) or getattr(trace, "id", None) or "trace_unavailable"
    tool_calls = list(calls.values())
    return {
        "trace_id": str(trace_id),
        "summary": {
            "total_duration_ms": round(duration_ms, 2),
            "llm_calls": int(getattr(usage, "requests", 0) or 0),
            "tool_calls": len(tool_calls),
            "tool_errors": sum(1 for call in tool_calls if call.get("success") is False),
            "tokens": {
                "input_tokens": int(getattr(usage, "input_tokens", 0) or 0),
                "output_tokens": int(getattr(usage, "output_tokens", 0) or 0),
                "total_tokens": int(getattr(usage, "total_tokens", 0) or 0),
            },
        },
        "spans": [
            {
                "span_id": "tool_%s" % call_id,
                "parent_id": None,
                "type": "tool",
                "name": call.get("name", "unknown"),
                "status": _tool_span_status(call),
                "duration_ms": call.get("duration_ms", 0),
                "metadata": {
                    "tool_call_id": call_id,
                    "policy": call.get("policy") or {},
                },
            }
            for call_id, call in calls.items()
        ],
    }


def _tool_span_status(call: dict[str, Any]) -> str:
    if call.get("success") is False:
        return "failed"
    status = str(call.get("status") or "")
    if status in {"cancelled", "rejected", "waiting_approval"}:
        return status
    if call.get("success") is True or status == "completed":
        return "completed"
    return status or "unknown"


_SOURCE_LINE_PATTERN = re.compile(
    r"source=(?P<source>\S+)\s+chunk_id=(?P<chunk>\S+)\s+score=(?P<score>[0-9.]+)\s+citation=(?P<citation>\S+)"
)

def _sources_from_tool_call(tool_call: dict[str, Any]) -> list[dict[str, Any]]:
    if tool_call.get("tool") != "rag_search" or not tool_call.get("success"):
        return []
    output = str(tool_call.get("output") or "")
    sources = []
    for index, match in enumerate(_SOURCE_LINE_PATTERN.finditer(output)):
        sources.append(
            {
                "id": "%s:%s" % (match.group("source"), match.group("chunk")),
                "title": match.group("source"),
                "citation": match.group("citation"),
                "chunk_id": match.group("chunk"),
                "score": float(match.group("score")),
                "excerpt": _source_excerpt(output, match.end()),
                "index": index,
            }
        )
    return sources


def _source_excerpt(output: str, start: int) -> str:
    remainder = output[start:].lstrip(" \n")
    if not remainder:
        return ""
    return remainder.split("\n---\n", 1)[0].strip()[:800]


def _approval_call_id(item: Any) -> str:
    raw_item = getattr(item, "raw_item", {})
    value = _value(raw_item, "call_id") or _value(raw_item, "id")
    if value:
        return str(value)
    name = getattr(item, "name", None) or _value(raw_item, "name") or "tool"
    raw = json.dumps(_jsonable(raw_item), sort_keys=True, default=str)
    return "call_" + hashlib.sha256((str(name) + raw).encode("utf-8")).hexdigest()[:16]


def _value(value: Any, key: str) -> Any:
    if isinstance(value, dict):
        return value.get(key)
    return getattr(value, key, None)


def _jsonable(value: Any) -> Any:
    if isinstance(value, dict):
        return value
    model_dump = getattr(value, "model_dump", None)
    if model_dump:
        return model_dump(exclude_none=True)
    return str(value)


def _decision_status(value: dict[str, Any] | str) -> str:
    return value if isinstance(value, str) else str(value.get("status") or "")


def _utc_timestamp() -> str:
    from datetime import datetime, timezone

    return datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


_PATH_PATTERN = re.compile(r"(?:图表已生成|已保存到|saved to)\s*[:：]?\s*([^\n]+)", re.IGNORECASE)


def _artifact_from_tool_call(tool_call: dict[str, Any]) -> dict[str, Any] | None:
    if tool_call.get("tool") != "create_chart" or not tool_call.get("success"):
        return None
    output = str(tool_call.get("output") or "")
    match = _PATH_PATTERN.search(output)
    if not match:
        return None
    path = match.group(1).strip().strip("`'")
    return {
        "kind": "chart",
        "name": Path(path).name,
        "path": path,
        "metadata": {"tool": "create_chart"},
    }
