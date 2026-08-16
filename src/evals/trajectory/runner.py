"""Trajectory evaluation over the production ``AgentRuntime`` interface."""

from __future__ import annotations

import time
import uuid
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional

import yaml

from src.agent.runtime import AgentRuntime, OpenAIAgentsRuntime, RuntimeEvent

from .models import TrajectoryCase, TrajectoryExpectation, TrajectoryLimits, TrajectoryResult
from .validators import validate_result


PROJECT_ROOT = Path(__file__).resolve().parents[3]
DEFAULT_CASES_PATH = PROJECT_ROOT / "data" / "trajectory_eval_cases.yaml"


class ScriptedRuntime:
    """Deterministic ``AgentRuntime`` used by offline trajectory evaluations.

    It emits the same project-owned ``RuntimeEvent`` shapes as the production
    runtime without constructing a second Agent or model-tool loop.
    """

    def __init__(self, script: Optional[Dict[str, Any]] = None):
        self.script = script or {}

    def stream(
        self,
        *,
        thread_id: str,
        history: list[dict[str, Any]],
        prompt: str,
        approved_tools: set[str],
        resume_state: dict[str, Any] | None = None,
        approval_decisions: dict[str, dict[str, Any] | str] | None = None,
        cancel_requested=None,
    ) -> Iterator[RuntimeEvent]:
        del history, prompt, approved_tools, resume_state, approval_decisions
        tool_calls = list(self.script.get("tool_calls", []))
        tool_outputs = dict(self.script.get("tool_outputs", {}))
        trace_events: list[dict[str, Any]] = []
        tool_errors = 0

        for index, raw_call in enumerate(tool_calls, 1):
            if cancel_requested and cancel_requested():
                return
            tool_name = str(raw_call.get("name") or "")
            call_id = str(raw_call.get("id") or "call_%d" % index)
            arguments = raw_call.get("input") or {}
            started = {
                "id": call_id,
                "tool_call_id": call_id,
                "name": tool_name,
                "tool": tool_name,
                "input": arguments,
                "status": "running",
                "started_at": _utc_timestamp(),
            }
            yield RuntimeEvent("tool_started", started)

            output = str(tool_outputs.get(tool_name, "Scripted output from %s." % tool_name))
            success = bool(raw_call.get("success", True))
            if not success:
                tool_errors += 1
            completed = {
                **started,
                "output": output,
                "success": success,
                "status": "completed" if success else "failed",
                "duration_ms": float(raw_call.get("duration_ms", 0)),
                "completed_at": _utc_timestamp(),
            }
            yield RuntimeEvent("tool_completed", completed)
            trace_events.append(
                {
                    "type": "tool",
                    "name": tool_name,
                    "output_preview": output[:500],
                    "success": success,
                }
            )

            artifact = _chart_artifact(completed)
            if artifact:
                yield RuntimeEvent("artifact", artifact)

        for source in self.script.get("sources", []):
            yield RuntimeEvent("source", dict(source))

        if cancel_requested and cancel_requested():
            return
        response = str(self.script.get("final_response") or "Scripted trajectory response.")
        trace = {
            "trace_id": "trace_%s" % thread_id,
            "summary": {
                "llm_calls": 2 if tool_calls else 1,
                "tool_calls": len(tool_calls),
                "tool_errors": tool_errors,
                "tokens": {
                    "input_tokens": 1,
                    "output_tokens": 1,
                    "total_tokens": 2,
                },
            },
            "events": trace_events,
            "spans": [],
        }
        yield RuntimeEvent(
            "completed",
            {
                "response": response,
                "skill": self.script.get("skill"),
                "model": "scripted-runtime",
                "sources": list(self.script.get("sources", [])),
                "trace": trace,
            },
        )


