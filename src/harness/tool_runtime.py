"""Provider-neutral Tool intent/effect/settlement contracts.

The model/runtime may decide *what* to call, but the Harness owns the durable
boundary around that call.  The public ``ToolRuntime`` adapter in this module
is intentionally small: it delegates persistence to a Store-like object and
never mutates Run state directly.  This keeps the same contract usable with
the Agents SDK, an owned AgentLoop, or a deterministic test runtime.
"""

from __future__ import annotations

import hashlib
import json
import time
from dataclasses import dataclass
from enum import Enum
from typing import Any, Callable, Mapping, Protocol


class ReplayPolicy(str, Enum):
    SAFE = "safe"
    DOWNSTREAM_IDEMPOTENT = "downstream_idempotent"
    VERIFY_BEFORE_RETRY = "verify_before_retry"
    NEVER = "never"


REPLAY_POLICIES = frozenset(item.value for item in ReplayPolicy)


class ReplayDecision(str, Enum):
    ALLOW = "allow"
    REQUIRE_VERIFICATION = "require_verification"
    DENY = "deny"


@dataclass(frozen=True)
class ReplayAssessment:
    """Auditable decision for replaying one historically settled Tool call."""

    decision: str
    reason: str
    policy: str
    effect_status: str
    evidence: dict[str, Any] | None = None

    @property
    def allowed(self) -> bool:
        return self.decision == ReplayDecision.ALLOW.value

    def to_dict(self) -> dict[str, Any]:
        return {
            "decision": self.decision,
            "reason": self.reason,
            "policy": self.policy,
            "effect_status": self.effect_status,
            "evidence": dict(self.evidence or {}),
        }


def normalize_replay_verifier_result(value: Any) -> tuple[str, dict[str, Any]]:
    """Normalize host-owned verifier output to a fail-closed disposition."""

    if isinstance(value, Mapping):
        evidence = dict(value)
        disposition = (
            evidence.get("disposition")
            or evidence.get("effect_status")
            or evidence.get("status")
        )
        if disposition is None and evidence.get("verified") is True:
            disposition = ToolEffectStatus.NOT_APPLIED.value
        elif disposition is None and evidence.get("safe_to_replay") is True:
            disposition = ToolEffectStatus.NOT_APPLIED.value
    else:
        evidence = {"verified": bool(value)}
        disposition = ToolEffectStatus.NOT_APPLIED.value if value is True else ToolEffectStatus.UNKNOWN.value

    normalized = str(disposition or ToolEffectStatus.UNKNOWN.value).strip().lower()
    aliases = {
        "applied": ToolEffectStatus.APPLIED.value,
        "not_applied": ToolEffectStatus.NOT_APPLIED.value,
        "not-applied": ToolEffectStatus.NOT_APPLIED.value,
        "absent": ToolEffectStatus.NOT_APPLIED.value,
        "failed": ToolEffectStatus.NOT_APPLIED.value,
        "cancelled": ToolEffectStatus.NOT_APPLIED.value,
        "canceled": ToolEffectStatus.NOT_APPLIED.value,
        "unknown": ToolEffectStatus.UNKNOWN.value,
    }
    return aliases.get(normalized, ToolEffectStatus.UNKNOWN.value), evidence


def _downstream_idempotency_evidence(intent: Mapping[str, Any]) -> dict[str, Any]:
    """Extract explicit evidence that the downstream key was enforced."""

    settlement = intent.get("settlement")
    if not isinstance(settlement, Mapping):
        return {}
    candidates: list[Mapping[str, Any]] = [settlement]
    metadata = settlement.get("metadata")
    if isinstance(metadata, Mapping):
        candidates.append(metadata)
    receipt = settlement.get("receipt")
    if isinstance(receipt, Mapping):
        candidates.append(receipt)
    expected_key = str(
        intent.get("logical_idempotency_key")
        or intent.get("stable_idempotency_key")
        or intent.get("idempotency_key")
        or ""
    )
    for candidate in candidates:
        if candidate.get("idempotency_key_enforced") is not True:
            continue
        candidate_key = str(
            candidate.get("logical_idempotency_key")
            or candidate.get("stable_idempotency_key")
            or candidate.get("idempotency_key")
            or candidate.get("enforced_idempotency_key")
            or ""
        )
        if not expected_key or candidate_key != expected_key:
            continue
        return {
            "idempotency_key_enforced": True,
            **({"idempotency_key": candidate_key} if candidate_key else {}),
            "source": "settlement",
        }
    return {}


