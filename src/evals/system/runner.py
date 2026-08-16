"""Offline system benchmarks over AgentHarness and durable SQLite state."""

from __future__ import annotations

import tempfile
import time
from concurrent.futures import Future
from pathlib import Path
from typing import Any

import yaml

from src.agent.instructions import BASE_SYSTEM_PROMPT
from src.agent.tool_adapter import build_project_tools
from src.harness.execution_snapshot import build_execution_snapshot
from src.harness.service import EVENT_SCHEMA_VERSION, HARNESS_VERSION, AgentHarness
from src.plugins import DEFAULT_PLUGINS_DIR, PluginManager
from src.sessions.store import SessionStore

from .models import (
    SystemBenchmarkCase,
    SystemBenchmarkResult,
    SystemExpectation,
    SystemObservation,
    SystemResultStatus,
)
from .runtime import ScriptedRuntime


DEFAULT_CASES_PATH = Path(__file__).with_name("test_cases.yaml")
PROJECT_ROOT = Path(__file__).resolve().parents[3]
BASE_SYSTEM_PROMPT_VERSION = "base-2026-08-15"


class _ImmediateExecutor:
    def submit(self, function, *args, **kwargs):
        future = Future()
        try:
            future.set_result(function(*args, **kwargs))
        except Exception as exc:  # pragma: no cover - mirrors Executor semantics.
            future.set_exception(exc)
        return future


class _ManualExecutor:
    def __init__(self):
        self.tasks: list[tuple[Future, Any, tuple[Any, ...], dict[str, Any]]] = []

    def submit(self, function, *args, **kwargs):
        future = Future()
        self.tasks.append((future, function, args, kwargs))
        return future


def load_cases(path: str | Path | None = None) -> list[SystemBenchmarkCase]:
    """Load the reviewable offline system dataset."""

    cases_path = Path(path) if path is not None else DEFAULT_CASES_PATH
    data = yaml.safe_load(cases_path.read_text(encoding="utf-8")) or {}
    return [_parse_case(raw) for raw in data.get("cases", [])]