def _parse_expectations(raw: Dict[str, Any]) -> TrajectoryExpectation:
    raw = raw or {}
    return TrajectoryExpectation(
        tools=list(raw.get("tools", [])),
        ordered_tools=list(raw.get("ordered_tools", raw.get("tools", []))),
        forbidden_tools=list(raw.get("forbidden_tools", [])),
        keywords=list(raw.get("keywords", [])),
        sources=list(raw.get("sources", [])),
        skill=raw.get("skill"),
        artifacts=list(raw.get("artifacts", [])),
    )


def _parse_limits(raw: Dict[str, Any]) -> TrajectoryLimits:
    raw = raw or {}
    max_tool_calls = raw.get("max_tool_calls")
    timeout_ms = raw.get("timeout_ms")
    return TrajectoryLimits(
        max_iterations=int(raw.get("max_iterations", 3)),
        min_tool_calls=int(raw.get("min_tool_calls", 0)),
        max_tool_calls=int(max_tool_calls) if max_tool_calls is not None else None,
        timeout_ms=float(timeout_ms) if timeout_ms is not None else None,
    )


def _parse_case(raw: Dict[str, Any]) -> TrajectoryCase:
    return TrajectoryCase(
        name=raw.get("name", ""),
        query=raw.get("query", ""),
        category=raw.get("category", "general"),
        mode=raw.get("mode", "scripted"),
        description=raw.get("description", ""),
        goal=raw.get("goal", raw.get("description", "")),
        success_criteria=list(raw.get("success_criteria", [])),
        limits=_parse_limits(raw.get("limits")),
        expectations=_parse_expectations(raw.get("expect")),
    )


def _case_for_mode(case: TrajectoryCase, raw: Dict[str, Any], live: bool) -> TrajectoryCase:
    if not live:
        return case

    return TrajectoryCase(
        name=case.name,
        query=raw.get("live_query", case.query),
        category=case.category,
        mode="live",
        description=case.description,
        goal=case.goal,
        success_criteria=case.success_criteria,
        limits=_parse_limits(raw.get("live_limits", raw.get("limits"))),
        expectations=_parse_expectations(raw.get("live_expect", raw.get("expect"))),
    )


def load_cases(path: Optional[str] = None) -> List[Dict[str, Any]]:
    cases_path = Path(path) if path else DEFAULT_CASES_PATH
    with open(cases_path, "r", encoding="utf-8") as file:
        data = yaml.safe_load(file) or {}
    return data.get("cases", [])


def collect_runtime_result(
    runtime: AgentRuntime,
    *,
    run_id: str,
    prompt: str,
    timeout_ms: Optional[float] = None,
) -> Dict[str, Any]:
    """Execute one Runtime turn and collect only observable, normalized facts."""

    started = time.perf_counter()
    deadline = started + timeout_ms / 1_000 if timeout_ms is not None else None
    deltas: list[str] = []
    tool_calls: dict[str, dict[str, Any]] = {}
    tool_order: list[str] = []
    artifacts: list[dict[str, Any]] = []
    sources: list[dict[str, Any]] = []
    skill: Optional[str] = None
    completed: Optional[dict[str, Any]] = None
    failure: Optional[str] = None
    waiting_for_permission = False

    def cancel_requested() -> bool:
        return deadline is not None and time.perf_counter() > deadline

    for event in runtime.stream(
        thread_id=run_id,
        history=[],
        prompt=prompt,
        approved_tools=set(),
        resume_state=None,
        approval_decisions=None,
        cancel_requested=cancel_requested,
    ):
        if event.type == "output_text_delta":
            deltas.append(str(event.data.get("delta") or ""))
        elif event.type == "skill_selected":
            skill = str(event.data.get("name") or event.data.get("skill") or "") or None
        elif event.type == "tool_started":
            call_id = str(event.data.get("tool_call_id") or event.data.get("id") or len(tool_order) + 1)
            if call_id not in tool_calls:
                tool_order.append(call_id)
            tool_calls[call_id] = dict(event.data)
        elif event.type == "tool_completed":
            call_id = str(event.data.get("tool_call_id") or event.data.get("id") or len(tool_order) + 1)
            if call_id not in tool_calls:
                tool_order.append(call_id)
            tool_calls[call_id] = {**tool_calls.get(call_id, {}), **event.data}
        elif event.type == "artifact":
            artifacts.append(_normalize_artifact(event.data))
        elif event.type == "source":
            sources.append(dict(event.data))
        elif event.type == "approvals_required":
            waiting_for_permission = True
        elif event.type == "completed":
            completed = dict(event.data)
        elif event.type == "failed":
            failure = str(event.data.get("message") or "Agent runtime failed")

    if failure:
        raise RuntimeError(failure)
    if waiting_for_permission:
        raise RuntimeError("Live evaluation paused for a permission decision")
    if completed is None:
        if cancel_requested():
            raise TimeoutError("Agent runtime exceeded the evaluation timeout")
        raise RuntimeError("Agent runtime ended without a completed event")

    ordered_calls = [tool_calls[call_id] for call_id in tool_order]
    artifacts = _deduplicate_artifacts(artifacts + _extract_artifacts(ordered_calls))
    completed_sources = completed.get("sources") or []
    sources.extend(dict(source) for source in completed_sources if isinstance(source, dict))
    trace = dict(completed.get("trace") or {})
    if sources:
        trace["sources"] = sources
    return {
        "response": str(completed.get("response") or "".join(deltas)),
        "tool_calls": ordered_calls,
        "artifacts": artifacts,
        "skill": completed.get("skill") or skill,
        "trace": trace,
    }


