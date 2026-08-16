"""Application-level orchestration for durable Agent runs."""

from __future__ import annotations

import json
import inspect
import logging
import threading
import time
from collections.abc import Callable, Mapping
from concurrent.futures import Executor, ThreadPoolExecutor
from dataclasses import replace
from typing import Any

from ..agent.runtime import OpenAIAgentsRuntime, runtime_failure_details
from ..sessions.store import InvalidState, SessionStore, StoreNotFound
from ..sessions.transcript import (
    MAX_HISTORICAL_ATTACHMENT_MESSAGES,
    MAX_HISTORICAL_CONTEXT_CHARS,
    AttachmentContextProvider,
)
from .contracts import AgentRuntime, ManagedRuntime, TurnRequest, as_managed_runtime
from .event_reducer import (
    AddArtifactAction,
    AppendEventAction,
    CompleteRunAction,
    EventReducer,
    FailRunAction,
    IgnoreAction,
    PauseForApprovalsAction,
    ReducerAction,
)
from .execution_snapshot import (
    CapabilityMismatch,
    CapabilityMismatchError,
    ExecutionSnapshot,
    SnapshotValidationError,
)
from .state_machine import RunStatus, project_v1_run_status
from .tool_runtime import (
    ReplayDecision,
    ToolRuntime,
    assess_replay,
    normalize_replay_verifier_result,
    replay_policy_for_tool,
)

logger = logging.getLogger(__name__)

HARNESS_VERSION = "0.2.0"
EVENT_SCHEMA_VERSION = "1"
DISPATCHER_PROTOCOL_VERSION = "1"
_CHECKPOINT_ENVELOPE_VERSION = 1