class SystemBenchmarkRunner:
    """Run each case in a fresh workspace through the production AgentHarness."""

    def __init__(self, workspace_parent: str | Path | None = None):
        self.workspace_parent = Path(workspace_parent) if workspace_parent is not None else None

    def run_cases(self, cases: list[SystemBenchmarkCase]) -> dict[str, Any]:
        details = [self.run_case(case).to_dict() for case in cases]
        counts = {
            status: sum(1 for item in details if item["status"] == status)
            for status in ("passed", "quality_failure", "execution_error", "not_evaluable")
        }
        return {
            "total": len(details),
            **counts,
            "pass_rate": counts["passed"] / len(details) if details else 0.0,
            "details": details,
        }

    def run_case(self, case: SystemBenchmarkCase) -> SystemBenchmarkResult:
        started = time.perf_counter()
        if self.workspace_parent is not None:
            self.workspace_parent.mkdir(parents=True, exist_ok=True)
        try:
            with tempfile.TemporaryDirectory(
                prefix="knowledge-agent-system-eval-",
                dir=str(self.workspace_parent) if self.workspace_parent is not None else None,
            ) as workspace:
                observation = self._execute_case(case, Path(workspace))
            status, checks, failures, missing = _grade(case.expectation, observation)
            return SystemBenchmarkResult(
                case_id=case.case_id,
                scenario=case.scenario,
                status=status,
                passed=status == "passed",
                observation=observation,
                checks=checks,
                failures=failures,
                missing_evidence=missing,
                latency_ms=round((time.perf_counter() - started) * 1_000, 3),
            )
        except Exception as exc:
            return SystemBenchmarkResult(
                case_id=case.case_id,
                scenario=case.scenario,
                status="execution_error",
                passed=False,
                observation=SystemObservation(),
                failures=["Benchmark orchestration failed"],
                latency_ms=round((time.perf_counter() - started) * 1_000, 3),
                runner_error="%s: %s" % (type(exc).__name__, exc),
            )

    def _execute_case(self, case: SystemBenchmarkCase, workspace: Path) -> SystemObservation:
        store = SessionStore(str(workspace / "system-eval.sqlite3"))
        runtime = ScriptedRuntime(case.script)
        executor = _ImmediateExecutor() if case.scenario in {"run", "approval_resume"} else _ManualExecutor()
        plugin_manager = PluginManager(
            store,
            bundled_plugins_dir=DEFAULT_PLUGINS_DIR,
            user_plugins_dir=workspace / "plugins",
            host_skills_dir=PROJECT_ROOT / "skills",
        )
        execution_snapshot_provider = _system_execution_snapshot_provider(plugin_manager, runtime)
        harness = AgentHarness(
            store,
            runtime=runtime,
            executor=executor,
            execution_snapshot_provider=execution_snapshot_provider,
        )
        second_harness: AgentHarness | None = None
        approval_pause: list[dict[str, Any]] = []
        recovery: dict[str, Any] = {"kind": case.scenario}
        try:
            thread = store.create_thread("System eval: %s" % case.case_id)
            _, created_run = harness.start_run_with_input(thread["id"], case.input)
            run_id = str(created_run["id"])

            if case.scenario == "approval_resume":
                paused_run = store.get_run(run_id)
                approval_pause = store.list_approvals(run_id)
                recovery.update(
                    {
                        "paused_run_id": run_id,
                        "paused_state": paused_run["status"],
                    }
                )
                for approval in approval_pause:
                    harness.decide_approval(
                        approval["id"],
                        approved=case.approval_decision,
                        note="system benchmark decision",
                    )
                recovery.update(
                    {
                        "resumed_run_id": run_id,
                        "same_run": store.get_run(run_id)["id"] == run_id,
                    }
                )
            elif case.scenario == "cancel_queued":
                recovery["queued_run_id"] = run_id
                harness.cancel(run_id)
                recovery.update({"cancelled_run_id": run_id, "same_run": True})
            elif case.scenario == "queued_restart":
                recovery["queued_run_id"] = run_id
                second_harness = AgentHarness(store, runtime=runtime, executor=_ImmediateExecutor())
                recovered = second_harness.recover_active_runs()
                recovery.update(
                    {
                        "recovered_run_ids": [item["id"] for item in recovered],
                        "resumed_run_id": run_id,
                        "same_run": [item["id"] for item in recovered] == [run_id],
                    }
                )
            elif case.scenario == "orphaned_running_recovery":
                claimed = store.begin_run(run_id)
                recovery.update(
                    {
                        "orphaned_run_id": run_id,
                        "orphaned_state": claimed["status"] if claimed else None,
                    }
                )
                second_harness = AgentHarness(store, runtime=runtime, executor=_ImmediateExecutor())
                recovered = second_harness.recover_active_runs()
                recovery.update(
                    {
                        "recovered_run_ids": [item["id"] for item in recovered],
                        "failed_run_id": run_id,
                        "same_run": True,
                    }
                )
            elif case.scenario == "snapshot_mismatch":
                recovery["queued_run_id"] = run_id
                _tamper_execution_snapshot_hash(store, run_id)
                second_harness = AgentHarness(
                    store,
                    runtime=runtime,
                    executor=_ImmediateExecutor(),
                    execution_snapshot_provider=execution_snapshot_provider,
                )
                recovered = second_harness.recover_active_runs()
                recovery.update(
                    {
                        "recovered_run_ids": [item["id"] for item in recovered],
                        "resumed_run_id": run_id,
                        "same_run": [item["id"] for item in recovered] == [run_id],
                    }
                )

            run = store.get_run(run_id)
            events = store.list_events(run_id)
            approvals = store.list_approvals(run_id)
            result = dict(run.get("result") or {})
            response = ""
            if run.get("output_message_id"):
                response = str(store.get_message(run["output_message_id"])["content"])
            execution_snapshot = _read_execution_snapshot(store, run_id)
            identity = _collect_identity(run, events, execution_snapshot)
            recovery.update(
                {
                    "run_id": run_id,
                    "retry_of_run_id": run.get("retry_of_run_id"),
                    "attempt": run.get("attempt"),
                    "recovered_after_restart": result.get("recovered_after_restart"),
                }
            )
            return SystemObservation(
                thread_id=thread["id"],
                run_id=run_id,
                terminal_state=str(run["status"]),
                response=response,
                error=str(run.get("error") or ""),
                error_category=str(result.get("category")) if result.get("category") else None,
                mismatches=list(result.get("mismatches") or []),
                events=events,
                approvals=approvals,
                approval_pause=approval_pause,
                recovery=recovery,
                runtime_calls=list(runtime.calls),
                **identity,
            )
        finally:
            harness.shutdown()
            if second_harness is not None:
                second_harness.shutdown()


def _parse_case(raw: dict[str, Any]) -> SystemBenchmarkCase:
    expect = raw.get("expect") or {}
    return SystemBenchmarkCase(
        case_id=str(raw.get("id") or raw.get("name") or "unnamed"),
        input=str(raw.get("input") or raw.get("query") or ""),
        scenario=str(raw.get("scenario") or "run"),
        script=dict(raw.get("script") or {}),
        approval_decision=bool(raw.get("approval_decision", True)),
        expectation=SystemExpectation(
            terminal_state=str(expect.get("terminal_state") or "completed"),
            required_events=tuple(str(item) for item in expect.get("required_events", [])),
            response_contains=tuple(str(item) for item in expect.get("response_contains", [])),
            approval_statuses=tuple(str(item) for item in expect.get("approval_statuses", [])),
            recovery_kind=str(expect["recovery_kind"]) if expect.get("recovery_kind") else None,
            required_identity=tuple(str(item) for item in expect.get("required_identity", [])),
            error_category=str(expect["error_category"]) if expect.get("error_category") else None,
        ),
    )