class TrajectoryEvalRunner:
    """Run scripted or live cases through one ``AgentRuntime`` interface."""

    def __init__(self, live_runtime: Optional[AgentRuntime] = None):
        self.live_runtime = live_runtime

    def validate_cases(self, raw_cases: List[Dict[str, Any]]) -> Dict[str, Any]:
        details = []
        passed = 0
        for raw in raw_cases:
            missing = [key for key in ("name", "query") if not raw.get(key)]
            expect = raw.get("expect", {})
            limits = raw.get("limits", {})
            ok = (
                not missing
                and isinstance(expect.get("tools", []), list)
                and isinstance(expect.get("ordered_tools", []), list)
                and isinstance(expect.get("forbidden_tools", []), list)
                and isinstance(expect.get("keywords", []), list)
                and isinstance(expect.get("sources", []), list)
                and isinstance(raw.get("success_criteria", []), list)
                and isinstance(limits.get("max_iterations", 1), int)
                and isinstance(limits.get("min_tool_calls", 0), int)
            )
            if ok:
                passed += 1
            details.append(
                {
                    "name": raw.get("name", ""),
                    "category": raw.get("category", "general"),
                    "query": raw.get("query", ""),
                    "mode": raw.get("mode", "scripted"),
                    "passed": ok,
                    "error": "缺少或无效字段: %s" % ", ".join(missing) if missing else "",
                }
            )
        return self._summary(details)

    def run_cases(self, raw_cases: List[Dict[str, Any]], live: bool = False) -> Dict[str, Any]:
        results = []
        for raw in raw_cases:
            case = _case_for_mode(_parse_case(raw), raw, live)
            results.append(self.run_case(case, raw.get("script"), live=live).to_dict())
        return self._summary(results)

    def run_case(
        self,
        case: TrajectoryCase,
        script: Optional[Dict[str, Any]] = None,
        live: bool = False,
    ) -> TrajectoryResult:
        run_id = "%s-%s" % (case.name or "case", uuid.uuid4().hex[:8])
        started_at = _utc_timestamp()
        start = time.perf_counter()
        try:
            runtime = self._runtime(script, live=live)
            output = collect_runtime_result(
                runtime,
                run_id=run_id,
                prompt=case.query,
                timeout_ms=case.limits.timeout_ms,
            )
            latency_ms = round((time.perf_counter() - start) * 1_000, 1)
            response = output["response"]
            tool_calls = output["tool_calls"]
            tools_used = [str(tool_call.get("tool") or tool_call.get("name") or "") for tool_call in tool_calls]
            trajectory = _build_trajectory(tool_calls)
            checks, violations = validate_result(
                response,
                tools_used,
                output["trace"],
                output["skill"],
                case.expectations,
                limits=case.limits,
                artifacts=output["artifacts"],
                latency_ms=latency_ms,
            )
            passed = all(checks.values())
            return TrajectoryResult(
                run_id=run_id,
                name=case.name,
                category=case.category,
                query=case.query,
                mode="live" if live else "scripted",
                status="passed" if passed else "failed",
                passed=passed,
                goal=case.goal,
                success_criteria=case.success_criteria,
                started_at=started_at,
                completed_at=_utc_timestamp(),
                response=response,
                tools_used=tools_used,
                trajectory=trajectory,
                artifacts=output["artifacts"],
                skill=output["skill"],
                trace=output["trace"],
                checks=checks,
                violations=violations,
                latency_ms=latency_ms,
            )
        except Exception as exc:
            return TrajectoryResult(
                run_id=run_id,
                name=case.name,
                category=case.category,
                query=case.query,
                mode="live" if live else "scripted",
                status="error",
                passed=False,
                goal=case.goal,
                success_criteria=case.success_criteria,
                started_at=started_at,
                completed_at=_utc_timestamp(),
                latency_ms=round((time.perf_counter() - start) * 1_000, 1),
                violations=["运行异常"],
                error=str(exc),
            )

    def _runtime(self, script: Optional[Dict[str, Any]], *, live: bool) -> AgentRuntime:
        if not live:
            return ScriptedRuntime(script)
        if self.live_runtime is None:
            self.live_runtime = OpenAIAgentsRuntime()
        return self.live_runtime

    @staticmethod
    def _summary(details: List[Dict[str, Any]]) -> Dict[str, Any]:
        passed = sum(1 for item in details if item.get("passed"))
        total = len(details)
        return {
            "total": total,
            "passed": passed,
            "failed": total - passed,
            "pass_rate": passed / total if total else 0,
            "details": details,
        }


