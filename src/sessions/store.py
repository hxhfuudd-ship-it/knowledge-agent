"""SQLite persistence for desktop Agent conversations and durable runs."""

import json
import sqlite3
import threading
import uuid
from collections import defaultdict
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional, Sequence, Tuple

from ..harness.event_projector import (
    CANONICAL_EVENT_SCHEMA_VERSION,
    canonical_event_from_row,
    canonicalize_legacy_event,
    legacy_event_type,
    project_v1_event,
)
from ..harness.state_machine import (
    RunStatus,
    RunStateError,
    normalize_run_status,
    project_v1_run_status,
    validate_transition,
)
from ..harness.tool_runtime import (
    ReplayPolicy,
    ToolEffectStatus,
    arguments_hash,
    canonical_arguments,
    idempotency_key,
    logical_idempotency_key as build_logical_idempotency_key,
    replay_policy_for_tool,
    text_hash,
    validate_replay_policy,
)
from .migrations import MigrationError, MigrationResult, run_migrations


TERMINAL_RUN_STATUSES = {"completed", "failed", "cancelled"}

# ``runs.status`` remains the v1-compatible storage column for now.  The
# canonical lifecycle is projected from that column plus ``cancel_requested``
# and structured failure details; this lets us add ``cancelling`` and
# ``interrupted`` semantics without breaking the existing SQLite CHECK or v1
# wire shape during the strangler migration.


class StoreNotFound(LookupError):
    pass


class InvalidState(RuntimeError):
    pass


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def new_id(prefix: str) -> str:
    return "%s_%s" % (prefix, uuid.uuid4().hex)


def _json_dump(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), default=str)


def _json_load(value: Optional[str], fallback: Any) -> Any:
    if not value:
        return fallback
    try:
        return json.loads(value)
    except json.JSONDecodeError:
        return fallback


_CANONICAL_ITEM_TYPES = {
    "user_message",
    "agent_message",
    "tool_call",
    "approval_request",
    "source",
    "artifact",
}


def _canonical_item_id(turn_id: str, run_id: Optional[str], item_type: str, external_id: str) -> str:
    seed = "%s/%s/%s/%s" % (turn_id, run_id or "", item_type, external_id)
    return "item_%s" % uuid.uuid5(uuid.NAMESPACE_URL, seed).hex


def _canonical_turn_status(run_status: str) -> str:
    return {
        "queued": "queued",
        "running": "in_progress",
        "requires_action": "waiting_for_approval",
        "completed": "completed",
        "failed": "failed",
        "cancelled": "cancelled",
    }.get(run_status, "queued")