def _grade(
    expectation: SystemExpectation,
    observation: SystemObservation,
) -> tuple[SystemResultStatus, dict[str, bool], list[str], list[str]]:
    event_types = [event["type"] for event in observation.events]
    approval_statuses = [approval["status"] for approval in observation.approvals]
    identity = {
        "trace_id": observation.trace_id,
        "harness_version": observation.harness_version,
        "event_schema_version": observation.event_schema_version,
        "snapshot_hash": observation.snapshot_hash,
    }
    missing_evidence = [name for name in expectation.required_identity if not identity.get(name)]
    checks = {
        "terminal_state": observation.terminal_state == expectation.terminal_state,
        "required_events": all(required in event_types for required in expectation.required_events),
        "response_contains": all(fragment in observation.response for fragment in expectation.response_contains),
        "approval_statuses": all(required in approval_statuses for required in expectation.approval_statuses),
        "recovery_kind": expectation.recovery_kind is None
        or observation.recovery.get("kind") == expectation.recovery_kind,
        "error_category": expectation.error_category is None
        or observation.error_category == expectation.error_category,
    }
    failures = [name for name, passed in checks.items() if not passed]

    if observation.terminal_state in {"failed", "cancelled"} and not checks["terminal_state"]:
        return "execution_error", checks, failures, missing_evidence
    if not observation.terminal_state or observation.terminal_state in {"queued", "running", "requires_action"}:
        return "execution_error", checks, failures, missing_evidence
    if missing_evidence:
        return "not_evaluable", checks, failures, missing_evidence
    if failures:
        return "quality_failure", checks, failures, missing_evidence
    return "passed", checks, failures, missing_evidence


def _read_execution_snapshot(store: SessionStore, run_id: str) -> dict[str, Any]:
    getter = getattr(store, "get_execution_snapshot", None)
    if not callable(getter):
        return {}
    try:
        snapshot_record = getter(run_id)
    except Exception:
        return {}
    return dict(snapshot_record or {})


def _collect_identity(
    run: dict[str, Any],
    events: list[dict[str, Any]],
    execution_snapshot: dict[str, Any],
) -> dict[str, str | None]:
    result = dict(run.get("result") or {})
    trace = dict(result.get("trace") or {})
    snapshot = dict(execution_snapshot.get("snapshot") or {})
    containers: list[dict[str, Any]] = [
        run,
        result,
        trace,
        execution_snapshot,
        snapshot,
        dict(snapshot.get("identity") or {}),
    ]
    for event in reversed(events):
        payload = dict(event.get("payload") or {})
        containers.append(payload)
        if isinstance(payload.get("trace"), dict):
            containers.append(payload["trace"])

    return {
        "trace_id": _first_identity(containers, "trace_id", "traceId"),
        "harness_version": _first_identity(containers, "harness_version", "harnessVersion"),
        "event_schema_version": _first_identity(
            containers,
            "event_schema_version",
            "eventSchemaVersion",
            "schema_version",
        ),
        "snapshot_hash": _first_identity(containers, "snapshot_hash", "execution_snapshot_hash", "hash"),
    }


def _first_identity(containers: list[dict[str, Any]], *keys: str) -> str | None:
    for container in containers:
        for key in keys:
            value = container.get(key)
            if value is not None and str(value):
                return str(value)
    return None


def _system_execution_snapshot_provider(
    plugin_manager: PluginManager,
    runtime: ScriptedRuntime,
):
    """Return a deterministic provider-backed snapshot for offline BMK runs."""

    def build_snapshot():
        return build_execution_snapshot(
            harness_version=HARNESS_VERSION,
            event_schema_version=EVENT_SCHEMA_VERSION,
            base_instructions=BASE_SYSTEM_PROMPT,
            base_instructions_version=BASE_SYSTEM_PROMPT_VERSION,
            provider="scripted",
            model="scripted-runtime",
            skill_registry=plugin_manager.registry,
            plugin_manager=plugin_manager,
            tools=build_project_tools(),
            policy_profile={
                "name": "system-eval",
                "version": "1",
                "decision_authority": type(runtime).__name__,
                "approval_mode": runtime.approval_mode,
            },
            sandbox_profile={
                "name": "offline-system-eval",
                "version": "1",
                "enforceable_dimensions": ["deterministic-script"],
                "network_isolation": False,
                "shared_sandbox": False,
            },
            context_limits={
                "max_history_messages": 500,
                "max_attachment_characters_total": 48_000,
            },
            loop_limits={
                "max_turns": 10,
            },
            provider_settings={"mode": "offline", "runtime": type(runtime).__name__},
            model_settings={"temperature": 0, "max_tokens": 4096},
        )

    return build_snapshot


def _tamper_execution_snapshot_hash(store: SessionStore, run_id: str) -> None:
    """Corrupt only the persisted hash to exercise fail-closed recovery."""

    import sqlite3

    with sqlite3.connect(store.database_path) as connection:
        connection.execute(
            "UPDATE runs SET execution_snapshot_hash = ? WHERE id = ?",
            ("0" * 64, run_id),
        )


__all__ = ["DEFAULT_CASES_PATH", "SystemBenchmarkRunner", "load_cases"]