def _utc_timestamp() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def _build_trajectory(tool_calls: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    trajectory = []
    for index, tool_call in enumerate(tool_calls, 1):
        trajectory.append(
            {
                "step": index,
                "tool": tool_call.get("tool") or tool_call.get("name", ""),
                "input": tool_call.get("input", {}),
                "success": bool(tool_call.get("success", False)),
                "duration_ms": tool_call.get("duration_ms", 0),
            }
        )
    return trajectory


def _extract_artifacts(tool_calls: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    artifacts = []
    for tool_call in tool_calls:
        artifact = _chart_artifact(tool_call)
        if artifact:
            artifacts.append(artifact)
    return artifacts


def _chart_artifact(tool_call: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    tool_name = str(tool_call.get("tool") or tool_call.get("name") or "")
    if tool_name != "create_chart":
        return None
    output = str(tool_call.get("output", ""))
    artifact_path = _extract_chart_path(output)
    return {
        "type": "chart",
        "kind": "chart",
        "name": Path(artifact_path).name if artifact_path else output,
        "path": artifact_path or output,
        "producer": tool_name,
    }


def _extract_chart_path(output: str) -> str:
    for token in output.replace("\n", " ").split():
        cleaned = token.strip("`'\"，。；;()[]")
        if cleaned.lower().endswith((".png", ".jpg", ".jpeg", ".webp")):
            return cleaned
    return ""


def _normalize_artifact(raw: Dict[str, Any]) -> Dict[str, Any]:
    artifact = dict(raw)
    artifact.setdefault("type", artifact.get("kind") or "file")
    artifact.setdefault("kind", artifact.get("type") or "file")
    return artifact


def _deduplicate_artifacts(artifacts: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    unique = []
    seen = set()
    for artifact in artifacts:
        key = (str(artifact.get("path") or ""), str(artifact.get("name") or ""))
        if key in seen:
            continue
        seen.add(key)
        unique.append(artifact)
    return unique