class SessionStore:
    """Small repository layer with one SQLite connection per operation."""

    def __init__(self, database_path: str):
        self.database_path = str(database_path)
        self._initialized = False
        self._initialize_lock = threading.Lock()
        self.migration_result: Optional[MigrationResult] = None

    def initialize(self) -> None:
        if self._initialized:
            return
        with self._initialize_lock:
            if self._initialized:
                return
            database_file: Optional[Path] = None
            existing_file = False
            if self.database_path != ":memory:":
                database_file = Path(self.database_path).expanduser().resolve()
                database_file.parent.mkdir(parents=True, exist_ok=True)
                existing_file = database_file.is_file() and database_file.stat().st_size > 0
            try:
                with self._connect() as connection:
                    self.migration_result = run_migrations(
                        connection,
                        database_path=database_file,
                        existing_file=existing_file,
                    )
                    self._ensure_tool_intent_schema(connection)
            except MigrationError:
                raise
            except sqlite3.Error as exc:
                raise MigrationError("Could not initialize the SQLite database: %s" % exc) from exc
            self._initialized = True

    @staticmethod
    def _ensure_tool_intent_schema(connection: sqlite3.Connection) -> None:
        """Ensure the additive Tool intent columns exist on already-v3 DBs.

        ``tool_intents`` was introduced in the canonical v3 migration.  The
        reserved ``item_id`` column was added later without bumping the public
        schema version so old user databases remain compatible with the
        existing migration contract.
        """

        tables = {
            str(row[0])
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            ).fetchall()
        }
        if "tool_intents" not in tables:
            connection.execute(
                """
                CREATE TABLE tool_intents (
                    id TEXT PRIMARY KEY,
                    run_id TEXT NOT NULL REFERENCES runs(id) ON DELETE CASCADE,
                    turn_id TEXT NOT NULL REFERENCES turns(id) ON DELETE CASCADE,
                    item_id TEXT REFERENCES items(id) ON DELETE SET NULL,
                    tool_call_id TEXT NOT NULL,
                    tool_name TEXT NOT NULL,
                    arguments_json TEXT NOT NULL DEFAULT '{}',
                    arguments_hash TEXT NOT NULL,
                    capability_hash TEXT NOT NULL DEFAULT '',
                    idempotency_key TEXT NOT NULL UNIQUE,
                    logical_idempotency_key TEXT,
                    replay_policy TEXT NOT NULL CHECK (
                        replay_policy IN ('safe', 'downstream_idempotent',
                                          'verify_before_retry', 'never')
                    ),
                    state TEXT NOT NULL CHECK (
                        state IN ('intent', 'effect', 'settled', 'effect_unknown')
                    ),
                    effect_json TEXT,
                    settlement_json TEXT,
                    error TEXT,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    settled_at TEXT,
                    UNIQUE(run_id, tool_call_id)
                )
                """
            )
        else:
            columns = {
                str(row[1]) for row in connection.execute("PRAGMA table_info(tool_intents)").fetchall()
            }
            if "item_id" not in columns:
                connection.execute(
                    "ALTER TABLE tool_intents ADD COLUMN item_id TEXT REFERENCES items(id) ON DELETE SET NULL"
                )
            if "logical_idempotency_key" not in columns:
                connection.execute(
                    "ALTER TABLE tool_intents ADD COLUMN logical_idempotency_key TEXT"
                )
        SessionStore._backfill_tool_intent_logical_keys(connection)
        connection.execute(
            "CREATE INDEX IF NOT EXISTS idx_tool_intents_run_created "
            "ON tool_intents(run_id, created_at, id)"
        )
        connection.execute(
            "CREATE INDEX IF NOT EXISTS idx_tool_intents_state "
            "ON tool_intents(state, updated_at)"
        )
        connection.execute(
            "CREATE INDEX IF NOT EXISTS idx_tool_intents_item_id "
            "ON tool_intents(item_id)"
        )
        connection.execute(
            "CREATE INDEX IF NOT EXISTS idx_tool_intents_logical_key "
            "ON tool_intents(turn_id, logical_idempotency_key)"
        )
        SessionStore._backfill_tool_intent_items(connection)

    @staticmethod
    def _backfill_tool_intent_logical_keys(connection: sqlite3.Connection) -> None:
        """Backfill stable logical keys without preserving legacy Attempt keys.

        Early v3 databases did not have ``logical_idempotency_key``.  The
        first compatibility migration copied the per-Attempt key into the new
        column, which would make a retry look like a different downstream
        operation.  Treat those values as legacy and derive the key from the
        canonical Turn, Tool, arguments, and operation occurrence instead.

        Retry rows inherit the matching occurrence from their source Attempt;
        independent root Attempts receive distinct occurrence ordinals within
        the Turn.  Already-generated ``tool-logical:`` keys are left intact.
        """

        rows = connection.execute(
            """
            SELECT ti.id, ti.run_id, ti.turn_id, ti.tool_name, ti.arguments_hash,
                   ti.idempotency_key, ti.logical_idempotency_key, ti.created_at,
                   r.retry_of_run_id
            FROM tool_intents ti
            JOIN runs r ON r.id = ti.run_id
            ORDER BY ti.created_at ASC, ti.id ASC
            """
        ).fetchall()
        if not rows:
            return

        by_id = {str(row["id"]): row for row in rows}
        by_run_group: dict[tuple[str, str, str], list[sqlite3.Row]] = defaultdict(list)
        root_group: dict[tuple[str, str, str], list[sqlite3.Row]] = defaultdict(list)
        for row in rows:
            group = (
                str(row["run_id"]),
                str(row["tool_name"]),
                str(row["arguments_hash"]),
            )
            by_run_group[group].append(row)
            if not str(row["retry_of_run_id"] or "").strip():
                root_group[
                    (
                        str(row["turn_id"]),
                        str(row["tool_name"]),
                        str(row["arguments_hash"]),
                    )
                ].append(row)

        occurrence_by_id: dict[str, int] = {}
        for group_rows in by_run_group.values():
            for occurrence, row in enumerate(group_rows):
                occurrence_by_id[str(row["id"])] = occurrence

        root_ordinal_by_id: dict[str, int] = {}
        for group_rows in root_group.values():
            for ordinal, row in enumerate(group_rows):
                root_ordinal_by_id[str(row["id"])] = ordinal

        memo: dict[str, str] = {}
        resolving: set[str] = set()

        def resolve(row_id: str) -> str:
            if row_id in memo:
                return memo[row_id]
            row = by_id[row_id]
            logical = str(row["logical_idempotency_key"] or "").strip()
            per_attempt = str(row["idempotency_key"] or "").strip()
            is_legacy = (
                not logical
                or logical == per_attempt
                or (logical.startswith("tool:") and not logical.startswith("tool-logical:"))
            )
            if not is_legacy:
                memo[row_id] = logical
                return logical
            if row_id in resolving:
                # A malformed retry graph is handled by migrations elsewhere;
                # keep this backfill deterministic instead of recursing forever.
                return ""
            resolving.add(row_id)
            occurrence = occurrence_by_id.get(row_id, 0)
            inherited = ""
            source_run_id = str(row["retry_of_run_id"] or "").strip()
            if source_run_id:
                source_rows = by_run_group.get(
                    (source_run_id, str(row["tool_name"]), str(row["arguments_hash"])),
                    [],
                )
                if occurrence < len(source_rows):
                    inherited = resolve(str(source_rows[occurrence]["id"]))
            if inherited:
                resolved = inherited
            else:
                turn_group = (
                    str(row["turn_id"]),
                    str(row["tool_name"]),
                    str(row["arguments_hash"]),
                )
                ordinal = root_ordinal_by_id.get(row_id)
                if ordinal is None:
                    # A legacy database can contain a dangling retry source;
                    # use the deterministic in-Run occurrence as a safe
                    # fallback rather than copying a provider call ID.
                    ordinal = occurrence
                resolved = build_logical_idempotency_key(
                    turn_group[0],
                    turn_group[1],
                    turn_group[2],
                    occurrence=ordinal,
                )
            resolving.remove(row_id)
            memo[row_id] = resolved
            return resolved

        for row in rows:
            row_id = str(row["id"])
            logical = str(row["logical_idempotency_key"] or "").strip()
            per_attempt = str(row["idempotency_key"] or "").strip()
            is_legacy = (
                not logical
                or logical == per_attempt
                or (logical.startswith("tool:") and not logical.startswith("tool-logical:"))
            )
            if not is_legacy:
                continue
            resolved = resolve(row_id)
            if resolved:
                connection.execute(
                    "UPDATE tool_intents SET logical_idempotency_key = ? WHERE id = ?",
                    (resolved, row_id),
                )

    @staticmethod
    def _backfill_tool_intent_items(connection: sqlite3.Connection) -> None:
        """Restore canonical Tool Items for v3 databases created pre-item_id."""

        rows = connection.execute(
            """
            SELECT ti.*, r.thread_id
            FROM tool_intents ti
            JOIN runs r ON r.id = ti.run_id
            WHERE ti.item_id IS NULL
            ORDER BY ti.created_at ASC, ti.id ASC
            """
        ).fetchall()
        for row in rows:
            state = str(row["state"])
            settlement = _json_load(row["settlement_json"], None)
            effect = _json_load(row["effect_json"], None)
            if state == "effect":
                status = "effect"
            elif state == "effect_unknown":
                status = "effect_unknown"
            elif state == "settled":
                if isinstance(settlement, dict) and str(settlement.get("effect_status")) == ToolEffectStatus.CANCELLED.value:
                    status = "cancelled"
                elif isinstance(settlement, dict) and bool(settlement.get("success")):
                    status = "completed"
                else:
                    status = "failed"
            else:
                status = "intent"
            payload: Dict[str, Any] = {
                "tool_call_id": row["tool_call_id"],
                "tool": row["tool_name"],
                "name": row["tool_name"],
                "input": _json_load(row["arguments_json"], {}),
                "status": status,
                "state": state,
                "arguments_hash": row["arguments_hash"],
                "capability_hash": row["capability_hash"],
                "idempotency_key": row["idempotency_key"],
                "logical_idempotency_key": (
                    row["logical_idempotency_key"]
                    if "logical_idempotency_key" in row.keys()
                    else row["idempotency_key"]
                ),
                "replay_policy": row["replay_policy"],
            }
            if isinstance(effect, dict):
                payload["effect"] = effect
            if isinstance(settlement, dict):
                payload["settlement"] = settlement
            item_id = SessionStore._upsert_item_row(
                connection,
                turn_id=str(row["turn_id"]),
                thread_id=str(row["thread_id"]),
                run_id=str(row["run_id"]),
                item_type="tool_call",
                external_id=str(row["tool_call_id"]),
                status=status,
                payload=payload,
                created_at=str(row["created_at"]),
            )
            connection.execute(
                "UPDATE tool_intents SET item_id = ?, updated_at = updated_at WHERE id = ?",
                (item_id, row["id"]),
            )

    @staticmethod
    def _canonical_run_status_from_row(row: sqlite3.Row) -> RunStatus:
        """Project one v1 SQLite row into the canonical lifecycle state."""

        result = _json_load(row["result_json"], {}) if "result_json" in row.keys() else {}
        return project_v1_run_status(
            {
                "status": row["status"],
                "cancel_requested": row["cancel_requested"] if "cancel_requested" in row.keys() else 0,
                "result": result if isinstance(result, dict) else {},
                "error": row["error"] if "error" in row.keys() else None,
            }
        )

    @staticmethod
    def _legacy_storage_for_status(status: RunStatus) -> tuple[str, int]:
        """Map a canonical state to the compatibility SQLite columns."""

        if status is RunStatus.QUEUED:
            return "queued", 0
        if status is RunStatus.IN_PROGRESS:
            return "running", 0
        if status is RunStatus.WAITING_FOR_APPROVAL:
            return "requires_action", 0
        if status is RunStatus.CANCELLING:
            return "running", 1
        if status is RunStatus.INTERRUPTED:
            # v1 has no interrupted value.  Structured effect-unknown details
            # in ``result_json`` make the canonical projection unambiguous.
            return "failed", 0
        if status is RunStatus.COMPLETED:
            return "completed", 0
        if status is RunStatus.FAILED:
            return "failed", 0
        if status is RunStatus.CANCELLED:
            return "cancelled", 1
        raise InvalidState("Unsupported canonical Run status: %s" % status)

    @classmethod
    def _transition_run_in_connection(
        cls,
        connection: sqlite3.Connection,
        run_id: str,
        target: RunStatus | str,
        *,
        stored_status: Optional[str] = None,
        stored_cancel_requested: Optional[int] = None,
        updates: Optional[Dict[str, Any]] = None,
    ) -> sqlite3.Row:
        """Compare-and-set one Run lifecycle state inside an open transaction.

        The canonical state is validated before touching storage.  The SQL
        predicate includes the raw v1 status and cancellation bit so a stale
        worker cannot overwrite a newer completion/cancellation decision.
        """

        row = connection.execute("SELECT * FROM runs WHERE id = ?", (run_id,)).fetchone()
        if not row:
            raise StoreNotFound("Run not found")
        current = cls._canonical_run_status_from_row(row)
        target_status = normalize_run_status(target)
        try:
            validate_transition(current, target_status)
        except RunStateError as exc:
            raise InvalidState(str(exc)) from exc

        raw_status, raw_cancel = cls._legacy_storage_for_status(target_status)
        if stored_status is not None:
            raw_status = str(stored_status)
        if stored_cancel_requested is not None:
            raw_cancel = 1 if stored_cancel_requested else 0

        values: Dict[str, Any] = {
            "status": raw_status,
            "cancel_requested": raw_cancel,
            "updated_at": utc_now(),
        }
        if updates:
            values.update(updates)
        assignments = ", ".join("%s = ?" % key for key in values)
        params = list(values.values()) + [run_id, row["status"], int(row["cancel_requested"] or 0)]
        cursor = connection.execute(
            "UPDATE runs SET %s WHERE id = ? AND status = ? AND cancel_requested = ?" % assignments,
            tuple(params),
        )
        if cursor.rowcount != 1:
            latest = connection.execute("SELECT * FROM runs WHERE id = ?", (run_id,)).fetchone()
            if not latest:
                raise StoreNotFound("Run not found")
            latest_status = cls._canonical_run_status_from_row(latest)
            if latest_status is target_status:
                return latest
            raise InvalidState(
                "Run state changed concurrently: expected %s, found %s"
                % (current.value, latest_status.value)
            )
        return connection.execute("SELECT * FROM runs WHERE id = ?", (run_id,)).fetchone()

    def transition_run(
        self,
        run_id: str,
        target: RunStatus | str,
        *,
        expected: Optional[RunStatus | str] = None,
        event_type: str = "run.status",
    ) -> Dict[str, Any]:
        """Public CAS transition primitive for Harness and conformance tests."""

        self.initialize()
        target_status = normalize_run_status(target)
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute("SELECT * FROM runs WHERE id = ?", (run_id,)).fetchone()
            if not row:
                raise StoreNotFound("Run not found")
            current = self._canonical_run_status_from_row(row)
            if expected is not None:
                expected_status = normalize_run_status(expected)
                if current is not expected_status:
                    raise InvalidState(
                        "Run state precondition failed: expected %s, found %s"
                        % (expected_status.value, current.value)
                    )
            updated = self._transition_run_in_connection(connection, run_id, target_status)
            if current is not target_status:
                raw_status, _raw_cancel = self._legacy_storage_for_status(target_status)
                turn_status = {
                    RunStatus.QUEUED: "queued",
                    RunStatus.IN_PROGRESS: "in_progress",
                    RunStatus.WAITING_FOR_APPROVAL: "waiting_for_approval",
                    RunStatus.CANCELLING: "in_progress",
                    RunStatus.INTERRUPTED: "failed",
                    RunStatus.COMPLETED: "completed",
                    RunStatus.FAILED: "failed",
                    RunStatus.CANCELLED: "cancelled",
                }[target_status]
                transition_time = utc_now()
                connection.execute(
                    "UPDATE turns SET status = ?, updated_at = ?, completed_at = ? WHERE id = ?",
                    (
                        turn_status,
                        transition_time,
                        transition_time if target_status in {
                            RunStatus.INTERRUPTED,
                            RunStatus.COMPLETED,
                            RunStatus.FAILED,
                            RunStatus.CANCELLED,
                        } else None,
                        updated["turn_id"],
                    ),
                )
                self._insert_event(
                    connection,
                    run_id,
                    event_type,
                    {"status": raw_status, "canonical_status": target_status.value},
                    transition_time,
                )
        return self.get_run(run_id)

    def apply_reducer_actions(
        self,
        run_id: str,
        actions: Sequence[Any],
        *,
        identity: Optional[Dict[str, Any]] = None,
    ) -> bool:
        """Apply one Runtime Event's reduced actions in one SQLite transaction.

        ``EventReducer`` is pure; this method is the sole persistence boundary
        for its output.  Keeping the action batch inside one ``BEGIN
        IMMEDIATE`` prevents a trace/event write from committing while the
        corresponding terminal Item or Run update fails.
        """

        # Lazy import avoids making the persistence layer depend on the
        # reducer at module import time (the reducer already imports contracts
        # from the Harness package).
        from ..harness.event_reducer import (
            AddArtifactAction,
            AppendEventAction,
            CompleteRunAction,
            FailRunAction,
            IgnoreAction,
            PauseForApprovalsAction,
        )

        self.initialize()
        action_list = tuple(actions)
        identity = dict(identity or {})
        terminal = False
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            for action in action_list:
                if isinstance(action, AppendEventAction):
                    payload = dict(action.payload)
                    if action.event_type == "trace.updated":
                        payload = {**payload, **identity}
                    if action.event_type == "tool.started":
                        call_id = str(payload.get("tool_call_id") or payload.get("id") or "").strip()
                        tool_name = str(payload.get("tool") or payload.get("name") or "").strip()
                        if call_id and tool_name and tool_name != "activate_skill":
                            intent = self._create_tool_intent_in_connection(
                                connection,
                                run_id=run_id,
                                tool_call_id=call_id,
                                tool_name=tool_name,
                                arguments=payload.get("input") if isinstance(payload.get("input"), dict) else {},
                                capability_hash=str(identity.get("execution_snapshot_hash") or ""),
                                replay_policy=replay_policy_for_tool(payload.get("policy") or {}),
                                policy=payload.get("policy") if isinstance(payload.get("policy"), dict) else None,
                                event_payload=payload,
                                now=utc_now(),
                                emit_event=False,
                            )
                            self._begin_tool_effect_in_connection(
                                connection,
                                str(intent["id"]),
                                metadata={"source": "event_reducer", "event_type": action.event_type},
                                now=utc_now(),
                            )
                    elif action.event_type in {"tool.completed", "tool.failed", "tool.cancelled"}:
                        call_id = str(payload.get("tool_call_id") or payload.get("id") or "").strip()
                        intent_row = connection.execute(
                            "SELECT * FROM tool_intents WHERE run_id = ? AND tool_call_id = ?",
                            (run_id, call_id),
                        ).fetchone() if call_id else None
                        if intent_row and str(intent_row["state"]) != "settled":
                            if str(intent_row["state"]) != "effect":
                                raise InvalidState("Tool settlement requires an effect phase")
                            success = action.event_type == "tool.completed" and bool(payload.get("success", True))
                            effect_status = (
                                ToolEffectStatus.CANCELLED.value
                                if action.event_type == "tool.cancelled"
                                else (ToolEffectStatus.APPLIED.value if success else ToolEffectStatus.FAILED.value)
                            )
                            output = self._bounded_tool_output(payload.get("output"))
                            settlement = {
                                "success": success,
                                "output": output,
                                "output_hash": text_hash(output),
                                "effect_status": effect_status,
                                "error": payload.get("error"),
                                "duration_ms": payload.get("duration_ms"),
                            }
                            connection.execute(
                                """
                                UPDATE tool_intents
                                SET state = 'settled', settlement_json = ?, error = ?,
                                    updated_at = ?, settled_at = ?
                                WHERE id = ?
                                """,
                                (
                                    _json_dump(settlement),
                                    str(payload.get("error")) if payload.get("error") else None,
                                    utc_now(),
                                    utc_now(),
                                    intent_row["id"],
                                ),
                            )
                            self._update_tool_item_in_connection(
                                connection,
                                intent_row,
                                status=(
                                    "cancelled"
                                    if effect_status == ToolEffectStatus.CANCELLED.value
                                    else ("completed" if success else "failed")
                                ),
                                payload_updates={"state": "settled", "settlement": settlement},
                                now=utc_now(),
                            )
                            self._insert_event(
                                connection,
                                run_id,
                                "tool.settled",
                                {
                                    "tool_intent_id": intent_row["id"],
                                    "tool_call_id": call_id,
                                    "tool": intent_row["tool_name"],
                                    "status": "completed" if success else "failed",
                                    "settlement": settlement,
                                },
                                utc_now(),
                            )
                    self._insert_event(connection, run_id, action.event_type, payload, utc_now())
                elif isinstance(action, AddArtifactAction):
                    self._add_artifact_in_connection(connection, run_id, action.artifact)
                elif isinstance(action, PauseForApprovalsAction):
                    self._pause_for_approvals_in_connection(
                        connection,
                        run_id,
                        action.items,
                        runtime_state=action.runtime_state,
                    )
                    terminal = True
                elif isinstance(action, CompleteRunAction):
                    result = {**action.result, **identity}
                    if isinstance(result.get("trace"), dict):
                        result["trace"] = {**result["trace"], **identity}
                    completed_message = self._complete_run_in_connection(
                        connection,
                        run_id,
                        action.response,
                        result,
                    )
                    if completed_message is None:
                        raise InvalidState("Run is no longer in progress; terminal action was not applied")
                    terminal = True
                elif isinstance(action, FailRunAction):
                    self._fail_run_in_connection(
                        connection,
                        run_id,
                        action.message,
                        {**action.details, **identity},
                    )
                    terminal = True
                elif isinstance(action, IgnoreAction):
                    continue
                else:  # pragma: no cover - protects the reducer/store contract.
                    raise TypeError("Unsupported reducer action: %r" % (action,))
        return terminal

    def list_plugin_settings(self) -> Dict[str, Dict[str, Any]]:
        """Return persisted Plugin enablement overrides keyed by name."""

        self.initialize()
        with self._connect() as connection:
            rows = connection.execute(
                "SELECT name, enabled, updated_at FROM plugin_settings ORDER BY name ASC"
            ).fetchall()
        return {
            str(row["name"]): {
                "name": str(row["name"]),
                "enabled": bool(row["enabled"]),
                "updated_at": row["updated_at"],
            }
            for row in rows
        }

    def set_plugin_enabled(self, name: str, enabled: bool) -> Dict[str, Any]:
        """Persist a Plugin enablement override."""

        self.initialize()
        now = utc_now()
        record = {"name": str(name), "enabled": bool(enabled), "updated_at": now}
        with self._connect() as connection:
            connection.execute(
                """
                INSERT INTO plugin_settings (name, enabled, updated_at)
                VALUES (?, ?, ?)
                ON CONFLICT(name) DO UPDATE SET enabled = excluded.enabled, updated_at = excluded.updated_at
                """,
                (record["name"], 1 if record["enabled"] else 0, now),
            )
        return record

    def delete_plugin_setting(self, name: str) -> None:
        """Remove a Plugin enablement override, if present."""

        self.initialize()
        with self._connect() as connection:
            connection.execute("DELETE FROM plugin_settings WHERE name = ?", (str(name),))

    def healthcheck(self) -> bool:
        self.initialize()
        with self._connect() as connection:
            row = connection.execute("SELECT 1 AS ok").fetchone()
        return bool(row and row["ok"] == 1)

    def open_project(
        self,
        *,
        root_path: str,
        root_path_key: str,
        root_fingerprint: str,
        display_name: str,
        folder_name: str,
    ) -> Dict[str, Any]:
        """Create or reopen one canonical local-folder Project."""

        self.initialize()
        path = str(root_path).strip()
        path_key = str(root_path_key).strip()
        fingerprint = str(root_fingerprint).strip()
        name = str(display_name).strip() or str(folder_name).strip() or "未命名项目"
        folder = str(folder_name).strip() or name
        if not path or not path_key or not fingerprint:
            raise ValueError("Project root identity is incomplete")
        now = utc_now()
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            existing = connection.execute(
                "SELECT * FROM projects WHERE root_path_key = ?",
                (path_key,),
            ).fetchone()
            if existing:
                changed = str(existing["root_fingerprint"]) != fingerprint
                connection.execute(
                    """
                    UPDATE projects
                    SET root_path = ?, root_fingerprint = ?, folder_name = ?, archived = 0,
                        scan_status = CASE WHEN ? THEN 'stale' ELSE scan_status END,
                        last_error = CASE WHEN ? THEN NULL ELSE last_error END,
                        updated_at = ?, last_opened_at = ?
                    WHERE id = ?
                    """,
                    (path, fingerprint, folder, changed, changed, now, now, existing["id"]),
                )
                project_id = str(existing["id"])
            else:
                project_id = new_id("prj")
                connection.execute(
                    """
                    INSERT INTO projects (
                        id, display_name, root_path, root_path_key, root_fingerprint,
                        folder_name, archived, active_revision_id, scan_status, last_error,
                        created_at, updated_at, last_opened_at
                    ) VALUES (?, ?, ?, ?, ?, ?, 0, NULL, 'idle', NULL, ?, ?, ?)
                    """,
                    (project_id, name, path, path_key, fingerprint, folder, now, now, now),
                )
        return self.get_project(project_id)

    def list_projects(self, include_archived: bool = False) -> List[Dict[str, Any]]:
        self.initialize()
        where = "" if include_archived else "WHERE p.archived = 0"
        with self._connect() as connection:
            rows = connection.execute(
                """
                SELECT p.*,
                       r.status AS revision_status,
                       r.source_fingerprint,
                       r.revision_hash,
                       r.catalog_hash,
                       r.database_path,
                       r.file_count,
                       r.table_count,
                       r.row_count,
                       r.warning_count,
                       r.completed_at AS revision_completed_at
                FROM projects p
                LEFT JOIN project_revisions r ON r.id = p.active_revision_id
                %s
                ORDER BY p.last_opened_at DESC, p.id
                """ % where
            ).fetchall()
        return [self._project_from_row(row) for row in rows]

    def get_project(self, project_id: str) -> Dict[str, Any]:
        self.initialize()
        with self._connect() as connection:
            row = connection.execute(
                """
                SELECT p.*,
                       r.status AS revision_status,
                       r.source_fingerprint,
                       r.revision_hash,
                       r.catalog_hash,
                       r.database_path,
                       r.file_count,
                       r.table_count,
                       r.row_count,
                       r.warning_count,
                       r.completed_at AS revision_completed_at
                FROM projects p
                LEFT JOIN project_revisions r ON r.id = p.active_revision_id
                WHERE p.id = ?
                """,
                (project_id,),
            ).fetchone()
        if not row:
            raise StoreNotFound("Project not found")
        return self._project_from_row(row)

    def update_project(
        self,
        project_id: str,
        *,
        display_name: Optional[str] = None,
        archived: Optional[bool] = None,
    ) -> Dict[str, Any]:
        self.initialize()
        updates: list[str] = []
        params: list[Any] = []
        if display_name is not None:
            updates.append("display_name = ?")
            params.append(display_name.strip() or "未命名项目")
        if archived is not None:
            updates.append("archived = ?")
            params.append(1 if archived else 0)
        if not updates:
            return self.get_project(project_id)
        now = utc_now()
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            if archived:
                active = connection.execute(
                    """
                    SELECT 1 FROM runs r
                    JOIN threads t ON t.id = r.thread_id
                    WHERE t.project_id = ?
                      AND r.status IN ('queued', 'running', 'requires_action')
                    LIMIT 1
                    """,
                    (project_id,),
                ).fetchone()
                if active:
                    raise InvalidState("Project has an active run")
            updates.extend(["updated_at = ?", "last_opened_at = CASE WHEN ? = 0 THEN ? ELSE last_opened_at END"])
            params.extend([now, 0 if archived is False else 1, now])
            params.append(project_id)
            cursor = connection.execute(
                "UPDATE projects SET %s WHERE id = ?" % ", ".join(updates),
                tuple(params),
            )
            if cursor.rowcount != 1:
                raise StoreNotFound("Project not found")
        return self.get_project(project_id)

    def relocate_project(
        self,
        project_id: str,
        *,
        root_path: str,
        root_path_key: str,
        root_fingerprint: str,
        folder_name: str,
    ) -> Dict[str, Any]:
        self.initialize()
        now = utc_now()
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            project = connection.execute("SELECT id FROM projects WHERE id = ?", (project_id,)).fetchone()
            if not project:
                raise StoreNotFound("Project not found")
            active = connection.execute(
                """
                SELECT 1 FROM runs r
                JOIN threads t ON t.id = r.thread_id
                WHERE t.project_id = ?
                  AND r.status IN ('queued', 'running', 'requires_action')
                LIMIT 1
                """,
                (project_id,),
            ).fetchone()
            if active:
                raise InvalidState("Project has an active run")
            conflict = connection.execute(
                "SELECT id FROM projects WHERE root_path_key = ? AND id <> ?",
                (root_path_key, project_id),
            ).fetchone()
            if conflict:
                raise InvalidState("Folder is already open as another Project")
            connection.execute(
                """
                UPDATE projects
                SET root_path = ?, root_path_key = ?, root_fingerprint = ?, folder_name = ?,
                    archived = 0, scan_status = 'stale', last_error = NULL,
                    updated_at = ?, last_opened_at = ?
                WHERE id = ?
                """,
                (
                    str(root_path),
                    str(root_path_key),
                    str(root_fingerprint),
                    str(folder_name).strip() or Path(str(root_path)).name,
                    now,
                    now,
                    project_id,
                ),
            )
        return self.get_project(project_id)

    def mark_project_scan(
        self,
        project_id: str,
        scan_status: str,
        *,
        error: Optional[str] = None,
    ) -> Dict[str, Any]:
        allowed = {"idle", "scanning", "ready", "ready_with_warnings", "stale", "empty", "missing", "error"}
        if scan_status not in allowed:
            raise ValueError("Unsupported Project scan status")
        self.initialize()
        now = utc_now()
        with self._connect() as connection:
            cursor = connection.execute(
                "UPDATE projects SET scan_status = ?, last_error = ?, updated_at = ? WHERE id = ?",
                (scan_status, error, now, project_id),
            )
        if cursor.rowcount != 1:
            raise StoreNotFound("Project not found")
        return self.get_project(project_id)

    def create_project_revision(self, project_id: str, *, revision_id: Optional[str] = None) -> Dict[str, Any]:
        self.initialize()
        revision_id = revision_id or new_id("rev")
        now = utc_now()
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            project = connection.execute("SELECT id FROM projects WHERE id = ?", (project_id,)).fetchone()
            if not project:
                raise StoreNotFound("Project not found")
            building = connection.execute(
                "SELECT * FROM project_revisions WHERE project_id = ? AND status = 'building' LIMIT 1",
                (project_id,),
            ).fetchone()
            if building:
                result = self._project_revision_from_row(building)
            else:
                connection.execute(
                    """
                    INSERT INTO project_revisions (
                        id, project_id, status, source_fingerprint, revision_hash, catalog_hash, catalog_json,
                        database_path, file_count, table_count, row_count, warning_count,
                        created_at, completed_at, error
                    ) VALUES (?, ?, 'building', ?, '', '', '{}', '', 0, 0, 0, 0, ?, NULL, NULL)
                    """,
                    (revision_id, project_id, "building:%s" % revision_id, now),
                )
                connection.execute(
                    "UPDATE projects SET scan_status = 'scanning', last_error = NULL, updated_at = ? WHERE id = ?",
                    (now, project_id),
                )
                result = {
                    "id": revision_id,
                    "project_id": project_id,
                    "status": "building",
                    "source_fingerprint": "building:%s" % revision_id,
                    "revision_hash": "",
                    "catalog_hash": "",
                    "catalog": {},
                    "database_path": "",
                    "file_count": 0,
                    "table_count": 0,
                    "row_count": 0,
                    "warning_count": 0,
                    "created_at": now,
                    "completed_at": None,
                    "error": None,
                }
        return result

    def finish_project_revision(
        self,
        revision_id: str,
        *,
        status: str,
        source_fingerprint: str,
        catalog_hash: str,
        database_path: str,
        revision_hash: str = "",
        catalog: Optional[Dict[str, Any]] = None,
        error: Optional[str] = None,
        expected_root_fingerprint: Optional[str] = None,
    ) -> Dict[str, Any]:
        if status not in {"ready", "ready_with_warnings", "failed"}:
            raise ValueError("Unsupported Project revision status")
        catalog_value = catalog if isinstance(catalog, dict) else {}
        files = catalog_value.get("files") if isinstance(catalog_value.get("files"), list) else []
        tables = catalog_value.get("tables") if isinstance(catalog_value.get("tables"), list) else []
        summary = catalog_value.get("summary") if isinstance(catalog_value.get("summary"), dict) else {}
        row_count = max(
            0,
            int(
                summary.get("row_count")
                if summary.get("row_count") is not None
                else sum(max(0, int(item.get("row_count") or 0)) for item in tables if isinstance(item, dict))
            ),
        )
        warnings = catalog_value.get("warnings") if isinstance(catalog_value.get("warnings"), list) else []
        warning_count = max(
            0,
            int(
                summary.get("warning_count")
                if summary.get("warning_count") is not None
                else max(
                    len(warnings),
                    sum(
                        1
                        for item in files
                        if isinstance(item, dict)
                        and str(item.get("import_status") or "") in {"warning", "failed"}
                    ),
                )
            ),
        )
        file_count = max(0, int(summary.get("file_count", len(files))))
        table_count = max(0, int(summary.get("table_count", len(tables))))
        catalog_status = str(catalog_value.get("status") or "")
        project_scan_status = "empty" if status == "ready" and catalog_status == "empty" else status
        now = utc_now()
        self.initialize()
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            revision = connection.execute(
                """
                SELECT r.*, p.root_fingerprint AS current_root_fingerprint
                FROM project_revisions r
                JOIN projects p ON p.id = r.project_id
                WHERE r.id = ?
                """,
                (revision_id,),
            ).fetchone()
            if not revision:
                raise StoreNotFound("Project revision not found")
            if str(revision["status"]) != "building":
                raise InvalidState("Project revision is immutable once completed")
            if (
                expected_root_fingerprint is not None
                and expected_root_fingerprint != str(revision["current_root_fingerprint"] or "")
            ):
                raise InvalidState("Project root changed before revision promotion")
            project_id = str(revision["project_id"])
            connection.execute("DELETE FROM project_tables WHERE revision_id = ?", (revision_id,))
            connection.execute("DELETE FROM project_files WHERE revision_id = ?", (revision_id,))
            file_ids: dict[str, str] = {}
            for item in files:
                if not isinstance(item, dict):
                    continue
                relative_path = str(item.get("relative_path") or "").strip()
                if not relative_path:
                    continue
                file_id = str(item.get("id") or new_id("pfile"))
                file_ids[relative_path] = file_id
                connection.execute(
                    """
                    INSERT INTO project_files (
                        id, revision_id, relative_path, format, size_bytes, modified_ns,
                        content_hash, import_status, table_name, error
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        file_id,
                        revision_id,
                        relative_path,
                        str(item.get("format") or "unknown"),
                        max(0, int(item.get("size_bytes") or 0)),
                        max(0, int(item.get("modified_ns") or 0)),
                        str(item.get("content_hash") or ""),
                        str(item.get("import_status") or "ignored"),
                        str(item.get("table_name") or "") or None,
                        str(item.get("error") or "") or None,
                    ),
                )
            for table in tables:
                if not isinstance(table, dict):
                    continue
                name = str(table.get("name") or "").strip()
                if not name:
                    continue
                table_id = str(table.get("id") or new_id("ptbl"))
                source_path = str(
                    table.get("source_file")
                    or table.get("relative_path")
                    or table.get("source_name")
                    or ""
                )
                columns = table.get("columns") if isinstance(table.get("columns"), list) else []
                table_profile = {
                    "primary_key_candidates": (
                        table.get("primary_key_candidates")
                        if isinstance(table.get("primary_key_candidates"), list)
                        else []
                    ),
                    "preview": table.get("preview") if isinstance(table.get("preview"), dict) else {},
                }
                connection.execute(
                    """
                    INSERT INTO project_tables (
                        id, revision_id, name, source_file_id, source_name,
                        row_count, column_count, profile_json, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        table_id,
                        revision_id,
                        name,
                        file_ids.get(source_path),
                        source_path or name,
                        max(0, int(table.get("row_count") or 0)),
                        max(0, int(table.get("column_count", len(columns)))),
                        _json_dump(table_profile),
                        now,
                    ),
                )
                for ordinal, column in enumerate(columns):
                    if not isinstance(column, dict):
                        continue
                    column_name = str(column.get("sql_name") or column.get("name") or "").strip()
                    if not column_name:
                        continue
                    connection.execute(
                        """
                        INSERT INTO project_columns (
                            id, table_id, ordinal, name, source_name, data_type,
                            nullable, profile_json
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            str(column.get("id") or new_id("pcol")),
                            table_id,
                            max(0, int(column.get("ordinal", ordinal))),
                            column_name,
                            str(column.get("source_name") or column_name),
                            str(column.get("type") or column.get("data_type") or "UNKNOWN"),
                            1 if column.get("nullable", True) else 0,
                            _json_dump(column.get("profile") if isinstance(column.get("profile"), dict) else {}),
                        ),
                    )
            connection.execute(
                """
                UPDATE project_revisions
                SET status = ?, source_fingerprint = ?, revision_hash = ?, catalog_hash = ?, catalog_json = ?,
                    database_path = ?, file_count = ?, table_count = ?, row_count = ?,
                    warning_count = ?, completed_at = ?, error = ?
                WHERE id = ?
                """,
                (
                    status,
                    str(source_fingerprint or "failed:%s" % revision_id),
                    str(revision_hash or ""),
                    str(catalog_hash or ""),
                    _json_dump(catalog_value),
                    str(database_path or ""),
                    file_count,
                    table_count,
                    row_count,
                    warning_count,
                    now,
                    error,
                    revision_id,
                ),
            )
            if status in {"ready", "ready_with_warnings"}:
                connection.execute(
                    """
                    UPDATE projects
                    SET active_revision_id = ?, scan_status = ?, last_error = ?, updated_at = ?
                    WHERE id = ?
                    """,
                    (revision_id, project_scan_status, error, now, project_id),
                )
            else:
                connection.execute(
                    "UPDATE projects SET scan_status = 'error', last_error = ?, updated_at = ? WHERE id = ?",
                    (error or "Project scan failed", now, project_id),
                )
        return self.get_project_revision(revision_id)

    def get_project_revision(self, revision_id: str) -> Dict[str, Any]:
        self.initialize()
        with self._connect() as connection:
            row = connection.execute("SELECT * FROM project_revisions WHERE id = ?", (revision_id,)).fetchone()
        if not row:
            raise StoreNotFound("Project revision not found")
        return self._project_revision_from_row(row)

    def get_project_catalog(self, project_id: str) -> Dict[str, Any]:
        project = self.get_project(project_id)
        revision_id = project.get("active_revision_id")
        if not revision_id:
            return {"project": project, "revision": None, "files": [], "tables": [], "relationships": []}
        revision = self.get_project_revision(str(revision_id))
        catalog = revision.get("catalog") if isinstance(revision.get("catalog"), dict) else {}
        return {
            "project": project,
            "revision": revision,
            "files": catalog.get("files") if isinstance(catalog.get("files"), list) else [],
            "tables": catalog.get("tables") if isinstance(catalog.get("tables"), list) else [],
            "relationships": (
                catalog.get("relationships") if isinstance(catalog.get("relationships"), list) else []
            ),
            "warnings": catalog.get("warnings") if isinstance(catalog.get("warnings"), list) else [],
        }

    def get_project_context_for_thread(self, thread_id: str) -> Optional[Dict[str, Any]]:
        self.initialize()
        with self._connect() as connection:
            row = connection.execute(
                """
                SELECT t.id AS thread_exists, p.*, r.status AS revision_status, r.source_fingerprint,
                       r.revision_hash, r.catalog_hash, r.database_path, r.file_count, r.table_count,
                       r.row_count, r.warning_count, r.completed_at AS revision_completed_at
                FROM threads t
                LEFT JOIN projects p ON p.id = t.project_id
                LEFT JOIN project_revisions r ON r.id = p.active_revision_id
                WHERE t.id = ?
                """,
                (thread_id,),
            ).fetchone()
        if not row or row["thread_exists"] is None:
            raise StoreNotFound("Thread not found")
        if row["id"] is None:
            return None
        return self._project_from_row(row)

    def create_thread(self, title: str, *, project_id: Optional[str] = None) -> Dict[str, Any]:
        self.initialize()
        now = utc_now()
        thread = {
            "id": new_id("thr"),
            "title": title.strip() or "新对话",
            "project_id": project_id,
            "archived": False,
            "created_at": now,
            "updated_at": now,
        }
        with self._connect() as connection:
            if project_id is not None:
                project = connection.execute(
                    "SELECT archived FROM projects WHERE id = ?",
                    (project_id,),
                ).fetchone()
                if not project:
                    raise StoreNotFound("Project not found")
                if bool(project["archived"]):
                    raise InvalidState("Project is archived")
            connection.execute(
                """
                INSERT INTO threads (id, title, project_id, archived, created_at, updated_at)
                VALUES (?, ?, ?, 0, ?, ?)
                """,
                (thread["id"], thread["title"], project_id, now, now),
            )
            if project_id is not None:
                connection.execute(
                    "UPDATE projects SET last_opened_at = ?, updated_at = ? WHERE id = ?",
                    (now, now, project_id),
                )
        return thread

    def list_threads(self, include_archived: bool = False, limit: int = 100) -> List[Dict[str, Any]]:
        self.initialize()
        where = "" if include_archived else "WHERE t.archived = 0"
        query = """
            SELECT t.*,
                   COUNT(m.id) AS message_count,
                   (
                       SELECT m2.content FROM messages m2
                       WHERE m2.thread_id = t.id
                       ORDER BY m2.created_at DESC, m2.id DESC LIMIT 1
                   ) AS last_message
            FROM threads t
            LEFT JOIN messages m ON m.thread_id = t.id
            %s
            GROUP BY t.id
            ORDER BY t.updated_at DESC
            LIMIT ?
        """ % where
        with self._connect() as connection:
            rows = connection.execute(query, (max(1, min(limit, 500)),)).fetchall()
        return [self._thread_from_row(row) for row in rows]

    def get_thread(self, thread_id: str) -> Dict[str, Any]:
        self.initialize()
        with self._connect() as connection:
            row = connection.execute(
                """
                SELECT t.*,
                       (SELECT COUNT(*) FROM messages m WHERE m.thread_id = t.id) AS message_count,
                       (SELECT content FROM messages m2 WHERE m2.thread_id = t.id
                        ORDER BY m2.created_at DESC, m2.id DESC LIMIT 1) AS last_message
                FROM threads t WHERE t.id = ?
                """,
                (thread_id,),
            ).fetchone()
        if not row:
            raise StoreNotFound("Thread not found")
        return self._thread_from_row(row)

    def update_thread(
        self,
        thread_id: str,
        *,
        title: Optional[str] = None,
        archived: Optional[bool] = None,
    ) -> Dict[str, Any]:
        self.initialize()
        updates = []
        params: List[Any] = []
        if title is not None:
            updates.append("title = ?")
            params.append(title.strip() or "新对话")
        if archived is not None:
            updates.append("archived = ?")
            params.append(1 if archived else 0)
        if not updates:
            return self.get_thread(thread_id)
        updates.append("updated_at = ?")
        params.append(utc_now())
        params.append(thread_id)
        with self._connect() as connection:
            cursor = connection.execute(
                "UPDATE threads SET %s WHERE id = ?" % ", ".join(updates),
                tuple(params),
            )
        if cursor.rowcount != 1:
            raise StoreNotFound("Thread not found")
        return self.get_thread(thread_id)

    def delete_thread(self, thread_id: str) -> None:
        self.initialize()
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            active = connection.execute(
                """
                SELECT 1 FROM runs
                WHERE thread_id = ? AND status IN ('queued', 'running', 'requires_action')
                LIMIT 1
                """,
                (thread_id,),
            ).fetchone()
            if active:
                raise InvalidState("Thread has an active run; cancel it before deletion")
            cursor = connection.execute("DELETE FROM threads WHERE id = ?", (thread_id,))
        if cursor.rowcount != 1:
            raise StoreNotFound("Thread not found")

    def list_active_runs(self, thread_id: Optional[str] = None) -> List[Dict[str, Any]]:
        """Return durable runs which still need service ownership.

        This query is intentionally separate from ``list_runs`` so startup and
        thread deletion cannot accidentally treat historical terminal runs as
        work that still has to be cancelled or dispatched.
        """
        self.initialize()
        conditions = ["status IN ('queued', 'running', 'requires_action')"]
        params: List[Any] = []
        if thread_id is not None:
            conditions.append("thread_id = ?")
            params.append(thread_id)
        with self._connect() as connection:
            rows = connection.execute(
                "SELECT * FROM runs WHERE %s ORDER BY created_at ASC, id ASC"
                % " AND ".join(conditions),
                tuple(params),
            ).fetchall()
        return [self._run_from_row(row) for row in rows]

    def recover_active_runs(self) -> List[Dict[str, Any]]:
        """Return queued work and safely close orphaned running work.

        Replaying a run that was already marked ``running`` can repeat a tool
        side effect after a process crash.  Those runs are therefore persisted
        as failed with a visible assistant message; genuinely queued work is
        safe to dispatch.  Runs waiting for approval remain paused.
        """
        self.initialize()
        now = utc_now()
        recovered: List[Dict[str, Any]] = []
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            rows = connection.execute(
                """
                SELECT * FROM runs
                WHERE status IN ('queued', 'running')
                ORDER BY created_at ASC, id ASC
                """
            ).fetchall()
            for row in rows:
                if row["status"] == "queued":
                    recovered.append(self._run_from_row(row))
                    continue

                message = "Agent 服务在运行过程中重启。为避免重复执行工具，本次运行已安全终止，请重试。"
                output_message_id = self._insert_terminal_message(
                    connection,
                    row,
                    content=message,
                    status="failed",
                    error=message,
                    now=now,
                )
                recovery_details = {"recovered_after_restart": True}
                unsettled = connection.execute(
                    "SELECT id, state FROM tool_intents WHERE run_id = ? AND state != 'settled'",
                    (row["id"],),
                ).fetchall()
                if unsettled:
                    unknown_ids: list[str] = []
                    not_applied_ids: list[str] = []
                    for intent_row in unsettled:
                        intent_id = str(intent_row["id"])
                        state = str(intent_row["state"])
                        if state == "intent":
                            self._settle_tool_not_applied_in_connection(
                                connection,
                                intent_id,
                                reason="recovered_before_effect",
                                now=now,
                            )
                            not_applied_ids.append(intent_id)
                        elif state == "effect":
                            self._mark_tool_effect_unknown_in_connection(
                                connection,
                                intent_id,
                                reason="recovered_after_restart",
                                now=now,
                            )
                            unknown_ids.append(intent_id)
                        else:
                            unknown_ids.append(intent_id)
                    if not_applied_ids:
                        recovery_details["recovered_not_applied_tool_intent_ids"] = not_applied_ids
                    if unknown_ids:
                        recovery_details.update(
                            {
                                "effect_unknown": True,
                                "needs_reconciliation": True,
                                "unsettled_tool_intent_ids": unknown_ids,
                            }
                        )
                recovery_details.setdefault("effect_unknown", False)
                recovery_details.setdefault("needs_reconciliation", False)
                target_status = RunStatus.INTERRUPTED if recovery_details["effect_unknown"] else RunStatus.FAILED
                self._transition_run_in_connection(
                    connection,
                    row["id"],
                    target_status,
                    updates={
                        "error": message,
                        "result_json": _json_dump(recovery_details),
                        "runtime_state_json": "{}",
                        "output_message_id": output_message_id,
                        "completed_at": now,
                        "updated_at": now,
                    },
                )
                connection.execute(
                    "UPDATE turns SET status = 'failed', updated_at = ?, completed_at = ? WHERE id = ?",
                    (now, now, row["turn_id"]),
                )
                self._insert_event(
                    connection,
                    row["id"],
                    "run.interrupted" if target_status is RunStatus.INTERRUPTED else "run.failed",
                    {
                        "message": message,
                        "details": recovery_details,
                        "canonical_status": target_status.value,
                    },
                    now,
                )
        return recovered

    def create_message(
        self,
        thread_id: str,
        role: str,
        content: str,
        *,
        message_id: Optional[str] = None,
        run_id: Optional[str] = None,
        metadata: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        self.initialize()
        message_id = message_id or new_id("msg")
        now = utc_now()
        with self._connect() as connection:
            if not connection.execute("SELECT 1 FROM threads WHERE id = ?", (thread_id,)).fetchone():
                raise StoreNotFound("Thread not found")
            connection.execute(
                """
                INSERT INTO messages (id, thread_id, run_id, role, content, metadata_json, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (message_id, thread_id, run_id, role, content, _json_dump(metadata or {}), now),
            )
            connection.execute("UPDATE threads SET updated_at = ? WHERE id = ?", (now, thread_id))
        return {
            "id": message_id,
            "thread_id": thread_id,
            "run_id": run_id,
            "role": role,
            "content": content,
            "metadata": metadata or {},
            "created_at": now,
        }

    def create_turn_with_message_and_run(
        self,
        thread_id: str,
        content: str,
        *,
        message_id: Optional[str] = None,
        metadata: Optional[Dict[str, Any]] = None,
        approved_tools: Optional[Sequence[str]] = None,
        execution_snapshot: Optional[Dict[str, Any]] = None,
        execution_snapshot_hash: str = "",
        project_id: Optional[str] = None,
        project_revision_id: Optional[str] = None,
        project_root_fingerprint: Optional[str] = None,
        project_catalog_hash: Optional[str] = None,
    ) -> Tuple[Dict[str, Any], Dict[str, Any], Dict[str, Any]]:
        """Persist a user Message, canonical Turn, and first Run atomically."""
        self.initialize()
        message_id = message_id or new_id("msg")
        turn_id = new_id("turn")
        run_id = new_id("run")
        now = utc_now()
        metadata_value = metadata or {}
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            thread = connection.execute(
                """
                SELECT t.project_id, p.archived AS project_archived,
                       p.active_revision_id, p.root_fingerprint,
                       r.catalog_hash AS active_catalog_hash
                FROM threads t
                LEFT JOIN projects p ON p.id = t.project_id
                LEFT JOIN project_revisions r ON r.id = p.active_revision_id
                WHERE t.id = ?
                """,
                (thread_id,),
            ).fetchone()
            if not thread:
                raise StoreNotFound("Thread not found")
            bound_project_id = str(thread["project_id"]) if thread["project_id"] is not None else None
            if project_id is not None and project_id != bound_project_id:
                raise InvalidState("Thread Project changed before Run creation")
            if bound_project_id is not None and bool(thread["project_archived"]):
                raise InvalidState("Project is archived")
            active_revision_id = (
                str(thread["active_revision_id"]) if thread["active_revision_id"] is not None else None
            )
            if project_revision_id is not None and project_revision_id != active_revision_id:
                raise InvalidState("Project revision changed before Run creation")
            if (
                project_root_fingerprint is not None
                and project_root_fingerprint != str(thread["root_fingerprint"] or "")
            ):
                raise InvalidState("Project root changed before Run creation")
            if (
                project_catalog_hash is not None
                and project_catalog_hash != str(thread["active_catalog_hash"] or "")
            ):
                raise InvalidState("Project catalog changed before Run creation")
            bound_revision_id = project_revision_id if project_revision_id is not None else active_revision_id
            connection.execute(
                """
                INSERT INTO messages (id, thread_id, run_id, role, content, metadata_json, created_at)
                VALUES (?, ?, NULL, 'user', ?, ?, ?)
                """,
                (message_id, thread_id, content, _json_dump(metadata_value), now),
            )
            connection.execute(
                """
                INSERT INTO turns (
                    id, thread_id, trigger_message_id, status, created_at, updated_at, completed_at
                ) VALUES (?, ?, ?, 'queued', ?, ?, NULL)
                """,
                (turn_id, thread_id, message_id, now, now),
            )
            try:
                connection.execute(
                    """
                    INSERT INTO runs (
                        id, thread_id, trigger_message_id, turn_id, status, attempt,
                        attempt_ordinal, resume_count,
                        project_id, project_revision_id,
                        approved_tools_json, execution_snapshot_json, execution_snapshot_hash,
                        created_at, updated_at
                    ) VALUES (?, ?, ?, ?, 'queued', 1, 1, 0, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        run_id,
                        thread_id,
                        message_id,
                        turn_id,
                        bound_project_id,
                        bound_revision_id,
                        _json_dump(sorted(set(approved_tools or []))),
                        _json_dump(execution_snapshot or {}),
                        str(execution_snapshot_hash or ""),
                        now,
                        now,
                    ),
                )
            except sqlite3.IntegrityError as exc:
                if "idx_runs_one_active_per_thread" in str(exc) or "runs.thread_id" in str(exc):
                    raise InvalidState("Thread already has an active run") from exc
                raise
            self._upsert_item_row(
                connection,
                turn_id=turn_id,
                thread_id=thread_id,
                run_id=run_id,
                item_type="user_message",
                external_id=message_id,
                status="completed",
                payload={
                    "id": message_id,
                    "role": "user",
                    "content": content,
                    "metadata": metadata_value,
                },
                created_at=now,
            )
            self._insert_event(connection, run_id, "run.created", {"status": "queued", "attempt": 1}, now)
            connection.execute("UPDATE threads SET updated_at = ? WHERE id = ?", (now, thread_id))

        message = {
            "id": message_id,
            "thread_id": thread_id,
            "run_id": None,
            "role": "user",
            "content": content,
            "metadata": metadata_value,
            "created_at": now,
        }
        return message, self.get_turn(turn_id), self.get_run(run_id)

    def create_message_and_run(
        self,
        thread_id: str,
        content: str,
        *,
        message_id: Optional[str] = None,
        metadata: Optional[Dict[str, Any]] = None,
        approved_tools: Optional[Sequence[str]] = None,
        execution_snapshot: Optional[Dict[str, Any]] = None,
        execution_snapshot_hash: str = "",
        project_id: Optional[str] = None,
        project_revision_id: Optional[str] = None,
        project_root_fingerprint: Optional[str] = None,
        project_catalog_hash: Optional[str] = None,
    ) -> Tuple[Dict[str, Any], Dict[str, Any]]:
        """Compatibility adapter returning only the v1 Message and Run."""

        message, _turn, run = self.create_turn_with_message_and_run(
            thread_id,
            content,
            message_id=message_id,
            metadata=metadata,
            approved_tools=approved_tools,
            execution_snapshot=execution_snapshot,
            execution_snapshot_hash=execution_snapshot_hash,
            project_id=project_id,
            project_revision_id=project_revision_id,
            project_root_fingerprint=project_root_fingerprint,
            project_catalog_hash=project_catalog_hash,
        )
        return message, run

    def get_message(self, message_id: str) -> Dict[str, Any]:
        self.initialize()
        with self._connect() as connection:
            row = connection.execute("SELECT * FROM messages WHERE id = ?", (message_id,)).fetchone()
        if not row:
            raise StoreNotFound("Message not found")
        return self._message_from_row(row)

    def list_messages(
        self,
        thread_id: str,
        limit: int = 500,
        *,
        until_message_id: Optional[str] = None,
    ) -> List[Dict[str, Any]]:
        self.initialize()
        self.get_thread(thread_id)
        safe_limit = max(1, min(limit, 2_000))
        with self._connect() as connection:
            conditions = ["thread_id = ?"]
            params: List[Any] = [thread_id]
            if until_message_id:
                anchor = connection.execute(
                    "SELECT rowid, thread_id FROM messages WHERE id = ?",
                    (until_message_id,),
                ).fetchone()
                if not anchor or anchor["thread_id"] != thread_id:
                    raise StoreNotFound("Message not found in thread")
                conditions.append("rowid <= ?")
                params.append(anchor["rowid"])
            rows = connection.execute(
                """
                SELECT * FROM (
                    SELECT rowid AS message_sequence, * FROM messages
                    WHERE %s
                    ORDER BY rowid DESC
                    LIMIT ?
                )
                ORDER BY message_sequence ASC
                """ % " AND ".join(conditions),
                (*params, safe_limit),
            ).fetchall()
        return [self._message_from_row(row) for row in rows]

    def create_run(
        self,
        thread_id: str,
        trigger_message_id: str,
        *,
        retry_of_run_id: Optional[str] = None,
        attempt: int = 1,
        approved_tools: Optional[Sequence[str]] = None,
        execution_snapshot: Optional[Dict[str, Any]] = None,
        execution_snapshot_hash: str = "",
        project_id: Optional[str] = None,
        project_revision_id: Optional[str] = None,
        project_root_fingerprint: Optional[str] = None,
        project_catalog_hash: Optional[str] = None,
    ) -> Dict[str, Any]:
        self.initialize()
        run_id = new_id("run")
        now = utc_now()
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            thread = connection.execute(
                """
                SELECT t.project_id, p.archived AS project_archived,
                       p.active_revision_id, p.root_fingerprint,
                       r.catalog_hash AS active_catalog_hash
                FROM threads t
                LEFT JOIN projects p ON p.id = t.project_id
                LEFT JOIN project_revisions r ON r.id = p.active_revision_id
                WHERE t.id = ?
                """,
                (thread_id,),
            ).fetchone()
            if not thread:
                raise StoreNotFound("Thread not found")
            current_project_id = str(thread["project_id"]) if thread["project_id"] is not None else None
            if current_project_id is not None and bool(thread["project_archived"]):
                raise InvalidState("Project is archived")
            message = connection.execute(
                "SELECT id, thread_id, role, content, metadata_json, created_at FROM messages WHERE id = ?",
                (trigger_message_id,),
            ).fetchone()
            if not message or message["thread_id"] != thread_id:
                raise StoreNotFound("Trigger message not found in thread")
            if message["role"] != "user":
                raise InvalidState("Only a user message can start a run")
            source_run = None
            if retry_of_run_id:
                source_run = connection.execute(
                    "SELECT * FROM runs WHERE id = ?", (retry_of_run_id,)
                ).fetchone()
                if not source_run:
                    raise StoreNotFound("Source run not found")
                if source_run["thread_id"] != thread_id or source_run["trigger_message_id"] != trigger_message_id:
                    raise InvalidState("Retry source does not match the trigger message")
                bound_project_id = (
                    str(source_run["project_id"]) if source_run["project_id"] is not None else None
                )
                bound_revision_id = (
                    str(source_run["project_revision_id"])
                    if source_run["project_revision_id"] is not None
                    else None
                )
                if bound_project_id != current_project_id:
                    raise InvalidState("Retry source Project does not match its Thread")
                turn_id = str(source_run["turn_id"] or "")
                if not turn_id:
                    raise InvalidState("Retry source has no canonical Turn")
            else:
                if project_id is not None and project_id != current_project_id:
                    raise InvalidState("Thread Project changed before Run creation")
                active_revision_id = (
                    str(thread["active_revision_id"]) if thread["active_revision_id"] is not None else None
                )
                if project_revision_id is not None and project_revision_id != active_revision_id:
                    raise InvalidState("Project revision changed before Run creation")
                if (
                    project_root_fingerprint is not None
                    and project_root_fingerprint != str(thread["root_fingerprint"] or "")
                ):
                    raise InvalidState("Project root changed before Run creation")
                if (
                    project_catalog_hash is not None
                    and project_catalog_hash != str(thread["active_catalog_hash"] or "")
                ):
                    raise InvalidState("Project catalog changed before Run creation")
                bound_project_id = current_project_id
                bound_revision_id = (
                    project_revision_id if project_revision_id is not None else active_revision_id
                )
                turn = connection.execute(
                    "SELECT * FROM turns WHERE trigger_message_id = ? ORDER BY created_at ASC, id ASC LIMIT 1",
                    (trigger_message_id,),
                ).fetchone()
                if turn:
                    turn_id = str(turn["id"])
                else:
                    turn_id = new_id("turn")
                    connection.execute(
                        """
                        INSERT INTO turns (
                            id, thread_id, trigger_message_id, status, created_at, updated_at, completed_at
                        ) VALUES (?, ?, ?, 'queued', ?, ?, NULL)
                        """,
                        (turn_id, thread_id, trigger_message_id, message["created_at"] or now, now),
                    )
            ordinal_row = connection.execute(
                "SELECT COALESCE(MAX(attempt_ordinal), 0) AS value FROM runs WHERE turn_id = ?",
                (turn_id,),
            ).fetchone()
            attempt_ordinal = int(ordinal_row["value"] or 0) + 1
            try:
                connection.execute(
                    """
                    INSERT INTO runs (
                        id, thread_id, trigger_message_id, retry_of_run_id, turn_id, status, attempt,
                        attempt_ordinal, resume_count,
                        project_id, project_revision_id,
                        approved_tools_json, execution_snapshot_json, execution_snapshot_hash,
                        created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, 'queued', ?, ?, 0, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        run_id,
                        thread_id,
                        trigger_message_id,
                        retry_of_run_id,
                        turn_id,
                        max(1, attempt),
                        attempt_ordinal,
                        bound_project_id,
                        bound_revision_id,
                        _json_dump(sorted(set(approved_tools or []))),
                        _json_dump(execution_snapshot or {}),
                        str(execution_snapshot_hash or ""),
                        now,
                        now,
                    ),
                )
            except sqlite3.IntegrityError as exc:
                if "idx_runs_one_active_per_thread" in str(exc) or "runs.thread_id" in str(exc):
                    raise InvalidState("Thread already has an active run") from exc
                raise
            self._upsert_item_row(
                connection,
                turn_id=turn_id,
                thread_id=thread_id,
                run_id=run_id,
                item_type="user_message",
                external_id=trigger_message_id,
                status="completed",
                payload={
                    "id": trigger_message_id,
                    "role": "user",
                    "content": message["content"],
                    "metadata": _json_load(message["metadata_json"], {}),
                },
                created_at=str(message["created_at"] or now),
            )
            self._insert_event(
                connection,
                run_id,
                "run.created",
                {"status": "queued", "attempt": max(1, attempt)},
                now,
            )
            connection.execute(
                "UPDATE turns SET status = 'queued', updated_at = ?, completed_at = NULL WHERE id = ?",
                (now, turn_id),
            )
        return self.get_run(run_id)

    def begin_run(self, run_id: str) -> Optional[Dict[str, Any]]:
        self.initialize()
        now = utc_now()
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute("SELECT * FROM runs WHERE id = ?", (run_id,)).fetchone()
            if not row:
                raise StoreNotFound("Run not found")
            if self._canonical_run_status_from_row(row) is not RunStatus.QUEUED:
                return None
            started_at = row["started_at"] or now
            self._transition_run_in_connection(
                connection,
                run_id,
                RunStatus.IN_PROGRESS,
                updates={"started_at": started_at},
            )
            connection.execute(
                "UPDATE turns SET status = 'in_progress', updated_at = ?, completed_at = NULL WHERE id = ?",
                (now, row["turn_id"]),
            )
            self._insert_event(
                connection,
                run_id,
                "run.status",
                {"status": "running", "attempt": row["attempt"]},
                now,
            )
        return self.get_run(run_id)

    def append_event(self, run_id: str, event_type: str, payload: Dict[str, Any]) -> Dict[str, Any]:
        self.initialize()
        now = utc_now()
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            if not connection.execute("SELECT 1 FROM runs WHERE id = ?", (run_id,)).fetchone():
                raise StoreNotFound("Run not found")
            event_id = self._insert_event(connection, run_id, event_type, payload, now)
        projected = self.list_events(run_id, after_id=event_id - 1, limit=1)
        return projected[0] if projected else {
            "id": event_id,
            "run_id": run_id,
            "type": event_type,
            "payload": payload,
            "created_at": now,
        }

    def get_run(self, run_id: str) -> Dict[str, Any]:
        self.initialize()
        with self._connect() as connection:
            row = connection.execute("SELECT * FROM runs WHERE id = ?", (run_id,)).fetchone()
        if not row:
            raise StoreNotFound("Run not found")
        return self._run_from_row(row)

    def get_turn(self, turn_id: str) -> Dict[str, Any]:
        self.initialize()
        with self._connect() as connection:
            row = connection.execute("SELECT * FROM turns WHERE id = ?", (turn_id,)).fetchone()
        if not row:
            raise StoreNotFound("Turn not found")
        return self._turn_from_row(row)

    def list_turns(self, thread_id: str, limit: int = 100) -> List[Dict[str, Any]]:
        self.initialize()
        self.get_thread(thread_id)
        with self._connect() as connection:
            rows = connection.execute(
                """
                SELECT * FROM turns WHERE thread_id = ?
                ORDER BY updated_at DESC, id DESC LIMIT ?
                """,
                (thread_id, max(1, min(limit, 500))),
            ).fetchall()
        return [self._turn_from_row(row) for row in rows]

    def list_turn_runs(self, turn_id: str, limit: int = 500) -> List[Dict[str, Any]]:
        self.initialize()
        self.get_turn(turn_id)
        with self._connect() as connection:
            rows = connection.execute(
                """
                SELECT * FROM runs WHERE turn_id = ?
                ORDER BY attempt_ordinal ASC, created_at ASC, id ASC LIMIT ?
                """,
                (turn_id, max(1, min(limit, 2_000))),
            ).fetchall()
        return [self._run_from_row(row) for row in rows]

    def get_run_identity(self, run_id: str) -> Dict[str, Any]:
        self.initialize()
        with self._connect() as connection:
            row = connection.execute(
                """
                SELECT id, turn_id, attempt_ordinal, resume_count, attempt
                FROM runs WHERE id = ?
                """,
                (run_id,),
            ).fetchone()
        if not row:
            raise StoreNotFound("Run not found")
        return {
            "run_id": row["id"],
            "turn_id": row["turn_id"],
            "attempt_ordinal": int(row["attempt_ordinal"]),
            "resume_count": int(row["resume_count"]) if row["resume_count"] is not None else None,
            "legacy_attempt": int(row["attempt"]),
        }

    def get_item(self, item_id: str) -> Dict[str, Any]:
        self.initialize()
        with self._connect() as connection:
            row = connection.execute("SELECT * FROM items WHERE id = ?", (item_id,)).fetchone()
        if not row:
            raise StoreNotFound("Item not found")
        return self._item_from_row(row)

    def list_items(
        self,
        *,
        turn_id: Optional[str] = None,
        run_id: Optional[str] = None,
        limit: int = 1_000,
    ) -> List[Dict[str, Any]]:
        self.initialize()
        if not turn_id and not run_id:
            raise ValueError("turn_id or run_id is required")
        with self._connect() as connection:
            if turn_id:
                if not connection.execute("SELECT 1 FROM turns WHERE id = ?", (turn_id,)).fetchone():
                    raise StoreNotFound("Turn not found")
                rows = connection.execute(
                    """
                    SELECT * FROM items WHERE turn_id = ?
                    ORDER BY created_at ASC, id ASC LIMIT ?
                    """,
                    (turn_id, max(1, min(limit, 5_000))),
                ).fetchall()
            else:
                if not connection.execute("SELECT 1 FROM runs WHERE id = ?", (run_id,)).fetchone():
                    raise StoreNotFound("Run not found")
                rows = connection.execute(
                    """
                    SELECT * FROM items WHERE run_id = ?
                    ORDER BY created_at ASC, id ASC LIMIT ?
                    """,
                    (run_id, max(1, min(limit, 5_000))),
                ).fetchall()
        return [self._item_from_row(row) for row in rows]

    def get_execution_snapshot(self, run_id: str) -> Dict[str, Any]:
        """Return the internal immutable execution snapshot and its hash."""

        self.initialize()
        with self._connect() as connection:
            row = connection.execute(
                "SELECT execution_snapshot_json, execution_snapshot_hash FROM runs WHERE id = ?",
                (run_id,),
            ).fetchone()
        if not row:
            raise StoreNotFound("Run not found")
        return {
            "snapshot": _json_load(row["execution_snapshot_json"], {}),
            "hash": str(row["execution_snapshot_hash"] or ""),
        }

    def get_run_bundle(self, run_id: str) -> Dict[str, Any]:
        run = self.get_run(run_id)
        approvals = self.list_approvals(run_id)
        run["approvals"] = approvals
        run["approval"] = next((item for item in approvals if item["status"] == "pending"), None)
        run["artifacts"] = self.list_artifacts(run_id=run_id)
        run["tool_intents"] = self.list_tool_intents(run_id)
        trigger = self.get_message(run["trigger_message_id"])
        run["input"] = trigger["content"]
        result = run.get("result") or {}
        run["trace"] = result.get("trace")
        run["skill"] = result.get("skill")
        run["model"] = result.get("model")
        tool_calls: Dict[str, Dict[str, Any]] = {}
        sources = []
        # Bundle projections must consume the complete durable Event stream.
        # The public reader is intentionally paginated (and capped per page),
        # so a long-running Attempt must not silently lose tools or sources
        # after the first 1,000 rows.
        events: List[Dict[str, Any]] = []
        cursor = 0
        while True:
            page = self.list_events(run_id, after_id=cursor, limit=5_000)
            if not page:
                break
            events.extend(page)
            next_cursor = int(page[-1]["id"])
            if next_cursor <= cursor or len(page) < 5_000:
                break
            cursor = next_cursor
        for event in events:
            if event["type"] in {"tool.started", "tool.completed", "tool.failed", "tool.cancelled"}:
                payload = event["payload"]
                call_id = str(payload.get("tool_call_id") or payload.get("id") or event["id"])
                tool_calls[call_id] = payload
            elif event["type"] == "source.added":
                sources.append(event["payload"])
        run["tool_calls"] = list(tool_calls.values())
        run["sources"] = sources
        return run

    def list_runs(self, thread_id: str, limit: int = 100) -> List[Dict[str, Any]]:
        self.initialize()
        self.get_thread(thread_id)
        with self._connect() as connection:
            rows = connection.execute(
                "SELECT * FROM runs WHERE thread_id = ? ORDER BY created_at DESC LIMIT ?",
                (thread_id, max(1, min(limit, 500))),
            ).fetchall()
        return [self._run_from_row(row) for row in rows]

    def list_events(self, run_id: str, after_id: int = 0, limit: int = 1_000) -> List[Dict[str, Any]]:
        self.initialize()
        self.get_run(run_id)
        with self._connect() as connection:
            rows = connection.execute(
                "SELECT * FROM events WHERE run_id = ? AND id > ? ORDER BY id ASC LIMIT ?",
                (run_id, max(0, after_id), max(1, min(limit, 5_000))),
            ).fetchall()
        return [self._event_from_row(row) for row in rows]

    def list_event_records(
        self,
        run_id: str,
        after_sequence: int = 0,
        limit: int = 1_000,
        *,
        after_id: Optional[int] = None,
    ) -> List[Dict[str, Any]]:
        """Return canonical internal Event records without changing v1 payloads."""

        self.initialize()
        self.get_run(run_id)
        with self._connect() as connection:
            safe_limit = max(1, min(limit, 5_000))
            if after_id is not None:
                rows = connection.execute(
                    """
                    SELECT e.*, r.thread_id AS event_thread_id
                    FROM events e JOIN runs r ON r.id = e.run_id
                    WHERE e.run_id = ? AND e.id > ?
                    ORDER BY e.id ASC LIMIT ?
                    """,
                    (run_id, max(0, after_id), safe_limit),
                ).fetchall()
            else:
                rows = connection.execute(
                    """
                    SELECT e.*, r.thread_id AS event_thread_id
                    FROM events e JOIN runs r ON r.id = e.run_id
                    WHERE e.run_id = ? AND e.sequence > ?
                    ORDER BY e.sequence ASC LIMIT ?
                    """,
                    (run_id, max(0, after_sequence), safe_limit),
                ).fetchall()
        return [
            canonical_event_from_row(
                {
                    "id": int(row["id"]),
                    "sequence": int(row["sequence"]),
                    "schema_version": int(row["schema_version"]),
                    "thread_id": row["event_thread_id"],
                    "run_id": row["run_id"],
                    "turn_id": row["turn_id"],
                    "item_id": row["item_id"],
                    "type": row["type"],
                    "payload": _json_load(row["payload_json"], {}),
                    "created_at": row["created_at"],
                }
            ).to_dict()
            for row in rows
        ]

    def pause_for_approval(self, run_id: str, tool_call: Dict[str, Any]) -> Dict[str, Any]:
        approvals = self.pause_for_approvals(
            run_id,
            [tool_call],
            runtime_state=tool_call.get("runtime_state"),
        )
        return approvals[0]

    def pause_for_approvals(
        self,
        run_id: str,
        tool_calls: Sequence[Dict[str, Any]],
        *,
        runtime_state: Optional[Dict[str, Any]] = None,
    ) -> List[Dict[str, Any]]:
        self.initialize()
        now = utc_now()
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            return self._pause_for_approvals_in_connection(
                connection,
                run_id,
                tool_calls,
                runtime_state=runtime_state,
                now=now,
            )

    def _pause_for_approvals_in_connection(
        self,
        connection: sqlite3.Connection,
        run_id: str,
        tool_calls: Sequence[Dict[str, Any]],
        *,
        runtime_state: Optional[Dict[str, Any]] = None,
        now: Optional[str] = None,
    ) -> List[Dict[str, Any]]:
        """Pause a Run and persist approval requests in one open transaction."""

        if not tool_calls:
            raise ValueError("At least one approval request is required")
        now = now or utc_now()
        approvals: List[Dict[str, Any]] = []
        run = connection.execute("SELECT * FROM runs WHERE id = ?", (run_id,)).fetchone()
        if not run:
            raise StoreNotFound("Run not found")
        if self._canonical_run_status_from_row(run) is not RunStatus.IN_PROGRESS:
            raise InvalidState("Run is not running")
        for tool_call in tool_calls:
            tool_call_id = str(tool_call.get("tool_call_id") or new_id("call"))
            existing = connection.execute(
                "SELECT * FROM approvals WHERE run_id = ? AND tool_call_id = ?",
                (run_id, tool_call_id),
            ).fetchone()
            if existing:
                approval = self._approval_from_row(existing)
            else:
                approval_id = new_id("apr")
                connection.execute(
                    """
                    INSERT INTO approvals (
                        id, run_id, tool_call_id, tool_name, input_json,
                        reason, risk_level, policy_json, status, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'pending', ?)
                    """,
                    (
                        approval_id,
                        run_id,
                        tool_call_id,
                        str(tool_call.get("tool") or "unknown"),
                        _json_dump(tool_call.get("input") or {}),
                        tool_call.get("reason"),
                        str(tool_call.get("risk_level") or "high"),
                        _json_dump(tool_call.get("policy") or {}),
                        now,
                    ),
                )
                approval = {
                    "id": approval_id,
                    "run_id": run_id,
                    "tool_call_id": tool_call_id,
                    "tool_name": str(tool_call.get("tool") or "unknown"),
                    "input": tool_call.get("input") or {},
                    "reason": tool_call.get("reason"),
                    "risk_level": tool_call.get("risk_level", "high"),
                    "policy": tool_call.get("policy") or {},
                    "status": "pending",
                    "remember": False,
                    "decision_note": None,
                    "created_at": now,
                    "decided_at": None,
                }
            approvals.append(approval)
            self._insert_event(connection, run_id, "approval.required", {"approval": approval}, now)
        self._transition_run_in_connection(
            connection,
            run_id,
            RunStatus.WAITING_FOR_APPROVAL,
            updates={
                "runtime_state_json": _json_dump(runtime_state or {}),
                "updated_at": now,
            },
        )
        connection.execute(
            "UPDATE turns SET status = 'waiting_for_approval', updated_at = ?, completed_at = NULL "
            "WHERE id = (SELECT turn_id FROM runs WHERE id = ?)",
            (now, run_id),
        )
        return approvals

    def decide_approval(
        self,
        approval_id: str,
        decision: str,
        note: Optional[str],
        *,
        remember: bool = False,
    ) -> Tuple[Dict[str, Any], Dict[str, Any]]:
        self.initialize()
        if decision not in {"approved", "rejected"}:
            raise ValueError("Unsupported approval decision")
        now = utc_now()
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute("SELECT * FROM approvals WHERE id = ?", (approval_id,)).fetchone()
            if not row:
                raise StoreNotFound("Approval not found")
            if row["status"] != "pending":
                raise InvalidState("Approval was already decided")
            run = connection.execute("SELECT * FROM runs WHERE id = ?", (row["run_id"],)).fetchone()
            if not run or self._canonical_run_status_from_row(run) is not RunStatus.WAITING_FOR_APPROVAL:
                raise InvalidState("Run is not waiting for approval")
            connection.execute(
                "UPDATE approvals SET status = ?, remember = ?, decision_note = ?, decided_at = ? WHERE id = ?",
                (decision, 1 if remember else 0, note, now, approval_id),
            )
            pending_count = int(
                connection.execute(
                    "SELECT COUNT(*) AS count FROM approvals WHERE run_id = ? AND status = 'pending'",
                    (row["run_id"],),
                ).fetchone()["count"]
            )
            self._insert_event(
                connection,
                row["run_id"],
                "approval.resolved",
                {
                    "approval_id": approval_id,
                    "tool_name": row["tool_name"],
                    "status": decision,
                    "remember": remember,
                    "note": note,
                },
                now,
            )
            if pending_count == 0:
                self._transition_run_in_connection(
                    connection,
                    row["run_id"],
                    RunStatus.IN_PROGRESS,
                    # Keep the v1 scheduler-visible queued state until the
                    # worker claims the resumed segment with begin_run().
                    stored_status="queued",
                    updates={
                        "attempt": int(run["attempt"] or 0) + 1,
                        "resume_count": int(run["resume_count"] or 0) + 1,
                        "updated_at": now,
                    },
                )
                connection.execute(
                    "UPDATE turns SET status = 'queued', updated_at = ?, completed_at = NULL "
                    "WHERE id = ?",
                    (now, run["turn_id"]),
                )
        return self.get_approval(approval_id), self.get_run(row["run_id"])

    def get_approval(self, approval_id: str) -> Dict[str, Any]:
        self.initialize()
        with self._connect() as connection:
            row = connection.execute("SELECT * FROM approvals WHERE id = ?", (approval_id,)).fetchone()
        if not row:
            raise StoreNotFound("Approval not found")
        return self._approval_from_row(row)

    def list_approvals(self, run_id: str) -> List[Dict[str, Any]]:
        self.initialize()
        with self._connect() as connection:
            rows = connection.execute(
                "SELECT * FROM approvals WHERE run_id = ? ORDER BY created_at ASC",
                (run_id,),
            ).fetchall()
        return [self._approval_from_row(row) for row in rows]

    def approved_tool_names(self, run_id: str, *, include_one_time: bool = False) -> set:
        self.initialize()
        with self._connect() as connection:
            run = connection.execute("SELECT id FROM runs WHERE id = ?", (run_id,)).fetchone()
            if not run:
                raise StoreNotFound("Run not found")
            approval_filter = "status = 'approved'" if include_one_time else "status = 'approved' AND remember = 1"
            rows = connection.execute(
                "SELECT DISTINCT tool_name FROM approvals WHERE run_id = ? AND %s" % approval_filter,
                (run_id,),
            ).fetchall()
        # Never treat the client-supplied ``approved_tools`` request field as
        # an authorization grant.  Only approval rows written by this store
        # (including durable ``remember`` decisions) can authorize a tool.
        return {str(row["tool_name"]) for row in rows}

    def approval_decisions(self, run_id: str) -> Dict[str, Dict[str, Any]]:
        self.initialize()
        with self._connect() as connection:
            rows = connection.execute(
                """
                SELECT tool_call_id, status, remember, decision_note
                FROM approvals WHERE run_id = ? AND status != 'pending'
                """,
                (run_id,),
            ).fetchall()
        return {
            str(row["tool_call_id"]): {
                "status": str(row["status"]),
                "remember": bool(row["remember"]),
                "note": row["decision_note"],
            }
            for row in rows
        }

    def get_runtime_state(self, run_id: str) -> Dict[str, Any]:
        self.initialize()
        with self._connect() as connection:
            row = connection.execute(
                "SELECT runtime_state_json FROM runs WHERE id = ?",
                (run_id,),
            ).fetchone()
        if not row:
            raise StoreNotFound("Run not found")
        return _json_load(row["runtime_state_json"], {})

    # ------------------------------------------------------------------
    # Durable Tool intent/effect/settlement boundary
    # ------------------------------------------------------------------

    @staticmethod
    def _bounded_tool_output(value: Any, *, limit: int = 32_000) -> str:
        text = "" if value is None else str(value)
        if len(text) <= limit:
            return text
        return text[:limit] + "…[truncated]"

    @staticmethod
    def _tool_intent_from_row(row: sqlite3.Row) -> Dict[str, Any]:
        effect = _json_load(row["effect_json"], None)
        settlement = _json_load(row["settlement_json"], None)
        state = str(row["state"])
        return {
            "id": row["id"],
            "run_id": row["run_id"],
            "turn_id": row["turn_id"],
            "item_id": row["item_id"] if "item_id" in row.keys() else None,
            "tool_call_id": row["tool_call_id"],
            "tool_name": row["tool_name"],
            "arguments": _json_load(row["arguments_json"], {}),
            "arguments_hash": row["arguments_hash"],
            "capability_hash": row["capability_hash"],
            "idempotency_key": row["idempotency_key"],
            "logical_idempotency_key": (
                row["logical_idempotency_key"]
                if "logical_idempotency_key" in row.keys()
                else row["idempotency_key"]
            ),
            "replay_policy": row["replay_policy"],
            "state": state,
            "status": state,
            "effect": effect if isinstance(effect, dict) else None,
            "settlement": settlement if isinstance(settlement, dict) else None,
            "error": row["error"],
            "needs_reconciliation": state == "effect_unknown"
            or bool(isinstance(settlement, dict) and settlement.get("needs_reconciliation")),
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
            "settled_at": row["settled_at"],
        }

    @classmethod
    def _resolve_logical_idempotency_key_in_connection(
        cls,
        connection: sqlite3.Connection,
        *,
        run: sqlite3.Row,
        turn_id: str,
        tool_name: str,
        arguments_hash_value: str,
        requested_key: Optional[str] = None,
    ) -> str:
        """Resolve the key shared by one logical operation across Attempts.

        A retry carries a direct ``retry_of_run_id`` link.  Matching the
        source Attempt's Tool/arguments occurrence lets a provider allocate a
        fresh call ID without changing the downstream idempotency key.  New
        calls that have no source match receive a deterministic key derived
        from the Turn and their occurrence among historical calls.
        """

        explicit = str(requested_key or "").strip()
        if explicit:
            return explicit
        occurrence_row = connection.execute(
            """
            SELECT COUNT(*) AS value
            FROM tool_intents
            WHERE run_id = ? AND tool_name = ? AND arguments_hash = ?
            """,
            (str(run["id"]), tool_name, arguments_hash_value),
        ).fetchone()
        occurrence = int(occurrence_row["value"] or 0)
        source_run_id = str(run["retry_of_run_id"] or "").strip()
        if source_run_id:
            source_row = connection.execute(
                """
                SELECT logical_idempotency_key, idempotency_key
                FROM tool_intents
                WHERE run_id = ? AND tool_name = ? AND arguments_hash = ?
                ORDER BY created_at ASC, id ASC
                LIMIT 1 OFFSET ?
                """,
                (source_run_id, tool_name, arguments_hash_value, occurrence),
            ).fetchone()
            if source_row:
                inherited = str(
                    source_row["logical_idempotency_key"] or source_row["idempotency_key"] or ""
                ).strip()
                if inherited:
                    return inherited
        historical_count_row = connection.execute(
            """
            SELECT COUNT(*) AS value
            FROM tool_intents
            WHERE turn_id = ? AND tool_name = ? AND arguments_hash = ?
            """,
            (turn_id, tool_name, arguments_hash_value),
        ).fetchone()
        ordinal = int(historical_count_row["value"] or 0)
        return build_logical_idempotency_key(
            turn_id,
            tool_name,
            arguments_hash_value,
            occurrence=ordinal,
        )

    @classmethod
    def _validate_logical_idempotency_key_in_connection(
        cls,
        connection: sqlite3.Connection,
        *,
        turn_id: str,
        tool_name: str,
        arguments_hash_value: str,
        logical_key: str,
    ) -> None:
        """Reject accidental reuse of a logical key for a different call."""

        row = connection.execute(
            """
            SELECT tool_name, arguments_hash
            FROM tool_intents
            WHERE turn_id = ? AND logical_idempotency_key = ?
            LIMIT 1
            """,
            (turn_id, logical_key),
        ).fetchone()
        if row and (
            str(row["tool_name"]) != tool_name
            or str(row["arguments_hash"]) != arguments_hash_value
        ):
            raise InvalidState("Logical Tool idempotency key was reused with different arguments")

    @classmethod
    def _tool_intent_row_in_connection(
        cls,
        connection: sqlite3.Connection,
        intent_id: str,
    ) -> sqlite3.Row:
        row = connection.execute("SELECT * FROM tool_intents WHERE id = ?", (intent_id,)).fetchone()
        if not row:
            raise StoreNotFound("Tool intent not found")
        return row

    @classmethod
    def _merge_run_result_in_connection(
        cls,
        connection: sqlite3.Connection,
        run_id: str,
        updates: Dict[str, Any],
        *,
        now: Optional[str] = None,
    ) -> None:
        now = now or utc_now()
        row = connection.execute("SELECT result_json FROM runs WHERE id = ?", (run_id,)).fetchone()
        if not row:
            raise StoreNotFound("Run not found")
        result = _json_load(row["result_json"], {})
        if not isinstance(result, dict):
            result = {}
        result.update(updates)
        connection.execute(
            "UPDATE runs SET result_json = ?, updated_at = ? WHERE id = ?",
            (_json_dump(result), now, run_id),
        )

    @classmethod
    def _update_tool_item_in_connection(
        cls,
        connection: sqlite3.Connection,
        intent: sqlite3.Row,
        *,
        status: str,
        payload_updates: Dict[str, Any],
        now: str,
    ) -> None:
        item_id = str(intent["item_id"] or "")
        if not item_id:
            return
        item = connection.execute("SELECT payload_json FROM items WHERE id = ?", (item_id,)).fetchone()
        payload = _json_load(item["payload_json"], {}) if item else {}
        if not isinstance(payload, dict):
            payload = {}
        payload.update(payload_updates)
        connection.execute(
            "UPDATE items SET status = ?, payload_json = ?, updated_at = ? WHERE id = ?",
            (status, _json_dump(payload), now, item_id),
        )

    @classmethod
    def _has_unsettled_tool_intents_in_connection(
        cls,
        connection: sqlite3.Connection,
        run_id: str,
    ) -> bool:
        row = connection.execute(
            "SELECT 1 FROM tool_intents WHERE run_id = ? AND state != 'settled' LIMIT 1",
            (run_id,),
        ).fetchone()
        return bool(row)

    @classmethod
    def _mark_tool_effect_unknown_in_connection(
        cls,
        connection: sqlite3.Connection,
        intent_id: str,
        *,
        reason: str = "effect_unknown",
        now: Optional[str] = None,
        emit_event: bool = True,
    ) -> Dict[str, Any]:
        now = now or utc_now()
        row = cls._tool_intent_row_in_connection(connection, intent_id)
        if str(row["state"]) == "settled":
            return cls._tool_intent_from_row(row)
        settlement = {
            "success": False,
            "effect_status": ToolEffectStatus.UNKNOWN.value,
            "needs_reconciliation": True,
            "reason": str(reason or "effect_unknown"),
        }
        connection.execute(
            """
            UPDATE tool_intents
            SET state = 'effect_unknown', settlement_json = ?, error = ?, updated_at = ?
            WHERE id = ? AND state != 'settled'
            """,
            (_json_dump(settlement), str(reason or "effect_unknown"), now, intent_id),
        )
        cls._update_tool_item_in_connection(
            connection,
            row,
            status="effect_unknown",
            payload_updates={"state": "effect_unknown", **settlement},
            now=now,
        )
        if emit_event:
            cls._insert_event(
                connection,
                str(row["run_id"]),
                "tool.settled",
                {
                    "tool_intent_id": intent_id,
                    "tool_call_id": row["tool_call_id"],
                    "tool": row["tool_name"],
                    "status": "effect_unknown",
                    **settlement,
                },
                now,
            )
        cls._merge_run_result_in_connection(
            connection,
            str(row["run_id"]),
            {
                "effect_unknown": True,
                "needs_reconciliation": True,
                "reconciliation_required_intent_ids": [intent_id],
            },
            now=now,
        )
        return cls._tool_intent_from_row(
            connection.execute("SELECT * FROM tool_intents WHERE id = ?", (intent_id,)).fetchone()
        )

    @classmethod
    def _settle_tool_not_applied_in_connection(
        cls,
        connection: sqlite3.Connection,
        intent_id: str,
        *,
        reason: str = "effect_not_started",
        now: Optional[str] = None,
        emit_event: bool = True,
    ) -> Dict[str, Any]:
        """Close an intent that is proven never to have entered Effect."""

        now = now or utc_now()
        row = cls._tool_intent_row_in_connection(connection, intent_id)
        state = str(row["state"])
        if state == "settled":
            return cls._tool_intent_from_row(row)
        if state != "intent":
            raise InvalidState("Only an intent that never entered Effect can be marked not_applied")
        settlement = {
            "success": False,
            "output": "",
            "output_hash": text_hash(""),
            "effect_status": ToolEffectStatus.NOT_APPLIED.value,
            "error": str(reason or "effect_not_started"),
            "error_category": "not_started",
            "recovered_before_effect": True,
            "settled_at": now,
        }
        connection.execute(
            """
            UPDATE tool_intents
            SET state = 'settled', settlement_json = ?, error = ?,
                updated_at = ?, settled_at = ?
            WHERE id = ? AND state = 'intent'
            """,
            (_json_dump(settlement), settlement["error"], now, now, intent_id),
        )
        cls._update_tool_item_in_connection(
            connection,
            row,
            status="failed",
            payload_updates={"state": "settled", "settlement": settlement, "status": "failed"},
            now=now,
        )
        if emit_event:
            cls._insert_event(
                connection,
                str(row["run_id"]),
                "tool.settled",
                {
                    "tool_intent_id": intent_id,
                    "tool_call_id": row["tool_call_id"],
                    "tool": row["tool_name"],
                    "status": "failed",
                    "settlement": settlement,
                },
                now,
            )
        return cls._tool_intent_from_row(
            connection.execute("SELECT * FROM tool_intents WHERE id = ?", (intent_id,)).fetchone()
        )

    @classmethod
    def _create_tool_intent_in_connection(
        cls,
        connection: sqlite3.Connection,
        *,
        run_id: str,
        tool_call_id: str,
        tool_name: str,
        arguments: Optional[Dict[str, Any]] = None,
        turn_id: Optional[str] = None,
        capability_hash: str = "",
        replay_policy: str | ReplayPolicy = ReplayPolicy.NEVER,
        policy: Optional[Dict[str, Any]] = None,
        logical_idempotency_key: Optional[str] = None,
        event_payload: Optional[Dict[str, Any]] = None,
        intent_id: Optional[str] = None,
        emit_event: bool = True,
        now: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Connection-scoped implementation used by reducer transactions."""

        call_id = str(tool_call_id or "").strip()
        name = str(tool_name or "").strip()
        if not call_id or not name:
            raise ValueError("tool_call_id and tool_name are required")
        normalized_args = canonical_arguments(arguments)
        args_hash = arguments_hash(normalized_args)
        policy_value = validate_replay_policy(replay_policy)
        policy_values = (
            dict(policy.to_dict())
            if policy is not None and hasattr(policy, "to_dict")
            else dict(policy or {})
        )
        if policy_values and policy_value == ReplayPolicy.NEVER.value and not policy_values.get("replay_policy"):
            policy_value = replay_policy_for_tool(policy_values)
        key = idempotency_key(run_id, call_id)
        now = now or utc_now()
        run = connection.execute("SELECT * FROM runs WHERE id = ?", (run_id,)).fetchone()
        if not run:
            raise StoreNotFound("Run not found")
        current = cls._canonical_run_status_from_row(run)
        if current is not RunStatus.IN_PROGRESS:
            raise InvalidState("Tool intent can only be created for an in-progress Run")
        if bool(run["cancel_requested"]):
            raise InvalidState("Tool intent is blocked because Run cancellation was requested")
        effective_turn_id = str(turn_id or run["turn_id"] or "")
        if not effective_turn_id:
            raise InvalidState("Run has no canonical Turn")
        existing = connection.execute(
            "SELECT * FROM tool_intents WHERE run_id = ? AND tool_call_id = ?",
            (run_id, call_id),
        ).fetchone()
        if existing:
            if (
                str(existing["tool_name"]) != name
                or str(existing["arguments_hash"]) != args_hash
                or str(existing["idempotency_key"]) != key
            ):
                raise InvalidState("Tool call identity was reused with different arguments")
            return cls._tool_intent_from_row(existing)
        logical_key = cls._resolve_logical_idempotency_key_in_connection(
            connection,
            run=run,
            turn_id=effective_turn_id,
            tool_name=name,
            arguments_hash_value=args_hash,
            requested_key=logical_idempotency_key,
        )
        cls._validate_logical_idempotency_key_in_connection(
            connection,
            turn_id=effective_turn_id,
            tool_name=name,
            arguments_hash_value=args_hash,
            logical_key=logical_key,
        )
        conflicting = connection.execute(
            "SELECT id FROM tool_intents WHERE idempotency_key = ?",
            (key,),
        ).fetchone()
        if conflicting:
            raise InvalidState("Tool idempotency key is already reserved")
        payload = dict(event_payload or {})
        payload.update(
            {
                "tool_call_id": call_id,
                "tool": name,
                "name": name,
                "input": normalized_args,
                "status": "intent",
                "arguments_hash": args_hash,
                "capability_hash": str(capability_hash or ""),
                "idempotency_key": key,
                "logical_idempotency_key": logical_key,
                "replay_policy": policy_value,
            }
        )
        reserved_item_id = cls._upsert_item_row(
            connection,
            turn_id=effective_turn_id,
            thread_id=str(run["thread_id"]),
            run_id=run_id,
            item_type="tool_call",
            external_id=call_id,
            status="intent",
            payload=payload,
            created_at=now,
        )
        record_id = str(intent_id or new_id("tint"))
        connection.execute(
            """
            INSERT INTO tool_intents (
                id, run_id, turn_id, item_id, tool_call_id, tool_name,
                arguments_json, arguments_hash, capability_hash,
                idempotency_key, logical_idempotency_key, replay_policy,
                state, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'intent', ?, ?)
            """,
            (
                record_id,
                run_id,
                effective_turn_id,
                reserved_item_id,
                call_id,
                name,
                _json_dump(normalized_args),
                args_hash,
                str(capability_hash or ""),
                key,
                logical_key,
                policy_value,
                now,
                now,
            ),
        )
        record = cls._tool_intent_from_row(
            connection.execute("SELECT * FROM tool_intents WHERE id = ?", (record_id,)).fetchone()
        )
        if emit_event:
            cls._insert_event(connection, run_id, "tool.intent", {"tool_intent": record, **payload}, now)
        return record

    def create_tool_intent(
        self,
        *,
        run_id: str,
        tool_call_id: str,
        tool_name: str,
        arguments: Optional[Dict[str, Any]] = None,
        turn_id: Optional[str] = None,
        capability_hash: str = "",
        replay_policy: str | ReplayPolicy = ReplayPolicy.NEVER,
        policy: Optional[Dict[str, Any]] = None,
        logical_idempotency_key: Optional[str] = None,
        event_payload: Optional[Dict[str, Any]] = None,
        intent_id: Optional[str] = None,
        emit_event: bool = True,
    ) -> Dict[str, Any]:
        """Persist a Tool intent before an external effect can start.

        Repeated calls with the same ``(run_id, tool_call_id)`` and arguments
        are idempotent.  A conflicting duplicate is rejected instead of
        silently changing the effect identity.
        """

        self.initialize()
        call_id = str(tool_call_id or "").strip()
        name = str(tool_name or "").strip()
        if not call_id or not name:
            raise ValueError("tool_call_id and tool_name are required")
        normalized_args = canonical_arguments(arguments)
        args_hash = arguments_hash(normalized_args)
        policy_value = validate_replay_policy(replay_policy)
        policy_values = (
            dict(policy.to_dict())
            if policy is not None and hasattr(policy, "to_dict")
            else dict(policy or {})
        )
        if policy_values and policy_value == ReplayPolicy.NEVER.value and not policy_values.get("replay_policy"):
            policy_value = replay_policy_for_tool(policy_values)
        key = idempotency_key(run_id, call_id)
        now = utc_now()
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            run = connection.execute("SELECT * FROM runs WHERE id = ?", (run_id,)).fetchone()
            if not run:
                raise StoreNotFound("Run not found")
            current = self._canonical_run_status_from_row(run)
            if current is not RunStatus.IN_PROGRESS:
                raise InvalidState("Tool intent can only be created for an in-progress Run")
            if bool(run["cancel_requested"]):
                raise InvalidState("Tool intent is blocked because Run cancellation was requested")
            effective_turn_id = str(turn_id or run["turn_id"] or "")
            if not effective_turn_id:
                raise InvalidState("Run has no canonical Turn")
            existing = connection.execute(
                "SELECT * FROM tool_intents WHERE run_id = ? AND tool_call_id = ?",
                (run_id, call_id),
            ).fetchone()
            if existing:
                if (
                    str(existing["tool_name"]) != name
                    or str(existing["arguments_hash"]) != args_hash
                    or str(existing["idempotency_key"]) != key
                ):
                    raise InvalidState("Tool call identity was reused with different arguments")
                return self._tool_intent_from_row(existing)
            logical_key = self._resolve_logical_idempotency_key_in_connection(
                connection,
                run=run,
                turn_id=effective_turn_id,
                tool_name=name,
                arguments_hash_value=args_hash,
                requested_key=logical_idempotency_key,
            )
            self._validate_logical_idempotency_key_in_connection(
                connection,
                turn_id=effective_turn_id,
                tool_name=name,
                arguments_hash_value=args_hash,
                logical_key=logical_key,
            )
            conflicting = connection.execute(
                "SELECT id FROM tool_intents WHERE idempotency_key = ?",
                (key,),
            ).fetchone()
            if conflicting:
                raise InvalidState("Tool idempotency key is already reserved")
            payload = dict(event_payload or {})
            payload.update(
                {
                    "tool_call_id": call_id,
                    "tool": name,
                    "name": name,
                    "input": normalized_args,
                    "status": "intent",
                    "arguments_hash": args_hash,
                    "capability_hash": str(capability_hash or ""),
                    "idempotency_key": key,
                    "logical_idempotency_key": logical_key,
                    "replay_policy": policy_value,
                }
            )
            reserved_item_id = self._upsert_item_row(
                connection,
                turn_id=effective_turn_id,
                thread_id=str(run["thread_id"]),
                run_id=run_id,
                item_type="tool_call",
                external_id=call_id,
                status="intent",
                payload=payload,
                created_at=now,
            )
            record_id = str(intent_id or new_id("tint"))
            connection.execute(
                """
                INSERT INTO tool_intents (
                    id, run_id, turn_id, item_id, tool_call_id, tool_name,
                    arguments_json, arguments_hash, capability_hash,
                    idempotency_key, logical_idempotency_key, replay_policy,
                    state, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'intent', ?, ?)
                """,
                (
                    record_id,
                    run_id,
                    effective_turn_id,
                    reserved_item_id,
                    call_id,
                    name,
                    _json_dump(normalized_args),
                    args_hash,
                    str(capability_hash or ""),
                    key,
                    logical_key,
                    policy_value,
                    now,
                    now,
                ),
            )
            record = self._tool_intent_from_row(
                connection.execute("SELECT * FROM tool_intents WHERE id = ?", (record_id,)).fetchone()
            )
            if emit_event:
                self._insert_event(
                    connection,
                    run_id,
                    "tool.intent",
                    {"tool_intent": record, **payload},
                    now,
                )
        return record

    # Explicit compatibility spelling for callers that describe the phase as
    # ``persist`` rather than ``create``.
    persist_tool_intent = create_tool_intent
    record_tool_intent = create_tool_intent

    def get_tool_intent(self, intent_id: str) -> Dict[str, Any]:
        self.initialize()
        with self._connect() as connection:
            return self._tool_intent_from_row(self._tool_intent_row_in_connection(connection, intent_id))

    def get_tool_intent_by_call(self, run_id: str, tool_call_id: str) -> Optional[Dict[str, Any]]:
        self.initialize()
        with self._connect() as connection:
            row = connection.execute(
                "SELECT * FROM tool_intents WHERE run_id = ? AND tool_call_id = ?",
                (run_id, tool_call_id),
            ).fetchone()
        return self._tool_intent_from_row(row) if row else None

    def list_tool_intents(
        self,
        run_id: str,
        *,
        state: Optional[str] = None,
        limit: int = 500,
    ) -> List[Dict[str, Any]]:
        self.initialize()
        with self._connect() as connection:
            if not connection.execute("SELECT 1 FROM runs WHERE id = ?", (run_id,)).fetchone():
                raise StoreNotFound("Run not found")
            query = "SELECT * FROM tool_intents WHERE run_id = ?"
            params: List[Any] = [run_id]
            if state is not None:
                query += " AND state = ?"
                params.append(str(state))
            query += " ORDER BY created_at ASC, id ASC LIMIT ?"
            params.append(max(1, min(int(limit), 5_000)))
            rows = connection.execute(query, tuple(params)).fetchall()
        return [self._tool_intent_from_row(row) for row in rows]

    @classmethod
    def _begin_tool_effect_in_connection(
        cls,
        connection: sqlite3.Connection,
        intent_id: str,
        *,
        metadata: Optional[Dict[str, Any]] = None,
        emit_event: bool = True,
        now: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Connection-scoped implementation of the durable Effect transition."""

        now = now or utc_now()
        row = cls._tool_intent_row_in_connection(connection, intent_id)
        state = str(row["state"])
        if state in {"settled", "effect"}:
            return cls._tool_intent_from_row(row)
        if state == "effect_unknown":
            raise InvalidState("Tool effect is unknown and requires reconciliation")
        run = connection.execute("SELECT * FROM runs WHERE id = ?", (row["run_id"],)).fetchone()
        if not run:
            raise StoreNotFound("Run not found")
        current = cls._canonical_run_status_from_row(run)
        if current is not RunStatus.IN_PROGRESS or bool(run["cancel_requested"]):
            raise InvalidState("Tool effect cannot start after cancellation or Run state change")
        effect = {"started_at": now, "effect_status": ToolEffectStatus.IN_PROGRESS.value}
        if metadata:
            effect["metadata"] = dict(metadata)
        connection.execute(
            "UPDATE tool_intents SET state = 'effect', effect_json = ?, updated_at = ? WHERE id = ?",
            (_json_dump(effect), now, intent_id),
        )
        cls._update_tool_item_in_connection(
            connection,
            row,
            status="effect",
            payload_updates={"state": "effect", "effect": effect},
            now=now,
        )
        if emit_event:
            cls._insert_event(
                connection,
                str(row["run_id"]),
                "tool.effect",
                {
                    "tool_intent_id": intent_id,
                    "tool_call_id": row["tool_call_id"],
                    "tool": row["tool_name"],
                    "status": "effect",
                    "effect": effect,
                },
                now,
            )
        return cls._tool_intent_from_row(
            connection.execute("SELECT * FROM tool_intents WHERE id = ?", (intent_id,)).fetchone()
        )

    def begin_tool_effect(
        self,
        intent_id: str,
        *,
        metadata: Optional[Dict[str, Any]] = None,
        emit_event: bool = True,
    ) -> Dict[str, Any]:
        """Atomically mark an intent as entering its external effect phase."""

        self.initialize()
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            return self._begin_tool_effect_in_connection(
                connection,
                intent_id,
                metadata=metadata,
                emit_event=emit_event,
            )

    start_tool_effect = begin_tool_effect

    def settle_tool_intent(
        self,
        intent_id: str,
        outcome: Dict[str, Any],
        *,
        event_payload: Optional[Dict[str, Any]] = None,
        reconciled: bool = False,
        emit_event: bool = True,
    ) -> Dict[str, Any]:
        """Atomically persist Tool outcome, receipt/hash, and final Item."""

        self.initialize()
        now = utc_now()
        normalized = dict(outcome or {})
        output = self._bounded_tool_output(normalized.get("output"))
        success = bool(normalized.get("success"))
        effect_status = str(
            normalized.get("effect_status")
            or (ToolEffectStatus.APPLIED.value if success else ToolEffectStatus.FAILED.value)
        )
        if not normalized.get("output_hash"):
            normalized["output_hash"] = text_hash(output)
        normalized["output"] = output
        normalized["success"] = success
        normalized["effect_status"] = effect_status
        if reconciled:
            normalized["reconciled"] = True
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            row = self._tool_intent_row_in_connection(connection, intent_id)
            state = str(row["state"])
            if state == "settled":
                return self._tool_intent_from_row(row)
            if reconciled and state != "effect_unknown":
                raise InvalidState("Only effect_unknown Tool intents can be reconciled")
            if state == "effect_unknown" and not reconciled:
                raise InvalidState("Unknown Tool effect requires explicit reconciliation")
            if effect_status == ToolEffectStatus.UNKNOWN.value and not reconciled:
                return self._mark_tool_effect_unknown_in_connection(
                    connection,
                    intent_id,
                    reason=str(normalized.get("error") or "effect_unknown"),
                    now=now,
                    emit_event=emit_event,
                )
            if state == "intent" and effect_status != ToolEffectStatus.NOT_APPLIED.value:
                raise InvalidState("Tool settlement requires an effect phase")
            settlement = dict(normalized)
            settlement.setdefault("settled_at", now)
            connection.execute(
                """
                UPDATE tool_intents
                SET state = 'settled', settlement_json = ?, error = ?,
                    updated_at = ?, settled_at = ?
                WHERE id = ? AND state != 'settled'
                """,
                (
                    _json_dump(settlement),
                    str(normalized.get("error")) if normalized.get("error") else None,
                    now,
                    now,
                    intent_id,
                ),
            )
            status = "completed" if success else (
                "cancelled" if effect_status == ToolEffectStatus.CANCELLED.value else "failed"
            )
            self._update_tool_item_in_connection(
                connection,
                row,
                status=status,
                payload_updates={"state": "settled", "settlement": settlement, "status": status},
                now=now,
            )
            if emit_event:
                payload = dict(event_payload or {})
                payload.update(
                    {
                        "tool_intent_id": intent_id,
                        "tool_call_id": row["tool_call_id"],
                        "tool": row["tool_name"],
                        "status": status,
                        "settlement": settlement,
                        "reconciled": bool(reconciled),
                    }
                )
                self._insert_event(connection, str(row["run_id"]), "tool.settled", payload, now)
            if reconciled:
                outstanding = connection.execute(
                    "SELECT 1 FROM tool_intents WHERE run_id = ? AND state != 'settled' LIMIT 1",
                    (row["run_id"],),
                ).fetchone()
                if not outstanding:
                    self._merge_run_result_in_connection(
                        connection,
                        str(row["run_id"]),
                        {
                            "effect_unknown": False,
                            "needs_reconciliation": False,
                            "reconciliation_status": "complete",
                        },
                        now=now,
                    )
            return self._tool_intent_from_row(
                connection.execute("SELECT * FROM tool_intents WHERE id = ?", (intent_id,)).fetchone()
            )

    settle_tool_effect = settle_tool_intent

    def mark_tool_effect_unknown(
        self,
        intent_id: str,
        *,
        reason: str = "effect_unknown",
    ) -> Dict[str, Any]:
        self.initialize()
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            return self._mark_tool_effect_unknown_in_connection(
                connection,
                intent_id,
                reason=reason,
            )

    def reconcile_tool_intent(
        self,
        intent_id: str,
        disposition: str,
        *,
        note: Optional[str] = None,
        receipt: Optional[Dict[str, Any]] = None,
        reference: Optional[str] = None,
        metadata: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        """Resolve an unknown effect without reopening the historical Run."""

        value = str(disposition or "").strip().lower()
        if value not in {"applied", "not_applied", "failed", "cancelled", "unknown"}:
            raise ValueError("Unsupported Tool reconciliation disposition")
        current = self.get_tool_intent(intent_id)
        if current.get("state") != "effect_unknown":
            raise InvalidState("Only effect_unknown Tool intents can be reconciled")
        if value == "unknown":
            return self.mark_tool_effect_unknown(intent_id, reason=note or "effect_unknown")
        status = {
            "applied": ToolEffectStatus.APPLIED.value,
            "not_applied": ToolEffectStatus.NOT_APPLIED.value,
            "failed": ToolEffectStatus.FAILED.value,
            "cancelled": ToolEffectStatus.CANCELLED.value,
        }[value]
        outcome = {
            "success": value == "applied",
            "effect_status": status,
            "error": note if value != "applied" else None,
            "error_category": "reconciliation" if value != "applied" else None,
            "receipt": receipt,
            "reference": reference,
            "metadata": {
                **({"note": note} if note else {}),
                **(dict(metadata or {})),
            } or None,
        }
        return self.settle_tool_intent(intent_id, outcome, reconciled=True)

    reconcile_tool_effect = reconcile_tool_intent

    def unreconciled_tool_intents(self, run_id: str) -> List[Dict[str, Any]]:
        return self.list_tool_intents(run_id, state="effect_unknown")

    def add_artifact(self, run_id: str, artifact: Dict[str, Any]) -> Dict[str, Any]:
        self.initialize()
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            record = self._add_artifact_in_connection(connection, run_id, artifact)
        return record

    def _add_artifact_in_connection(
        self,
        connection: sqlite3.Connection,
        run_id: str,
        artifact: Dict[str, Any],
        *,
        now: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Persist one artifact using the caller's open transaction."""

        now = now or utc_now()
        artifact_id = new_id("art")
        record = {
            "id": artifact_id,
            "run_id": run_id,
            "message_id": artifact.get("message_id"),
            "kind": str(artifact.get("kind") or "file"),
            "name": str(artifact.get("name") or Path(str(artifact.get("path") or "artifact")).name),
            "path": str(artifact.get("path") or ""),
            "download_url": "/api/artifacts/%s/download" % artifact_id,
            "metadata": artifact.get("metadata") or {},
            "created_at": now,
        }
        run = connection.execute("SELECT * FROM runs WHERE id = ?", (run_id,)).fetchone()
        if not run:
            raise StoreNotFound("Run not found")
        if self._canonical_run_status_from_row(run) is not RunStatus.IN_PROGRESS:
            raise InvalidState("Artifacts can only be added to a running run")
        connection.execute(
            """
            INSERT INTO artifacts (id, run_id, message_id, kind, name, path, metadata_json, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                artifact_id,
                run_id,
                record["message_id"],
                record["kind"],
                record["name"],
                record["path"],
                _json_dump(record["metadata"]),
                now,
            ),
        )
        self._insert_event(connection, run_id, "artifact.created", {"artifact": record}, now)
        return record

    def list_artifacts(
        self,
        *,
        run_id: Optional[str] = None,
        thread_id: Optional[str] = None,
    ) -> List[Dict[str, Any]]:
        self.initialize()
        if not run_id and not thread_id:
            raise ValueError("run_id or thread_id is required")
        if run_id:
            query = "SELECT * FROM artifacts WHERE run_id = ? ORDER BY created_at ASC"
            params: Sequence[Any] = (run_id,)
        else:
            query = """
                SELECT a.* FROM artifacts a JOIN runs r ON r.id = a.run_id
                WHERE r.thread_id = ? ORDER BY a.created_at ASC
            """
            params = (thread_id,)
        with self._connect() as connection:
            rows = connection.execute(query, params).fetchall()
        return [self._artifact_from_row(row) for row in rows]

    def get_artifact(self, artifact_id: str) -> Dict[str, Any]:
        self.initialize()
        with self._connect() as connection:
            row = connection.execute("SELECT * FROM artifacts WHERE id = ?", (artifact_id,)).fetchone()
        if not row:
            raise StoreNotFound("Artifact not found")
        return self._artifact_from_row(row)

    def complete_run(self, run_id: str, response: str, result: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        self.initialize()
        now = utc_now()
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            return self._complete_run_in_connection(connection, run_id, response, result, now=now)

    def _complete_run_in_connection(
        self,
        connection: sqlite3.Connection,
        run_id: str,
        response: str,
        result: Dict[str, Any],
        *,
        now: Optional[str] = None,
    ) -> Optional[Dict[str, Any]]:
        """Complete a Run while participating in the caller's transaction."""

        now = now or utc_now()
        run = connection.execute("SELECT * FROM runs WHERE id = ?", (run_id,)).fetchone()
        if not run:
            raise StoreNotFound("Run not found")
        if self._canonical_run_status_from_row(run) is not RunStatus.IN_PROGRESS:
            return None
        unsettled = connection.execute(
            "SELECT id, state FROM tool_intents WHERE run_id = ? AND state != 'settled'",
            (run_id,),
        ).fetchall()
        if unsettled:
            raise InvalidState(
                "Run cannot complete while Tool effects are unsettled: %s"
                % ", ".join(str(item["id"]) for item in unsettled)
            )
        message_id = new_id("msg")
        tool_calls: Dict[str, Dict[str, Any]] = {}
        sources = []
        for event_row in connection.execute(
            "SELECT id, type, payload_json FROM events WHERE run_id = ? ORDER BY id ASC",
            (run_id,),
        ).fetchall():
            payload = _json_load(event_row["payload_json"], {})
            projected_type = legacy_event_type(str(event_row["type"]), payload)
            if projected_type in {"tool.started", "tool.completed", "tool.failed", "tool.cancelled"}:
                call_id = str(payload.get("tool_call_id") or payload.get("id") or event_row["id"])
                tool_calls[call_id] = payload
            elif projected_type == "source.added":
                sources.append(payload)
        artifact_rows = connection.execute(
            "SELECT * FROM artifacts WHERE run_id = ? ORDER BY created_at ASC",
            (run_id,),
        ).fetchall()
        completed_result = {
            **result,
            "tool_calls": list(tool_calls.values()),
            "sources": result.get("sources") or sources,
            "artifacts": [self._artifact_from_row(row) for row in artifact_rows],
        }
        metadata = {key: value for key, value in completed_result.items() if key != "response"}
        connection.execute(
            """
            INSERT INTO messages (id, thread_id, run_id, role, content, metadata_json, created_at)
            VALUES (?, ?, ?, 'assistant', ?, ?, ?)
            """,
            (message_id, run["thread_id"], run_id, response, _json_dump(metadata), now),
        )
        self._transition_run_in_connection(
            connection,
            run_id,
            RunStatus.COMPLETED,
            updates={
                "output_message_id": message_id,
                "result_json": _json_dump(completed_result),
                "runtime_state_json": "{}",
                "completed_at": now,
                "updated_at": now,
            },
        )
        connection.execute(
            "UPDATE turns SET status = 'completed', updated_at = ?, completed_at = ? WHERE id = ?",
            (now, now, run["turn_id"]),
        )
        connection.execute("UPDATE threads SET updated_at = ? WHERE id = ?", (now, run["thread_id"]))
        message = {
            "id": message_id,
            "thread_id": run["thread_id"],
            "run_id": run_id,
            "role": "assistant",
            "content": response,
            "metadata": metadata,
            "created_at": now,
        }
        self._insert_event(connection, run_id, "message.completed", {"message": message}, now)
        self._insert_event(
            connection,
            run_id,
            "run.completed",
            {"status": "completed", "output_message_id": message_id},
            now,
        )
        return message

    def _fail_run_in_connection(
        self,
        connection: sqlite3.Connection,
        run_id: str,
        message: str,
        details: Optional[Dict[str, Any]] = None,
        *,
        now: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Fail or interrupt a Run inside the caller's transaction."""

        now = now or utc_now()
        run = connection.execute("SELECT * FROM runs WHERE id = ?", (run_id,)).fetchone()
        if not run:
            raise StoreNotFound("Run not found")
        current = self._canonical_run_status_from_row(run)
        if current in {
            RunStatus.INTERRUPTED,
            RunStatus.COMPLETED,
            RunStatus.FAILED,
            RunStatus.CANCELLED,
        }:
            return self._run_from_row(run)
        result_details = details or {}
        unsettled_intents = connection.execute(
            "SELECT id, state FROM tool_intents WHERE run_id = ? AND state != 'settled'",
            (run_id,),
        ).fetchall()
        unknown_intent_ids: list[str] = []
        not_applied_intent_ids: list[str] = []
        if unsettled_intents:
            # A runtime failure after an intent/effect was observed leaves the
            # external side effect uncertain only after the Effect phase. An
            # intent that never entered Effect can be closed as not_applied.
            for item in unsettled_intents:
                intent_id = str(item["id"])
                if str(item["state"]) == "intent":
                    self._settle_tool_not_applied_in_connection(
                        connection,
                        intent_id,
                        reason="failed_before_effect",
                        now=now,
                    )
                    not_applied_intent_ids.append(intent_id)
                elif str(item["state"]) == "effect":
                    self._mark_tool_effect_unknown_in_connection(
                        connection,
                        intent_id,
                        reason=message,
                        now=now,
                    )
                    unknown_intent_ids.append(intent_id)
                else:
                    unknown_intent_ids.append(intent_id)
            if unknown_intent_ids:
                result_details = {
                    **result_details,
                    "category": "effect_unknown",
                    "effect_unknown": True,
                    "needs_reconciliation": True,
                    "unsettled_tool_intent_ids": unknown_intent_ids,
                }
            if not_applied_intent_ids:
                result_details = {
                    **result_details,
                    "not_applied_tool_intent_ids": not_applied_intent_ids,
                }
        target_status = project_v1_run_status(
            {"status": "failed", "result": result_details, "error": message}
        )
        if target_status is RunStatus.INTERRUPTED:
            result_details = {
                **result_details,
                "effect_unknown": True,
                "needs_reconciliation": True,
            }
        output_message_id = self._insert_terminal_message(
            connection,
            run,
            content="运行失败：%s" % message,
            status="failed",
            error=message,
            now=now,
        )
        self._transition_run_in_connection(
            connection,
            run_id,
            target_status,
            updates={
                "error": message,
                "result_json": _json_dump(result_details),
                "runtime_state_json": "{}",
                "output_message_id": output_message_id,
                "completed_at": now,
                "updated_at": now,
            },
        )
        connection.execute(
            "UPDATE turns SET status = 'failed', updated_at = ?, completed_at = ? WHERE id = ?",
            (now, now, run["turn_id"]),
        )
        self._insert_event(
            connection,
            run_id,
            "run.failed",
            {"message": message, "details": result_details},
            now,
        )
        return self._run_from_row(
            connection.execute("SELECT * FROM runs WHERE id = ?", (run_id,)).fetchone()
        )

    def fail_run(self, run_id: str, message: str, details: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        self.initialize()
        now = utc_now()
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            self._fail_run_in_connection(connection, run_id, message, details, now=now)
        return self.get_run(run_id)

    def cancel_run(self, run_id: str) -> Dict[str, Any]:
        self.initialize()
        now = utc_now()
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            run = connection.execute("SELECT * FROM runs WHERE id = ?", (run_id,)).fetchone()
            if not run:
                raise StoreNotFound("Run not found")
            current = self._canonical_run_status_from_row(run)
            if current is RunStatus.CANCELLED:
                return self._run_from_row(run)
            if current in {
                RunStatus.COMPLETED,
                RunStatus.FAILED,
                RunStatus.INTERRUPTED,
            }:
                raise InvalidState("A finished run cannot be cancelled")

            # Cancellation is represented as a durable two-step transition
            # for an in-flight run.  The current compatibility endpoint still
            # settles immediately, but the intermediate ``run.cancelling``
            # fact makes the race and intent observable to canonical clients.
            if current is RunStatus.IN_PROGRESS:
                self._transition_run_in_connection(
                    connection,
                    run_id,
                    RunStatus.CANCELLING,
                    updates={"updated_at": now},
                )
                self._insert_event(
                    connection,
                    run_id,
                    "run.cancelling",
                    {"status": "running", "canonical_status": RunStatus.CANCELLING.value},
                    now,
                )
            unsettled = connection.execute(
                "SELECT id, state FROM tool_intents WHERE run_id = ? AND state != 'settled'",
                (run_id,),
            ).fetchall()
            unknown_intent_ids: list[str] = []
            for item in unsettled:
                intent_id = str(item["id"])
                if str(item["state"]) == "intent":
                    self._settle_tool_not_applied_in_connection(
                        connection,
                        intent_id,
                        reason="cancelled_before_effect",
                        now=now,
                    )
                elif str(item["state"]) == "effect":
                    self._mark_tool_effect_unknown_in_connection(
                        connection,
                        intent_id,
                        reason="cancelled_with_unknown_effect",
                        now=now,
                    )
                    unknown_intent_ids.append(intent_id)
                else:
                    unknown_intent_ids.append(intent_id)
            if unknown_intent_ids:
                # Cancellation cannot claim a clean terminal state while an
                # external Tool effect may still be in flight.  Persist the
                # unknown boundary and expose canonical ``interrupted``;
                # v1 readers continue to see ``failed``.
                message = "本次运行已停止，但有工具效果无法确认是否已生效，需要先完成核对。"
                output_message_id = self._insert_terminal_message(
                    connection,
                    run,
                    content=message,
                    status="failed",
                    error=message,
                    now=now,
                )
                details = {
                    "category": "effect_unknown",
                    "effect_unknown": True,
                    "needs_reconciliation": True,
                    "cancel_requested": True,
                    "unsettled_tool_intent_ids": unknown_intent_ids,
                }
                self._transition_run_in_connection(
                    connection,
                    run_id,
                    RunStatus.INTERRUPTED,
                    updates={
                        "runtime_state_json": "{}",
                        "error": message,
                        "result_json": _json_dump(details),
                        "output_message_id": output_message_id,
                        "completed_at": now,
                        "updated_at": now,
                    },
                )
                connection.execute(
                    "UPDATE turns SET status = 'failed', updated_at = ?, completed_at = ? WHERE id = ?",
                    (now, now, run["turn_id"]),
                )
                connection.execute(
                    """
                    UPDATE approvals SET status = 'rejected', decision_note = 'Run cancelled', decided_at = ?
                    WHERE run_id = ? AND status = 'pending'
                    """,
                    (now, run_id),
                )
                self._insert_event(
                    connection,
                    run_id,
                    "run.interrupted",
                    {"status": "failed", "canonical_status": "interrupted", "details": details},
                    now,
                )
                return self._run_from_row(
                    connection.execute("SELECT * FROM runs WHERE id = ?", (run_id,)).fetchone()
                )
            output_message_id = self._insert_terminal_message(
                connection,
                run,
                content="本次运行已取消。你可以修改任务后重新发送，或直接重试本次运行。",
                status="cancelled",
                error=None,
                now=now,
            )
            self._transition_run_in_connection(
                connection,
                run_id,
                RunStatus.CANCELLED,
                updates={
                    "runtime_state_json": "{}",
                    "error": "本次运行已由你停止。",
                    "output_message_id": output_message_id,
                    "completed_at": now,
                    "updated_at": now,
                },
            )
            connection.execute(
                "UPDATE turns SET status = 'cancelled', updated_at = ?, completed_at = ? WHERE id = ?",
                (now, now, run["turn_id"]),
            )
            connection.execute(
                """
                UPDATE approvals SET status = 'rejected', decision_note = 'Run cancelled', decided_at = ?
                WHERE run_id = ? AND status = 'pending'
                """,
                (now, run_id),
            )
            connection.execute(
                """
                UPDATE items
                SET status = 'rejected', updated_at = ?
                WHERE run_id = ? AND type = 'approval_request' AND status = 'pending'
                """,
                (now, run_id),
            )
            self._insert_event(
                connection,
                run_id,
                "run.cancelled",
                {"status": "cancelled", "reason": "user_requested"},
                now,
            )
        return self.get_run(run_id)

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        connection = sqlite3.connect(self.database_path, timeout=30, check_same_thread=False)
        try:
            connection.row_factory = sqlite3.Row
            connection.execute("PRAGMA foreign_keys = ON")
            connection.execute("PRAGMA busy_timeout = 30000")
            if self.database_path != ":memory:":
                connection.execute("PRAGMA journal_mode = WAL")
            with connection:
                yield connection
        finally:
            connection.close()

    @staticmethod
    def _upsert_item_row(
        connection: sqlite3.Connection,
        *,
        turn_id: str,
        thread_id: str,
        run_id: Optional[str],
        item_type: str,
        external_id: str,
        status: str,
        payload: Dict[str, Any],
        created_at: str,
    ) -> str:
        if item_type not in _CANONICAL_ITEM_TYPES:
            raise ValueError("Unsupported canonical item type: %s" % item_type)
        existing = connection.execute(
            """
            SELECT id FROM items
            WHERE turn_id = ? AND type = ? AND external_id = ?
              AND ((run_id = ?) OR (run_id IS NULL AND ? IS NULL))
            LIMIT 1
            """,
            (turn_id, item_type, external_id, run_id, run_id),
        ).fetchone()
        item_id = str(existing["id"]) if existing else _canonical_item_id(turn_id, run_id, item_type, external_id)
        if existing:
            current = connection.execute(
                "SELECT payload_json FROM items WHERE id = ?",
                (item_id,),
            ).fetchone()
            current_payload = _json_load(current["payload_json"], {}) if current else {}
            if not isinstance(current_payload, dict):
                current_payload = {}
            merged_payload = {**current_payload, **dict(payload)}
            connection.execute(
                "UPDATE items SET status = ?, payload_json = ?, updated_at = ? WHERE id = ?",
                (status, _json_dump(merged_payload), created_at, item_id),
            )
            return item_id
        connection.execute(
            """
            INSERT INTO items (
                id, thread_id, turn_id, run_id, type, external_id, status,
                payload_json, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                item_id,
                thread_id,
                turn_id,
                run_id,
                item_type,
                external_id,
                status,
                _json_dump(payload),
                created_at,
                created_at,
            ),
        )
        return item_id

    @classmethod
    def _project_event_item(
        cls,
        connection: sqlite3.Connection,
        *,
        run_id: str,
        event_type: str,
        payload: Dict[str, Any],
        event_id: int,
        created_at: str,
    ) -> Optional[str]:
        # Accept both the canonical slash vocabulary and the compatibility
        # dot aliases at this internal materialization boundary.
        event_type = legacy_event_type(event_type, payload)
        run = connection.execute(
            "SELECT thread_id, turn_id FROM runs WHERE id = ?", (run_id,)
        ).fetchone()
        if not run or not run["turn_id"]:
            return None
        turn_id = str(run["turn_id"])
        item_type: Optional[str] = None
        external_id: Optional[str] = None
        status = "in_progress"
        if event_type in {"message.delta", "message.completed"}:
            item_type = "agent_message"
            message = payload.get("message")
            message_payload = message if isinstance(message, dict) else {}
            existing = connection.execute(
                """
                SELECT id, external_id FROM items
                WHERE run_id = ? AND turn_id = ? AND type = 'agent_message'
                ORDER BY created_at ASC, id ASC LIMIT 1
                """,
                (run_id, turn_id),
            ).fetchone()
            message_domain_id = str(
                message_payload.get("id") or payload.get("message_id") or payload.get("id") or ""
            )
            if existing and message_domain_id and existing["external_id"] != message_domain_id:
                connection.execute(
                    """
                    UPDATE items SET external_id = ?, status = ?, payload_json = ?, updated_at = ?
                    WHERE id = ?
                    """,
                    (message_domain_id, "completed" if event_type == "message.completed" else "in_progress", _json_dump(payload), created_at, existing["id"]),
                )
                return str(existing["id"])
            external_id = str(
                (existing["external_id"] if existing else None)
                or message_domain_id
                or "agent_message"
            )
            status = "completed" if event_type == "message.completed" else "in_progress"
        elif event_type in {
            "tool.started",
            "tool.completed",
            "tool.failed",
            "tool.cancelled",
            "tool.intent",
            "tool.effect",
            "tool.settled",
        }:
            item_type = "tool_call"
            tool = payload.get("tool_call")
            tool_payload = tool if isinstance(tool, dict) else {}
            external_id = str(
                payload.get("tool_call_id")
                or payload.get("call_id")
                or payload.get("tool_intent_id")
                or tool_payload.get("tool_call_id")
                or tool_payload.get("call_id")
                or payload.get("id")
                or "event_%s" % event_id
            )
            status = {
                "tool.started": "in_progress",
                "tool.completed": "completed",
                "tool.failed": "failed",
                "tool.cancelled": "cancelled",
                "tool.intent": "intent",
                "tool.effect": "effect",
                "tool.settled": str(payload.get("status") or "settled"),
            }[event_type]
        elif event_type in {"approval.required", "approval.resolved"}:
            item_type = "approval_request"
            approval = payload.get("approval")
            approval_payload = approval if isinstance(approval, dict) else {}
            external_id = str(
                approval_payload.get("id")
                or payload.get("approval_id")
                or payload.get("id")
                or ""
            )
            if not external_id:
                tool_call_id = str(approval_payload.get("tool_call_id") or payload.get("tool_call_id") or "")
                tool_name = str(approval_payload.get("tool_name") or payload.get("tool_name") or payload.get("tool") or "")
                approval_row = connection.execute(
                    """
                    SELECT id FROM approvals
                    WHERE run_id = ? AND ((? <> '' AND tool_call_id = ?) OR (? <> '' AND tool_name = ?))
                    ORDER BY created_at ASC, id ASC LIMIT 1
                    """,
                    (run_id, tool_call_id, tool_call_id, tool_name, tool_name),
                ).fetchone()
                external_id = str(approval_row["id"]) if approval_row else "event_%s" % event_id
            status = "pending" if event_type == "approval.required" else str(payload.get("status") or "resolved")
        elif event_type == "source.added":
            item_type = "source"
            external_id = str(
                payload.get("id")
                or payload.get("source_id")
                or payload.get("citation")
                or payload.get("url")
                or "event_%s" % event_id
            )
            status = "available"
        elif event_type == "artifact.created":
            item_type = "artifact"
            artifact = payload.get("artifact")
            artifact_payload = artifact if isinstance(artifact, dict) else {}
            external_id = str(
                artifact_payload.get("id")
                or payload.get("artifact_id")
                or payload.get("id")
                or "event_%s" % event_id
            )
            status = "created"
        if item_type == "tool_call" and external_id and external_id.startswith("event_"):
            active_tool = connection.execute(
                """
                SELECT external_id FROM items
                WHERE run_id = ? AND turn_id = ? AND type = 'tool_call' AND status = 'in_progress'
                ORDER BY created_at ASC, id ASC LIMIT 1
                """,
                (run_id, turn_id),
            ).fetchone()
            if active_tool:
                external_id = str(active_tool["external_id"])
        if item_type is None or external_id is None:
            return None
        item_id = cls._upsert_item_row(
            connection,
            turn_id=turn_id,
            thread_id=str(run["thread_id"]),
            run_id=run_id,
            item_type=item_type,
            external_id=external_id,
            status=status,
            payload=payload,
            created_at=created_at,
        )
        return item_id

    @classmethod
    def _insert_terminal_message(
        cls,
        connection: sqlite3.Connection,
        run: sqlite3.Row,
        *,
        content: str,
        status: str,
        error: Optional[str],
        now: str,
    ) -> str:
        existing_id = str(run["output_message_id"] or "")
        if existing_id:
            return existing_id
        message_id = new_id("msg")
        metadata = {"run_status": status}
        if error:
            metadata["error"] = error
        connection.execute(
            """
            INSERT INTO messages (id, thread_id, run_id, role, content, metadata_json, created_at)
            VALUES (?, ?, ?, 'assistant', ?, ?, ?)
            """,
            (message_id, run["thread_id"], run["id"], content, _json_dump(metadata), now),
        )
        connection.execute("UPDATE threads SET updated_at = ? WHERE id = ?", (now, run["thread_id"]))
        if run["turn_id"]:
            cls._upsert_item_row(
                connection,
                turn_id=str(run["turn_id"]),
                thread_id=str(run["thread_id"]),
                run_id=str(run["id"]),
                item_type="agent_message",
                external_id=message_id,
                status="completed" if status == "completed" else status,
                payload={
                    "id": message_id,
                    "role": "assistant",
                    "content": content,
                    "metadata": metadata,
                },
                created_at=now,
            )
        return message_id

    @classmethod
    def _insert_event(
        cls,
        connection: sqlite3.Connection,
        run_id: str,
        event_type: str,
        payload: Dict[str, Any],
        created_at: str,
    ) -> int:
        run = connection.execute(
            "SELECT thread_id, turn_id FROM runs WHERE id = ?", (run_id,)
        ).fetchone()
        turn_id = run["turn_id"] if run else None
        canonical_type, canonical_payload = canonicalize_legacy_event(event_type, payload)
        sequence_row = connection.execute(
            "SELECT COALESCE(MAX(sequence), 0) AS value FROM events WHERE run_id = ?",
            (run_id,),
        ).fetchone()
        sequence = int(sequence_row["value"] or 0) + 1
        cursor = connection.execute(
            """
            INSERT INTO events (
                run_id, type, payload_json, created_at, schema_version, sequence, turn_id
            ) VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                run_id,
                canonical_type,
                _json_dump(canonical_payload),
                created_at,
                CANONICAL_EVENT_SCHEMA_VERSION,
                sequence,
                turn_id,
            ),
        )
        event_id = int(cursor.lastrowid)
        item_id = cls._project_event_item(
            connection,
            run_id=run_id,
            event_type=event_type,
            payload=payload,
            event_id=event_id,
            created_at=created_at,
        )
        if item_id:
            connection.execute("UPDATE events SET item_id = ? WHERE id = ?", (item_id, event_id))
        return event_id

    @staticmethod
    def _project_from_row(row: sqlite3.Row) -> Dict[str, Any]:
        keys = set(row.keys())
        return {
            "id": row["id"],
            "display_name": row["display_name"],
            "root_path": row["root_path"],
            "root_path_key": row["root_path_key"],
            "root_fingerprint": row["root_fingerprint"],
            "folder_name": row["folder_name"],
            "archived": bool(row["archived"]),
            "active_revision_id": row["active_revision_id"],
            "scan_status": row["scan_status"],
            "last_error": row["last_error"],
            "file_count": int(row["file_count"] or 0) if "file_count" in keys else 0,
            "table_count": int(row["table_count"] or 0) if "table_count" in keys else 0,
            "row_count": int(row["row_count"] or 0) if "row_count" in keys else 0,
            "warning_count": int(row["warning_count"] or 0) if "warning_count" in keys else 0,
            "revision_status": row["revision_status"] if "revision_status" in keys else None,
            "source_fingerprint": row["source_fingerprint"] if "source_fingerprint" in keys else None,
            "revision_hash": row["revision_hash"] if "revision_hash" in keys else None,
            "catalog_hash": row["catalog_hash"] if "catalog_hash" in keys else None,
            "database_path": row["database_path"] if "database_path" in keys else None,
            "revision_completed_at": (
                row["revision_completed_at"] if "revision_completed_at" in keys else None
            ),
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
            "last_opened_at": row["last_opened_at"],
        }

    @staticmethod
    def _project_revision_from_row(row: sqlite3.Row) -> Dict[str, Any]:
        keys = set(row.keys())
        return {
            "id": row["id"],
            "project_id": row["project_id"],
            "status": row["status"],
            "source_fingerprint": row["source_fingerprint"],
            "revision_hash": row["revision_hash"] if "revision_hash" in keys else "",
            "catalog_hash": row["catalog_hash"],
            "catalog": _json_load(row["catalog_json"], {}) if "catalog_json" in keys else {},
            "database_path": row["database_path"],
            "file_count": int(row["file_count"] or 0),
            "table_count": int(row["table_count"] or 0),
            "row_count": int(row["row_count"] or 0),
            "warning_count": int(row["warning_count"] or 0),
            "created_at": row["created_at"],
            "completed_at": row["completed_at"],
            "error": row["error"],
        }

    @staticmethod
    def _thread_from_row(row: sqlite3.Row) -> Dict[str, Any]:
        keys = set(row.keys())
        return {
            "id": row["id"],
            "title": row["title"],
            "project_id": row["project_id"] if "project_id" in keys else None,
            "archived": bool(row["archived"]),
            "message_count": int(row["message_count"]) if "message_count" in keys else 0,
            "last_message": row["last_message"] if "last_message" in keys else None,
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
        }

    @staticmethod
    def _message_from_row(row: sqlite3.Row) -> Dict[str, Any]:
        metadata = _json_load(row["metadata_json"], {})
        message = {
            "id": row["id"],
            "thread_id": row["thread_id"],
            "run_id": row["run_id"],
            "role": row["role"],
            "content": row["content"],
            "metadata": metadata,
            "created_at": row["created_at"],
        }
        for key in (
            "skill",
            "model",
            "tool_calls",
            "sources",
            "artifacts",
            "trace",
            "attachments",
            "error",
            "run_status",
        ):
            if key in metadata:
                message[key] = metadata[key]
        return message

    @staticmethod
    def _turn_from_row(row: sqlite3.Row) -> Dict[str, Any]:
        return {
            "id": row["id"],
            "thread_id": row["thread_id"],
            "trigger_message_id": row["trigger_message_id"],
            "status": row["status"],
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
            "completed_at": row["completed_at"],
        }

    @staticmethod
    def _item_from_row(row: sqlite3.Row) -> Dict[str, Any]:
        return {
            "id": row["id"],
            "thread_id": row["thread_id"],
            "turn_id": row["turn_id"],
            "run_id": row["run_id"],
            "type": row["type"],
            "external_id": row["external_id"],
            "status": row["status"],
            "payload": _json_load(row["payload_json"], {}),
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
        }

    @staticmethod
    def _run_from_row(row: sqlite3.Row) -> Dict[str, Any]:
        keys = set(row.keys())
        return {
            "id": row["id"],
            "thread_id": row["thread_id"],
            "project_id": row["project_id"] if "project_id" in keys else None,
            "project_revision_id": row["project_revision_id"] if "project_revision_id" in keys else None,
            "trigger_message_id": row["trigger_message_id"],
            "retry_of_run_id": row["retry_of_run_id"],
            "output_message_id": row["output_message_id"],
            "status": row["status"],
            "attempt": int(row["attempt"]),
            "cancel_requested": bool(row["cancel_requested"]),
            "error": row["error"],
            "result": _json_load(row["result_json"], {}),
            "approved_tools": _json_load(row["approved_tools_json"], [])
            if "approved_tools_json" in keys
            else [],
            "has_runtime_state": bool(_json_load(row["runtime_state_json"], {}))
            if "runtime_state_json" in keys
            else False,
            "created_at": row["created_at"],
            "started_at": row["started_at"],
            "completed_at": row["completed_at"],
            "updated_at": row["updated_at"],
        }

    @staticmethod
    def _event_from_row(row: sqlite3.Row) -> Dict[str, Any]:
        canonical = canonical_event_from_row(
            {
                "id": int(row["id"]),
                "sequence": int(row["sequence"]) if "sequence" in row.keys() else 0,
                "schema_version": int(row["schema_version"]) if "schema_version" in row.keys() else 1,
                "run_id": row["run_id"],
                "turn_id": row["turn_id"] if "turn_id" in row.keys() else None,
                "item_id": row["item_id"] if "item_id" in row.keys() else None,
                "type": row["type"],
                "payload": _json_load(row["payload_json"], {}),
                "created_at": row["created_at"],
            }
        )
        return project_v1_event(canonical)

    @staticmethod
    def _approval_from_row(row: sqlite3.Row) -> Dict[str, Any]:
        return {
            "id": row["id"],
            "run_id": row["run_id"],
            "tool_call_id": row["tool_call_id"],
            "tool_name": row["tool_name"],
            "input": _json_load(row["input_json"], {}),
            "reason": row["reason"] if "reason" in set(row.keys()) else None,
            "risk_level": row["risk_level"] if "risk_level" in set(row.keys()) else "high",
            "policy": _json_load(row["policy_json"], {}) if "policy_json" in set(row.keys()) else {},
            "status": row["status"],
            "remember": bool(row["remember"]) if "remember" in set(row.keys()) else False,
            "decision_note": row["decision_note"],
            "created_at": row["created_at"],
            "decided_at": row["decided_at"],
        }

    @staticmethod
    def _artifact_from_row(row: sqlite3.Row) -> Dict[str, Any]:
        return {
            "id": row["id"],
            "run_id": row["run_id"],
            "message_id": row["message_id"],
            "kind": row["kind"],
            "name": row["name"],
            "path": row["path"],
            "download_url": "/api/artifacts/%s/download" % row["id"],
            "metadata": _json_load(row["metadata_json"], {}),
            "created_at": row["created_at"],
        }