class AgentHarness:
    """Own the Run state machine around one provider/runtime boundary."""

    def __init__(
        self,
        store: SessionStore,
        runtime: AgentRuntime | ManagedRuntime | None = None,
        executor: Executor | None = None,
        attachments: AttachmentContextProvider | None = None,
        event_reducer: EventReducer | None = None,
        execution_snapshot_provider: Callable[..., ExecutionSnapshot] | None = None,
        replay_verifiers: Mapping[str, Callable[[Mapping[str, Any]], Any]] | None = None,
    ):
        self.store = store
        # Keep the original object public for compatibility and runtime policy
        # metadata. AgentHarness itself executes only the managed contract.
        self.runtime = runtime or OpenAIAgentsRuntime()
        self._managed_runtime = as_managed_runtime(self.runtime)
        self.event_reducer = event_reducer or EventReducer()
        self._execution_snapshot_provider = execution_snapshot_provider
        self._replay_verifiers = dict(replay_verifiers or {})
        self._executor = executor or ThreadPoolExecutor(max_workers=4, thread_name_prefix="agent-run")
        self._owns_executor = executor is None
        self.attachments = attachments
        self._futures: dict[str, Any] = {}
        self._futures_lock = threading.Lock()
        self._dispatcher_lock = threading.Lock()
        self._dispatcher_ready = True
        self._dispatcher_status = "ready"
        self._last_dispatch_error: str | None = None
        self._accepting_work = True

    def shutdown(self) -> None:
        with self._dispatcher_lock:
            self._accepting_work = False
            self._dispatcher_ready = False
            self._dispatcher_status = "stopped"
        if self._owns_executor:
            self._executor.shutdown(wait=False, cancel_futures=True)

    def dispatcher_health(self) -> dict[str, Any]:
        """Return the readiness contract used by desktop process handshakes."""

        with self._dispatcher_lock:
            ready = self._dispatcher_ready and self._accepting_work
            dispatcher_status = self._dispatcher_status
            last_dispatch_error = self._last_dispatch_error
        try:
            active_runs = self.store.list_active_runs()
            queued_runs = sum(1 for run in active_runs if run.get("status") == "queued")
            active_count = len(active_runs)
        except Exception:  # pragma: no cover - database health reports the primary failure.
            queued_runs = None
            active_count = None
        return {
            "dispatcher_protocol_version": DISPATCHER_PROTOCOL_VERSION,
            "dispatcher_ready": ready,
            "dispatcher_status": dispatcher_status if ready else "degraded" if dispatcher_status == "ready" else dispatcher_status,
            "queued_runs": queued_runs,
            "active_runs": active_count,
            "last_dispatch_error": last_dispatch_error,
        }

    def recover_active_runs(self) -> list[dict[str, Any]]:
        """Re-dispatch queued work left behind by a previous process.

        The store first marks orphaned ``running`` rows failed so their tools
        are never replayed implicitly. Dispatching the remaining queued ids is
        idempotent because the in-memory future map suppresses duplicates.
        """

        recovered = self.store.recover_active_runs()
        for run in recovered:
            self._dispatch(run["id"])
        return recovered

    def delete_thread(self, thread_id: str, *, wait_seconds: float = 5.0) -> list[dict[str, Any]]:
        """Cancel in-flight work, wait briefly, then remove durable thread data."""

        active = self.store.list_active_runs(thread_id)
        thread_run_ids = {str(run["id"]) for run in self.store.list_runs(thread_id, limit=500)}
        for run in active:
            try:
                self.store.cancel_run(run["id"])
            except InvalidState:
                # A worker may have finished between the snapshot and cancel.
                pass

        deadline = time.monotonic() + max(0.0, float(wait_seconds))
        while True:
            with self._futures_lock:
                futures = [self._futures.get(run_id) for run_id in thread_run_ids]
            pending = [future for future in futures if future is not None and not future.done()]
            if not pending or time.monotonic() >= deadline:
                break
            for future in futures:
                if future is not None and getattr(future, "done", lambda: True)():
                    continue
                if future is not None and getattr(future, "cancel", None):
                    future.cancel()
            time.sleep(min(0.02, max(0.0, deadline - time.monotonic())))

        if pending:
            raise InvalidState("The active run is still stopping; try deleting the thread again in a moment")

        # Capture paths before the cascade removes the artifact rows. The API
        # layer removes only files under its explicitly approved artifact roots.
        artifacts = self.store.list_artifacts(thread_id=thread_id)
        self.store.delete_thread(thread_id)
        return artifacts

    def start_run(
        self,
        thread_id: str,
        message_id: str,
        *,
        approved_tools: list[str] | None = None,
    ) -> dict[str, Any]:
        # ``approved_tools`` remains accepted for wire compatibility with old
        # clients, but is not an authorization grant. Persisted server-side
        # approval decisions remain authoritative.
        snapshot = self._new_execution_snapshot(thread_id)
        run = self.store.create_run(
            thread_id,
            message_id,
            approved_tools=approved_tools,
            **self._snapshot_store_values(snapshot),
        )
        self._dispatch(run["id"])
        return run

    def start_run_with_input(
        self,
        thread_id: str,
        prompt: str,
        *,
        message_id: str | None = None,
        metadata: dict[str, Any] | None = None,
        approved_tools: list[str] | None = None,
    ) -> tuple[dict[str, Any], dict[str, Any]]:
        snapshot = self._new_execution_snapshot(thread_id)
        message, run = self.store.create_message_and_run(
            thread_id,
            prompt,
            message_id=message_id,
            metadata=metadata,
            approved_tools=approved_tools,
            **self._snapshot_store_values(snapshot),
        )
        self._dispatch(run["id"])
        return message, run

    def start_turn(
        self,
        thread_id: str,
        prompt: str,
        *,
        message_id: str | None = None,
        metadata: dict[str, Any] | None = None,
        approved_tools: list[str] | None = None,
    ) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]]:
        """Start the canonical Turn → first Attempt transaction.

        The Store owns the atomic Message/Turn/Run write.  This method is the
        application-facing entry point; the older ``start_run_with_input``
        remains a compatibility adapter returning only Message + Run.
        """

        snapshot = self._new_execution_snapshot(thread_id)
        creator = getattr(self.store, "create_turn_with_message_and_run", None)
        if not callable(creator):
            message, run = self.store.create_message_and_run(
                thread_id,
                prompt,
                message_id=message_id,
                metadata=metadata,
                approved_tools=approved_tools,
                **self._snapshot_store_values(snapshot),
            )
            identity = self.store.get_run_identity(run["id"])
            turn = self.store.get_turn(identity["turn_id"])
            self._dispatch(run["id"])
            return message, turn, run
        message, turn, run = creator(
            thread_id,
            prompt,
            message_id=message_id,
            metadata=metadata,
            approved_tools=approved_tools,
            **self._snapshot_store_values(snapshot),
        )
        self._dispatch(run["id"])
        return message, turn, run

    def cancel(self, run_id: str) -> dict[str, Any]:
        return self.store.cancel_run(run_id)

    def retry(self, run_id: str) -> dict[str, Any]:
        previous = self.store.get_run(run_id)
        canonical_status = project_v1_run_status(previous)
        if canonical_status not in {
            RunStatus.FAILED,
            RunStatus.CANCELLED,
            RunStatus.INTERRUPTED,
        }:
            raise InvalidState("Only failed, cancelled, or reconciled interrupted runs can be retried")
        intents = self.store.list_tool_intents(run_id)
        if canonical_status is RunStatus.INTERRUPTED:
            if not intents:
                raise InvalidState("Interrupted runs require effect reconciliation before retry")
        for intent in intents:
            tool_name = str(intent.get("tool_name") or "")
            verifier = self._replay_verifiers.get(tool_name)
            if intent.get("state") == "effect_unknown":
                if verifier is None:
                    raise InvalidState("Interrupted runs require effect reconciliation before retry")
                try:
                    disposition, evidence = normalize_replay_verifier_result(verifier(intent))
                except Exception as exc:  # pragma: no cover - defensive fail-closed path
                    raise InvalidState("Tool replay verifier failed") from exc
                if disposition == "not_applied":
                    receipt = evidence.get("receipt") if isinstance(evidence.get("receipt"), dict) else None
                    reference = evidence.get("reference")
                    self.store.reconcile_tool_intent(
                        str(intent["id"]),
                        "not_applied",
                        note="automatically verified absent before retry",
                        receipt=receipt,
                        reference=str(reference) if reference else None,
                        metadata={"verifier": evidence},
                    )
                    intent = self.store.get_tool_intent(str(intent["id"]))
                elif disposition == "applied":
                    receipt = evidence.get("receipt") if isinstance(evidence.get("receipt"), dict) else None
                    reference = evidence.get("reference")
                    self.store.reconcile_tool_intent(
                        str(intent["id"]),
                        "applied",
                        note="replay verifier found an applied effect",
                        receipt=receipt,
                        reference=str(reference) if reference else None,
                        metadata={"verifier": evidence},
                    )
                    raise InvalidState("Tool replay blocked: replay verifier found an applied effect")
                else:
                    raise InvalidState("Tool replay blocked: replay verifier could not establish effect absence")
            assessment = assess_replay(
                intent,
                verifier=verifier,
                operator_confirmed=True,
            )
            # Replay eligibility is itself a durable audit fact.  This is not
            # a second execution loop; it records why this Attempt was or was
            # not allowed to create a new retry Attempt.
            self.store.append_event(
                run_id,
                "run/replayAssessed",
                {
                    "tool_intent_id": str(intent.get("id") or ""),
                    "tool": tool_name,
                    "assessment": assessment.to_dict(),
                },
            )
            if assessment.decision != ReplayDecision.ALLOW.value:
                raise InvalidState("Tool replay blocked: %s" % assessment.reason)
        persisted_snapshot = self.store.get_execution_snapshot(run_id)
        retried = self.store.create_run(
            previous["thread_id"],
            previous["trigger_message_id"],
            retry_of_run_id=previous["id"],
            attempt=previous["attempt"] + 1,
            approved_tools=previous.get("approved_tools") or [],
            execution_snapshot=persisted_snapshot["snapshot"],
            execution_snapshot_hash=persisted_snapshot["hash"],
        )
        self._dispatch(retried["id"])
        return retried

    def decide_approval(
        self,
        approval_id: str,
        approved: bool,
        note: str | None,
        *,
        remember: bool = False,
    ) -> dict[str, Any]:
        approval, run = self.store.decide_approval(
            approval_id,
            "approved" if approved else "rejected",
            note,
            remember=remember,
        )
        if run["status"] == "queued":
            self._dispatch(run["id"])
        return {"approval": approval, "run": run}

    def _new_execution_snapshot(self, thread_id: str) -> ExecutionSnapshot | None:
        if self._execution_snapshot_provider is None:
            return None
        provider = self._execution_snapshot_provider
        try:
            parameters = inspect.signature(provider).parameters.values()
            accepts_thread_id = any(
                parameter.kind
                in {
                    inspect.Parameter.POSITIONAL_ONLY,
                    inspect.Parameter.POSITIONAL_OR_KEYWORD,
                    inspect.Parameter.VAR_POSITIONAL,
                }
                for parameter in parameters
            )
        except (TypeError, ValueError):
            accepts_thread_id = False
        snapshot = provider(thread_id) if accepts_thread_id else provider()
        if not isinstance(snapshot, ExecutionSnapshot):
            raise TypeError("execution_snapshot_provider must return ExecutionSnapshot")
        return snapshot

    @staticmethod
    def _snapshot_store_values(snapshot: ExecutionSnapshot | None) -> dict[str, Any]:
        if snapshot is None:
            return {
                "execution_snapshot": None,
                "execution_snapshot_hash": "",
                "project_id": None,
                "project_revision_id": None,
                "project_root_fingerprint": None,
                "project_catalog_hash": None,
            }
        payload = json.loads(snapshot.canonical_payload_json)
        project_context = payload.get("project_context")
        project_record = project_context if isinstance(project_context, dict) else {}
        return {
            "execution_snapshot": payload,
            "execution_snapshot_hash": snapshot.snapshot_hash,
            "project_id": project_record.get("project_id"),
            "project_revision_id": project_record.get("revision_id"),
            "project_root_fingerprint": project_record.get("root_fingerprint"),
            "project_catalog_hash": project_record.get("catalog_hash"),
        }

    def _load_execution_snapshot(self, run_id: str) -> ExecutionSnapshot | None:
        persisted = self.store.get_execution_snapshot(run_id)
        payload = persisted["snapshot"]
        claimed_hash = str(persisted["hash"] or "")
        if not payload and not claimed_hash:
            return None
        try:
            snapshot = ExecutionSnapshot.from_payload(payload)
        except SnapshotValidationError as exc:
            raise CapabilityMismatchError(
                [CapabilityMismatch("snapshot", run_id, "payload", "valid", type(exc).__name__)]
            ) from exc
        if snapshot.snapshot_hash != claimed_hash:
            raise CapabilityMismatchError(
                [
                    CapabilityMismatch(
                        "snapshot",
                        run_id,
                        "hash",
                        claimed_hash or None,
                        snapshot.snapshot_hash,
                    )
                ]
            )
        return snapshot

    @staticmethod
    def _resume_checkpoint(
        runtime_state: dict[str, Any],
        *,
        run_id: str,
        snapshot_hash: str,
    ) -> dict[str, Any] | None:
        if not runtime_state:
            return None
        envelope_version = runtime_state.get("harness_checkpoint_version")
        if envelope_version is None:
            if snapshot_hash:
                raise CapabilityMismatchError(
                    [CapabilityMismatch("checkpoint", run_id, "snapshot_hash", snapshot_hash, "unbound")]
                )
            return runtime_state
        if envelope_version != _CHECKPOINT_ENVELOPE_VERSION:
            raise CapabilityMismatchError(
                [
                    CapabilityMismatch(
                        "checkpoint",
                        run_id,
                        "envelope_version",
                        str(_CHECKPOINT_ENVELOPE_VERSION),
                        str(envelope_version),
                    )
                ]
            )
        checkpoint_hash = str(runtime_state.get("execution_snapshot_hash") or "")
        if checkpoint_hash != snapshot_hash:
            raise CapabilityMismatchError(
                [
                    CapabilityMismatch(
                        "checkpoint",
                        run_id,
                        "snapshot_hash",
                        snapshot_hash or None,
                        checkpoint_hash or None,
                    )
                ]
            )
        checkpoint = runtime_state.get("checkpoint")
        if not isinstance(checkpoint, dict):
            raise CapabilityMismatchError(
                [CapabilityMismatch("checkpoint", run_id, "payload", "object", type(checkpoint).__name__)]
            )
        return checkpoint

    @staticmethod
    def _checkpoint_envelope(runtime_state: dict[str, Any], snapshot_hash: str) -> dict[str, Any]:
        if not snapshot_hash:
            return runtime_state
        return {
            "harness_checkpoint_version": _CHECKPOINT_ENVELOPE_VERSION,
            "execution_snapshot_hash": snapshot_hash,
            "checkpoint": runtime_state,
        }

    def _dispatch(self, run_id: str) -> None:
        with self._futures_lock:
            current = self._futures.get(run_id)
            if current is not None and not current.done():
                return
            try:
                future = self._executor.submit(self._execute, run_id)
            except Exception as exc:
                # Leave the durable Run queued. A fresh process can recover it
                # without implicitly replaying a side effect.
                with self._dispatcher_lock:
                    self._dispatcher_ready = False
                    self._dispatcher_status = "degraded"
                    self._last_dispatch_error = type(exc).__name__
                logger.exception("Could not dispatch Agent run %s", run_id)
                return
            self._futures[run_id] = future
        with self._dispatcher_lock:
            self._dispatcher_ready = True
            self._dispatcher_status = "ready"
            self._last_dispatch_error = None
        add_callback = getattr(future, "add_done_callback", None)
        if add_callback:
            add_callback(lambda _future: self._forget_future(run_id, _future))

    def _forget_future(self, run_id: str, future: Any) -> None:
        with self._futures_lock:
            if self._futures.get(run_id) is future:
                self._futures.pop(run_id, None)

    def _execute(self, run_id: str) -> None:
        execution_snapshot: ExecutionSnapshot | None = None
        snapshot_provider: str | None = None
        snapshot_model: str | None = None
        try:
            run = self.store.begin_run(run_id)
            if run is None:
                return
            execution_snapshot = self._load_execution_snapshot(run_id)
            snapshot_hash = execution_snapshot.snapshot_hash if execution_snapshot else ""
            if execution_snapshot is not None:
                provider_record = json.loads(execution_snapshot.canonical_payload_json).get("provider") or {}
                snapshot_provider = str(provider_record.get("name") or "") or None
                snapshot_model = str(provider_record.get("model") or "") or None
            trigger = self.store.get_message(run["trigger_message_id"])
            messages = self.store.list_messages(
                run["thread_id"],
                until_message_id=trigger["id"],
            )
            trigger_index = next(
                (index for index, message in enumerate(messages) if message["id"] == trigger["id"]),
                None,
            )
            if trigger_index is None:
                raise RuntimeError("Trigger message disappeared before run execution")

            history = []
            historical_attachment_budget = MAX_HISTORICAL_CONTEXT_CHARS
            historical_attachment_messages = 0
            for message in messages[:trigger_index]:
                context = ""
                if (
                    self.attachments
                    and historical_attachment_budget > 0
                    and historical_attachment_messages < MAX_HISTORICAL_ATTACHMENT_MESSAGES
                ):
                    context = self.attachments.build_prompt_context(
                        message,
                        max_chars=historical_attachment_budget,
                    )
                    if context:
                        historical_attachment_budget -= len(context)
                        historical_attachment_messages += 1
                history.append({**message, "content": message["content"] + context})

            attachment_context = self.attachments.build_prompt_context(trigger) if self.attachments else ""
            approved_tools = self.store.approved_tool_names(
                run_id,
                include_one_time=getattr(self.runtime, "approval_mode", "run_state") == "tool_name",
            )
            resume_state = self._resume_checkpoint(
                self.store.get_runtime_state(run_id),
                run_id=run_id,
                snapshot_hash=snapshot_hash,
            )
            approval_decisions = self.store.approval_decisions(run_id)

            def cancel_requested() -> bool:
                try:
                    current_run = self.store.get_run(run_id)
                except Exception:
                    return True
                return bool(current_run["cancel_requested"] or current_run["status"] == "cancelled")

            request = TurnRequest(
                thread_id=run["thread_id"],
                history=history,
                prompt=trigger["content"] + attachment_context,
                approved_tools=approved_tools,
                resume_state=resume_state or None,
                approval_decisions=approval_decisions,
                cancel_requested=cancel_requested,
                execution_snapshot=(
                    json.loads(execution_snapshot.canonical_payload_json)
                    if execution_snapshot is not None
                    else None
                ),
                execution_snapshot_hash=snapshot_hash or None,
                run_id=run_id,
                tool_runtime=ToolRuntime(
                    self.store,
                    run_id=run_id,
                    turn_id=str(self.store.get_run_identity(run_id).get("turn_id") or "") or None,
                    capability_hash=snapshot_hash,
                    cancel_requested=cancel_requested,
                ),
            )
            for event in self._managed_runtime.execute(request):
                current = self.store.get_run(run_id)
                if project_v1_run_status(current) in {
                    RunStatus.INTERRUPTED,
                    RunStatus.COMPLETED,
                    RunStatus.FAILED,
                    RunStatus.CANCELLED,
                }:
                    return
                self._persist_tool_phase(run_id, event, snapshot_hash=snapshot_hash)
                if self._apply_actions(
                    run_id,
                    self.event_reducer.reduce(event),
                    snapshot_hash=snapshot_hash,
                ):
                    return

            self.store.fail_run(run_id, "Agent runtime ended without a terminal event")
        except Exception as exc:
            try:
                details = runtime_failure_details(
                    exc,
                    provider=snapshot_provider,
                    model=snapshot_model,
                )
                logger.error(
                    "Agent run %s failed: category=%s provider=%s model=%s exception=%s",
                    run_id,
                    details["category"],
                    details["provider"],
                    details["model"],
                    type(exc).__name__,
                )
                self.store.fail_run(run_id, details["message"], details)
            except Exception:
                logger.exception("Could not persist failure for Agent run %s", run_id)

    def _apply_actions(
        self,
        run_id: str,
        actions: tuple[ReducerAction, ...],
        *,
        snapshot_hash: str,
    ) -> bool:
        terminal = False
        identity = {
            "harness_version": HARNESS_VERSION,
            "event_schema_version": EVENT_SCHEMA_VERSION,
            "execution_snapshot_hash": snapshot_hash or None,
        }
        # New Stores reduce the complete action batch in one transaction.  A
        # compatibility Store may not expose this method yet, so retain the
        # older per-action adapter as a temporary fallback for tests/plugins.
        apply_batch = getattr(self.store, "apply_reducer_actions", None)
        if callable(apply_batch):
            batch_actions = tuple(
                replace(
                    action,
                    runtime_state=self._checkpoint_envelope(action.runtime_state, snapshot_hash),
                )
                if isinstance(action, PauseForApprovalsAction)
                else action
                for action in actions
            )
            return bool(apply_batch(run_id, batch_actions, identity=identity))
        for action in actions:
            if isinstance(action, AppendEventAction):
                payload = action.payload
                if action.event_type == "trace.updated":
                    payload = {**payload, **identity}
                self.store.append_event(run_id, action.event_type, payload)
            elif isinstance(action, AddArtifactAction):
                self.store.add_artifact(run_id, action.artifact)
            elif isinstance(action, PauseForApprovalsAction):
                self.store.pause_for_approvals(
                    run_id,
                    action.items,
                    runtime_state=self._checkpoint_envelope(action.runtime_state, snapshot_hash),
                )
                terminal = True
            elif isinstance(action, CompleteRunAction):
                result = {**action.result, **identity}
                if isinstance(result.get("trace"), dict):
                    result["trace"] = {**result["trace"], **identity}
                self.store.complete_run(run_id, action.response, result)
                terminal = True
            elif isinstance(action, FailRunAction):
                self.store.fail_run(run_id, action.message, {**action.details, **identity})
                terminal = True
            elif isinstance(action, IgnoreAction):
                continue
            else:  # pragma: no cover - protects the reducer/service contract.
                raise TypeError("Unsupported reducer action: %r" % (action,))
        return terminal

    def _persist_tool_phase(self, run_id: str, event: Any, *, snapshot_hash: str) -> None:
        """Bridge compatibility RuntimeEvents into the durable Tool protocol.

        The native Agents SDK runtime persists these phases directly through
        ``ToolRuntime``.  This adapter keeps injected/legacy runtimes honest as
        well, while remaining idempotent when both paths observe the same
        call.
        """

        if event.type not in {"tool_started", "tool_completed"}:
            return
        data = dict(event.data or {})
        tool_name = str(data.get("tool") or data.get("name") or "").strip()
        call_id = str(data.get("tool_call_id") or data.get("id") or "").strip()
        if not tool_name or not call_id or tool_name == "activate_skill":
            return
        if event.type == "tool_started":
            intent = self.store.create_tool_intent(
                run_id=run_id,
                tool_call_id=call_id,
                tool_name=tool_name,
                arguments=data.get("input") if isinstance(data.get("input"), dict) else {},
                capability_hash=snapshot_hash,
                replay_policy=replay_policy_for_tool(data.get("policy") or {}),
                policy=data.get("policy") if isinstance(data.get("policy"), dict) else None,
                event_payload=data,
            )
            self.store.begin_tool_effect(
                str(intent["id"]),
                metadata={"source": "compatibility_runtime", "event_type": event.type},
            )
            return
        try:
            intent = self.store.get_tool_intent_by_call(run_id, call_id)
        except (StoreNotFound, AttributeError):
            return
        if not intent or intent.get("state") == "settled":
            return
        output = data.get("output")
        outcome = {
            "success": bool(data.get("success", True)),
            "output": "" if output is None else str(output),
            "effect_status": "applied" if data.get("success", True) else "failed",
            "error": data.get("error"),
            "error_category": data.get("error_category") or ("tool_error" if not data.get("success", True) else None),
            "duration_ms": data.get("duration_ms"),
        }
        self.store.settle_tool_intent(str(intent["id"]), outcome)


__all__ = [
    "AgentHarness",
    "DISPATCHER_PROTOCOL_VERSION",
    "EVENT_SCHEMA_VERSION",
    "HARNESS_VERSION",
]