class ToolIntentState(str, Enum):
    INTENT = "intent"
    EFFECT = "effect"
    SETTLED = "settled"
    EFFECT_UNKNOWN = "effect_unknown"


class ToolEffectStatus(str, Enum):
    """What is known about an external side effect after execution."""

    NOT_STARTED = "not_started"
    IN_PROGRESS = "in_progress"
    APPLIED = "applied"
    NOT_APPLIED = "not_applied"
    FAILED = "failed"
    CANCELLED = "cancelled"
    UNKNOWN = "unknown"


def canonical_arguments(arguments: Mapping[str, Any] | None) -> dict[str, Any]:
    """Return JSON-compatible arguments with deterministic key ordering."""

    value = dict(arguments or {})
    # Round-trip through JSON gives a stable provider-neutral representation and
    # rejects values which cannot be durably replayed.
    return json.loads(json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")))


def arguments_hash(arguments: Mapping[str, Any] | None) -> str:
    encoded = json.dumps(
        canonical_arguments(arguments), ensure_ascii=False, sort_keys=True, separators=(",", ":")
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def idempotency_key(run_id: str, tool_call_id: str) -> str:
    """Build the per-Attempt key for one Run/Item tool intent.

    This key remains tied to the concrete provider call for backwards
    compatibility. ``logical_idempotency_key`` below is the key a downstream
    side-effecting system should use when the same logical operation is
    retried in a later Attempt.
    """

    run = str(run_id or "").strip()
    call = str(tool_call_id or "").strip()
    if not run or not call:
        raise ValueError("run_id and tool_call_id are required")
    return "tool:%s:%s" % (run, call)


def logical_idempotency_key(
    turn_id: str,
    tool_name: str,
    arguments: Mapping[str, Any] | str | None = None,
    *,
    occurrence: int = 0,
) -> str:
    """Build a deterministic idempotency key shared by retry Attempts.

    Provider call IDs are intentionally excluded: SDKs are free to allocate a
    different call ID on every Attempt. The canonical Turn, Tool name,
    normalized arguments and zero-based occurrence disambiguate repeated
    identical calls within one logical turn. ``arguments`` may be an already
    computed SHA-256 arguments hash for persistence adapters.
    """

    turn = str(turn_id or "").strip()
    name = str(tool_name or "").strip()
    if not turn or not name:
        raise ValueError("turn_id and tool_name are required")
    if isinstance(arguments, str):
        argument_hash = arguments.strip()
    else:
        argument_hash = arguments_hash(arguments)
    if not argument_hash:
        raise ValueError("arguments or arguments hash is required")
    try:
        ordinal = int(occurrence)
    except (TypeError, ValueError) as exc:
        raise ValueError("occurrence must be a non-negative integer") from exc
    if ordinal < 0:
        raise ValueError("occurrence must be a non-negative integer")
    seed = json.dumps(
        {
            "turn_id": turn,
            "tool_name": name,
            "arguments_hash": argument_hash,
            "occurrence": ordinal,
        },
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return "tool-logical:%s" % hashlib.sha256(seed).hexdigest()


@dataclass(frozen=True)
class ToolIntent:
    id: str
    run_id: str
    turn_id: str
    tool_call_id: str
    tool_name: str
    arguments: dict[str, Any]
    arguments_hash: str
    capability_hash: str
    idempotency_key: str
    replay_policy: str
    state: str
    logical_idempotency_key: str = ""
    effect: dict[str, Any] | None = None
    settlement: dict[str, Any] | None = None
    error: str | None = None
    created_at: str = ""
    updated_at: str = ""
    settled_at: str | None = None


@dataclass(frozen=True)
class ToolOutcome:
    """Normalized result returned by one Tool effect.

    ``output`` is deliberately a bounded, provider-neutral value.  Large or
    sensitive values should be represented by ``receipt``/``reference`` and
    persisted by the Tool itself rather than copied into the event log.
    """

    success: bool
    output: str = ""
    output_hash: str = ""
    effect_status: str = ToolEffectStatus.APPLIED.value
    error: str | None = None
    error_category: str | None = None
    receipt: dict[str, Any] | None = None
    reference: str | None = None
    metadata: dict[str, Any] | None = None
    duration_ms: float | None = None

    def to_dict(self) -> dict[str, Any]:
        result: dict[str, Any] = {
            "success": bool(self.success),
            "output": self.output,
            "output_hash": self.output_hash or text_hash(self.output),
            "effect_status": str(self.effect_status or ToolEffectStatus.UNKNOWN.value),
        }
        if self.error:
            result["error"] = self.error
        if self.error_category:
            result["error_category"] = self.error_category
        if self.receipt is not None:
            result["receipt"] = dict(self.receipt)
        if self.reference:
            result["reference"] = self.reference
        if self.metadata:
            result["metadata"] = dict(self.metadata)
        if self.duration_ms is not None:
            result["duration_ms"] = round(float(self.duration_ms), 2)
        return result


class ToolIntentPersistence(Protocol):
    """Minimal Store surface consumed by :class:`ToolRuntime`.

    A Protocol keeps the Harness adapter independent from SQLite and lets
    benchmark/fake stores implement the same reliability contract.
    """

    def create_tool_intent(self, **kwargs: Any) -> dict[str, Any]: ...

    def begin_tool_effect(self, intent_id: str, **kwargs: Any) -> dict[str, Any]: ...

    def settle_tool_intent(self, intent_id: str, outcome: Mapping[str, Any], **kwargs: Any) -> dict[str, Any]: ...

    def mark_tool_effect_unknown(self, intent_id: str, **kwargs: Any) -> dict[str, Any]: ...


def text_hash(value: Any) -> str:
    """Hash a bounded textual representation for receipts and deduplication."""

    if value is None:
        value = ""
    if not isinstance(value, str):
        value = json.dumps(value, ensure_ascii=False, sort_keys=True, default=str, separators=(",", ":"))
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def replay_policy_for_tool(policy: Mapping[str, Any] | None) -> str:
    """Derive a conservative replay policy from a trusted Tool policy.

    Read-only calls are safe to repeat.  Declared idempotent calls rely on the
    downstream system enforcing that property.  Any other side-effecting call
    defaults to ``never`` until a Tool explicitly opts into verification.
    """

    if policy is None:
        values: dict[str, Any] = {}
    elif hasattr(policy, "to_dict"):
        values = dict(policy.to_dict())
    else:
        values = dict(policy)
    explicit = values.get("replay_policy")
    if explicit:
        return validate_replay_policy(str(explicit))
    if bool(values.get("read_only")):
        return ReplayPolicy.SAFE.value
    if bool(values.get("idempotent")):
        return ReplayPolicy.DOWNSTREAM_IDEMPOTENT.value
    if bool(values.get("requires_verification_before_retry")):
        return ReplayPolicy.VERIFY_BEFORE_RETRY.value
    return ReplayPolicy.NEVER.value


def assess_replay(
    intent: Mapping[str, Any],
    *,
    verifier: Callable[[Mapping[str, Any]], Any] | None = None,
    operator_confirmed: bool = False,
) -> ReplayAssessment:
    """Apply the replay policy to one reconciled Tool intent.

    This is deliberately a gate, not an automatic side-effect executor.  A
    retry may proceed only after the historical effect is settled and the
    policy-specific evidence is sufficient.
    """

    policy = str(intent.get("replay_policy") or ReplayPolicy.NEVER.value)
    effect_status = str((intent.get("settlement") or {}).get("effect_status") or "")
    if str(intent.get("state") or "") != "settled":
        return ReplayAssessment(
            ReplayDecision.DENY.value,
            "Tool intent is not settled",
            policy,
            effect_status,
        )
    if effect_status == ToolEffectStatus.APPLIED.value:
        if policy == ReplayPolicy.SAFE.value:
            return ReplayAssessment(
                ReplayDecision.ALLOW.value,
                "The previous Tool effect is safe to repeat under its replay policy",
                policy,
                effect_status,
            )
        if policy == ReplayPolicy.DOWNSTREAM_IDEMPOTENT.value:
            evidence = _downstream_idempotency_evidence(intent)
            if evidence:
                return ReplayAssessment(
                    ReplayDecision.ALLOW.value,
                    "The downstream system recorded an enforced idempotency key",
                    policy,
                    effect_status,
                    evidence,
                )
            return ReplayAssessment(
                ReplayDecision.REQUIRE_VERIFICATION.value,
                "Downstream idempotency has not been proven by settlement evidence",
                policy,
                effect_status,
            )
        return ReplayAssessment(
            ReplayDecision.DENY.value,
            "The previous Tool effect was applied",
            policy,
            effect_status,
        )
    if effect_status not in {
        ToolEffectStatus.NOT_APPLIED.value,
        ToolEffectStatus.FAILED.value,
        ToolEffectStatus.CANCELLED.value,
    }:
        return ReplayAssessment(
            ReplayDecision.DENY.value,
            "Tool effect status is not safe to replay",
            policy,
            effect_status,
        )
    settlement = intent.get("settlement")
    if (
        policy == ReplayPolicy.VERIFY_BEFORE_RETRY.value
        and isinstance(settlement, Mapping)
        and settlement.get("reconciled") is True
    ):
        return ReplayAssessment(
            ReplayDecision.ALLOW.value,
            "The Tool effect was explicitly reconciled as absent",
            policy,
            effect_status,
            {"reconciled": True},
        )
    if policy == ReplayPolicy.VERIFY_BEFORE_RETRY.value:
        if verifier is None:
            return ReplayAssessment(
                ReplayDecision.REQUIRE_VERIFICATION.value,
                "This Tool requires a replay verifier",
                policy,
                effect_status,
            )
        try:
            result = verifier(intent)
        except Exception as exc:  # pragma: no cover - defensive fail-closed path
            return ReplayAssessment(
                ReplayDecision.REQUIRE_VERIFICATION.value,
                "Replay verifier failed",
                policy,
                effect_status,
                {"error": str(exc) or type(exc).__name__},
            )
        disposition, evidence = normalize_replay_verifier_result(result)
        if disposition != ToolEffectStatus.NOT_APPLIED.value:
            return ReplayAssessment(
                ReplayDecision.DENY.value,
                "Replay verifier did not prove that the effect is absent",
                policy,
                effect_status,
                evidence,
            )
        return ReplayAssessment(
            ReplayDecision.ALLOW.value,
            "Replay verifier confirmed that the effect is absent",
            policy,
            effect_status,
            evidence,
        )
    if policy == ReplayPolicy.NEVER.value and not operator_confirmed:
        return ReplayAssessment(
            ReplayDecision.REQUIRE_VERIFICATION.value,
            "Operator confirmation is required for a never-replay Tool",
            policy,
            effect_status,
        )
    if policy not in {
        ReplayPolicy.SAFE.value,
        ReplayPolicy.DOWNSTREAM_IDEMPOTENT.value,
        ReplayPolicy.NEVER.value,
    }:
        return ReplayAssessment(
            ReplayDecision.DENY.value,
            "Unsupported replay policy",
            policy,
            effect_status,
        )
    return ReplayAssessment(
        ReplayDecision.ALLOW.value,
        "Tool effect is reconciled and replay policy permits retry",
        policy,
        effect_status,
    )


def normalize_tool_outcome(value: Any, *, started_at: float | None = None) -> ToolOutcome:
    """Normalize a Tool return value without assuming a provider SDK type."""

    duration_ms = None if started_at is None else (time.perf_counter() - started_at) * 1_000
    if isinstance(value, ToolOutcome):
        if value.duration_ms is not None or duration_ms is None:
            return value
        return ToolOutcome(**{**value.__dict__, "duration_ms": duration_ms})
    if isinstance(value, Mapping):
        output = value.get("output", value.get("result", ""))
        success = value.get("success")
        if success is None:
            success = not bool(value.get("error"))
        effect_status = str(
            value.get("effect_status")
            or (ToolEffectStatus.APPLIED.value if success else ToolEffectStatus.FAILED.value)
        )
        return ToolOutcome(
            success=bool(success),
            output="" if output is None else str(output),
            output_hash=str(value.get("output_hash") or ""),
            effect_status=effect_status,
            error=str(value.get("error")) if value.get("error") is not None else None,
            error_category=(
                str(value.get("error_category")) if value.get("error_category") is not None else None
            ),
            receipt=value.get("receipt") if isinstance(value.get("receipt"), dict) else None,
            reference=str(value.get("reference")) if value.get("reference") is not None else None,
            metadata=value.get("metadata") if isinstance(value.get("metadata"), dict) else None,
            duration_ms=float(value.get("duration_ms")) if value.get("duration_ms") is not None else duration_ms,
        )
    output = "" if value is None else str(value)
    return ToolOutcome(
        success=True,
        output=output,
        output_hash=text_hash(output),
        effect_status=ToolEffectStatus.APPLIED.value,
        duration_ms=duration_ms,
    )


def outcome_from_exception(
    exc: BaseException,
    *,
    started_at: float | None = None,
    effect_status: str = ToolEffectStatus.UNKNOWN.value,
    error_category: str = "tool_error",
) -> ToolOutcome:
    """Turn an exception into a safe, structured Tool outcome."""

    duration_ms = None if started_at is None else (time.perf_counter() - started_at) * 1_000
    return ToolOutcome(
        success=False,
        output="",
        effect_status=effect_status,
        error=str(exc) or type(exc).__name__,
        error_category=error_category,
        duration_ms=duration_ms,
    )


def effect_status_for_exception(
    *,
    effect_started: bool,
    policy: Mapping[str, Any] | None = None,
) -> str:
    """Classify a Tool exception from trusted policy and execution phase."""

    if not effect_started:
        return ToolEffectStatus.NOT_APPLIED.value
    if bool((policy or {}).get("read_only")):
        return ToolEffectStatus.FAILED.value
    return ToolEffectStatus.UNKNOWN.value


class ToolRuntime:
    """Durable intent/effect/settlement adapter around one Tool call.

    ``invoke`` is optional convenience for runtimes that own the actual Tool
    call.  The Agents SDK integration uses the individual phase methods so an
    intent can be persisted from a ``tool_started`` event before the SDK asks
    the Tool to perform its effect.
    """

    def __init__(
        self,
        persistence: ToolIntentPersistence,
        *,
        run_id: str,
        turn_id: str | None = None,
        capability_hash: str = "",
        cancel_requested: Callable[[], bool] | None = None,
    ):
        self.persistence = persistence
        self.run_id = str(run_id)
        self.turn_id = str(turn_id or "") or None
        self.capability_hash = str(capability_hash or "")
        self._cancel_requested = cancel_requested
        # A provider callback may omit the call id, so identical calls are
        # matched FIFO by (tool, arguments_hash).  Keep a queue rather than a
        # single value: two equal calls must never steal one another's intent.
        self._pending: dict[tuple[str, str], list[dict[str, Any]]] = {}
        self._pending_by_call_id: dict[str, dict[str, Any]] = {}

    def prepare_intent(
        self,
        *,
        tool_call_id: str,
        tool_name: str,
        arguments: Mapping[str, Any] | None,
        replay_policy: str | ReplayPolicy = ReplayPolicy.NEVER,
        policy: Mapping[str, Any] | None = None,
        logical_idempotency_key: str | None = None,
        event_payload: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        resolved_policy = validate_replay_policy(replay_policy)
        if resolved_policy == ReplayPolicy.NEVER.value and policy is not None:
            resolved_policy = replay_policy_for_tool(policy)
        intent = self.persistence.create_tool_intent(
            run_id=self.run_id,
            turn_id=self.turn_id,
            tool_call_id=str(tool_call_id),
            tool_name=str(tool_name),
            arguments=dict(arguments or {}),
            capability_hash=self.capability_hash,
            replay_policy=resolved_policy,
            logical_idempotency_key=logical_idempotency_key,
            event_payload=dict(event_payload or {}),
        )
        key = (str(tool_name), arguments_hash(arguments))
        queue = self._pending.setdefault(key, [])
        if not any(str(item.get("id") or "") == str(intent.get("id") or "") for item in queue):
            queue.append(dict(intent))
        self._pending_by_call_id[str(intent.get("tool_call_id") or "")] = dict(intent)
        return intent

    def lookup_intent(
        self,
        *,
        tool_name: str,
        arguments: Mapping[str, Any] | None,
        tool_call_id: str | None = None,
    ) -> dict[str, Any] | None:
        """Return the intent reserved for a provider callback, if present."""

        if tool_call_id:
            return self._pending_by_call_id.get(str(tool_call_id))
        key = (str(tool_name), arguments_hash(arguments))
        queue = self._pending.get(key) or []
        if not queue:
            return None
        # Claim the oldest reservation for this provider callback.  Settlement
        # removes it from any remaining queue as an idempotent cleanup.
        intent = queue.pop(0)
        if not queue:
            self._pending.pop(key, None)
        return intent

    def begin_effect(self, intent_id: str, *, metadata: Mapping[str, Any] | None = None) -> dict[str, Any]:
        if self._cancel_requested is not None and self._cancel_requested():
            raise RuntimeError("Tool effect cancelled before it started")
        return self.persistence.begin_tool_effect(intent_id, metadata=dict(metadata or {}))

    def settle(
        self,
        intent_id: str,
        outcome: ToolOutcome | Mapping[str, Any] | Any,
        *,
        event_payload: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        normalized = normalize_tool_outcome(outcome)
        result = self.persistence.settle_tool_intent(
            intent_id,
            normalized.to_dict(),
            event_payload=dict(event_payload or {}),
        )
        self._remove_pending(intent_id)
        return result

    def mark_effect_unknown(self, intent_id: str, *, reason: str = "effect_unknown") -> dict[str, Any]:
        result = self.persistence.mark_tool_effect_unknown(intent_id, reason=reason)
        self._remove_pending(intent_id)
        return result

    def _remove_pending(self, intent_id: str) -> None:
        removed_call_ids = {
            call_id
            for call_id, item in self._pending_by_call_id.items()
            if str(item.get("id") or "") == str(intent_id)
        }
        for call_id in removed_call_ids:
            self._pending_by_call_id.pop(call_id, None)
        remaining: dict[tuple[str, str], list[dict[str, Any]]] = {}
        for key, queue in self._pending.items():
            filtered = [
                item for item in queue if str(item.get("id") or "") != str(intent_id)
            ]
            if filtered:
                remaining[key] = filtered
        self._pending = remaining

    def invoke(
        self,
        *,
        tool_call_id: str,
        tool_name: str,
        arguments: Mapping[str, Any] | None,
        executor: Callable[..., Any],
        replay_policy: str | ReplayPolicy = ReplayPolicy.NEVER,
        policy: Mapping[str, Any] | None = None,
        logical_idempotency_key: str | None = None,
    ) -> ToolOutcome:
        intent = self.prepare_intent(
            tool_call_id=tool_call_id,
            tool_name=tool_name,
            arguments=arguments,
            replay_policy=replay_policy,
            policy=policy,
            logical_idempotency_key=logical_idempotency_key,
        )
        intent_id = str(intent["id"])
        started_at = time.perf_counter()
        effect_started = False
        try:
            self.begin_effect(intent_id)
            effect_started = True
            value = executor(**dict(arguments or {}))
            outcome = normalize_tool_outcome(value, started_at=started_at)
        except Exception as exc:  # pragma: no cover - exercised through adapter tests
            outcome = outcome_from_exception(
                exc,
                started_at=started_at,
                effect_status=effect_status_for_exception(
                    effect_started=effect_started,
                    policy=policy,
                ),
            )
        self.settle(intent_id, outcome)
        return outcome


def validate_replay_policy(policy: str | ReplayPolicy) -> str:
    value = policy.value if isinstance(policy, ReplayPolicy) else str(policy or "").strip()
    if value not in REPLAY_POLICIES:
        raise ValueError("Unsupported replay_policy: %s" % value)
    return value


__all__ = [
    "ReplayAssessment",
    "ReplayDecision",
    "ReplayPolicy",
    "REPLAY_POLICIES",
    "ToolIntent",
    "ToolEffectStatus",
    "ToolOutcome",
    "ToolIntentPersistence",
    "ToolRuntime",
    "ToolIntentState",
    "arguments_hash",
    "assess_replay",
    "canonical_arguments",
    "effect_status_for_exception",
    "idempotency_key",
    "logical_idempotency_key",
    "normalize_replay_verifier_result",
    "normalize_tool_outcome",
    "outcome_from_exception",
    "replay_policy_for_tool",
    "text_hash",
    "validate_replay_policy",
]
