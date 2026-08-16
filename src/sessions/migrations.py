"""Versioned SQLite schema migrations with verified online backups."""

from __future__ import annotations

import json
import sqlite3
import tempfile
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Sequence



class MigrationError(RuntimeError):
    """Raised when a database cannot be backed up, migrated, or verified."""


@dataclass(frozen=True)
class Migration:
    version: int
    name: str
    apply: Callable[[sqlite3.Connection], None]


@dataclass(frozen=True)
class MigrationResult:
    from_version: int
    to_version: int
    backup_path: Path | None = None


_BASE_SCHEMA_STATEMENTS = (
    """
    CREATE TABLE IF NOT EXISTS threads (
        id TEXT PRIMARY KEY,
        title TEXT NOT NULL,
        archived INTEGER NOT NULL DEFAULT 0,
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS messages (
        id TEXT PRIMARY KEY,
        thread_id TEXT NOT NULL REFERENCES threads(id) ON DELETE CASCADE,
        run_id TEXT,
        role TEXT NOT NULL CHECK (role IN ('user', 'assistant', 'system', 'tool')),
        content TEXT NOT NULL,
        metadata_json TEXT NOT NULL DEFAULT '{}',
        created_at TEXT NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS runs (
        id TEXT PRIMARY KEY,
        thread_id TEXT NOT NULL REFERENCES threads(id) ON DELETE CASCADE,
        trigger_message_id TEXT NOT NULL REFERENCES messages(id) ON DELETE CASCADE,
        retry_of_run_id TEXT REFERENCES runs(id) ON DELETE SET NULL,
        output_message_id TEXT REFERENCES messages(id) ON DELETE SET NULL,
        status TEXT NOT NULL CHECK (
            status IN ('queued', 'running', 'requires_action', 'completed', 'failed', 'cancelled')
        ),
        attempt INTEGER NOT NULL DEFAULT 1,
        cancel_requested INTEGER NOT NULL DEFAULT 0,
        error TEXT,
        result_json TEXT NOT NULL DEFAULT '{}',
        runtime_state_json TEXT NOT NULL DEFAULT '{}',
        approved_tools_json TEXT NOT NULL DEFAULT '[]',
        created_at TEXT NOT NULL,
        started_at TEXT,
        completed_at TEXT,
        updated_at TEXT NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS events (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        run_id TEXT NOT NULL REFERENCES runs(id) ON DELETE CASCADE,
        type TEXT NOT NULL,
        payload_json TEXT NOT NULL DEFAULT '{}',
        created_at TEXT NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS approvals (
        id TEXT PRIMARY KEY,
        run_id TEXT NOT NULL REFERENCES runs(id) ON DELETE CASCADE,
        tool_call_id TEXT NOT NULL,
        tool_name TEXT NOT NULL,
        input_json TEXT NOT NULL DEFAULT '{}',
        reason TEXT,
        risk_level TEXT NOT NULL DEFAULT 'high',
        policy_json TEXT NOT NULL DEFAULT '{}',
        status TEXT NOT NULL CHECK (status IN ('pending', 'approved', 'rejected')),
        remember INTEGER NOT NULL DEFAULT 0,
        decision_note TEXT,
        created_at TEXT NOT NULL,
        decided_at TEXT,
        UNIQUE(run_id, tool_call_id)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS artifacts (
        id TEXT PRIMARY KEY,
        run_id TEXT NOT NULL REFERENCES runs(id) ON DELETE CASCADE,
        message_id TEXT REFERENCES messages(id) ON DELETE SET NULL,
        kind TEXT NOT NULL,
        name TEXT NOT NULL,
        path TEXT NOT NULL,
        metadata_json TEXT NOT NULL DEFAULT '{}',
        created_at TEXT NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS plugin_settings (
        name TEXT PRIMARY KEY,
        enabled INTEGER NOT NULL CHECK (enabled IN (0, 1)),
        updated_at TEXT NOT NULL
    )
    """,
)

_INDEX_STATEMENTS = (
    "CREATE INDEX IF NOT EXISTS idx_threads_updated_at ON threads(updated_at DESC)",
    "CREATE INDEX IF NOT EXISTS idx_messages_thread_created ON messages(thread_id, created_at, id)",
    "CREATE INDEX IF NOT EXISTS idx_runs_thread_created ON runs(thread_id, created_at DESC)",
    """
    CREATE UNIQUE INDEX IF NOT EXISTS idx_runs_one_active_per_thread
    ON runs(thread_id)
    WHERE status IN ('queued', 'running', 'requires_action')
    """,
    "CREATE INDEX IF NOT EXISTS idx_events_run_id ON events(run_id, id)",
    "CREATE INDEX IF NOT EXISTS idx_approvals_run_id ON approvals(run_id, status)",
    "CREATE INDEX IF NOT EXISTS idx_artifacts_run_id ON artifacts(run_id, created_at)",
    "CREATE INDEX IF NOT EXISTS idx_plugin_settings_updated_at ON plugin_settings(updated_at)",
)


def _table_columns(connection: sqlite3.Connection, table: str) -> set[str]:
    return {str(row[1]) for row in connection.execute("PRAGMA table_info(%s)" % table)}


def _ensure_column(
    connection: sqlite3.Connection,
    table: str,
    column: str,
    definition: str,
) -> None:
    if column not in _table_columns(connection, table):
        connection.execute("ALTER TABLE %s ADD COLUMN %s %s" % (table, column, definition))


def _create_baseline_schema(connection: sqlite3.Connection) -> None:
    for statement in _BASE_SCHEMA_STATEMENTS:
        connection.execute(statement)

    # Databases created by older application versions may predate these
    # columns even though they still report user_version=0.
    _ensure_column(connection, "runs", "runtime_state_json", "TEXT NOT NULL DEFAULT '{}'")
    _ensure_column(connection, "runs", "approved_tools_json", "TEXT NOT NULL DEFAULT '[]'")
    _ensure_column(connection, "approvals", "remember", "INTEGER NOT NULL DEFAULT 0")
    _ensure_column(connection, "approvals", "reason", "TEXT")
    _ensure_column(connection, "approvals", "risk_level", "TEXT NOT NULL DEFAULT 'high'")
    _ensure_column(connection, "approvals", "policy_json", "TEXT NOT NULL DEFAULT '{}'")

    for statement in _INDEX_STATEMENTS:
        connection.execute(statement)


def _add_execution_snapshot(connection: sqlite3.Connection) -> None:
    _ensure_column(connection, "runs", "execution_snapshot_json", "TEXT NOT NULL DEFAULT '{}'")
    _ensure_column(connection, "runs", "execution_snapshot_hash", "TEXT NOT NULL DEFAULT ''")
    _ensure_column(connection, "events", "schema_version", "INTEGER NOT NULL DEFAULT 1")


_CANONICAL_ITEM_TYPES = (
    "user_message",
    "agent_message",
    "tool_call",
    "approval_request",
    "source",
    "artifact",
)


def _stable_id(prefix: str, seed: str) -> str:
    """Return an id stable across repeated migrations of the same legacy rows."""

    return "%s_%s" % (prefix, uuid.uuid5(uuid.NAMESPACE_URL, seed).hex)


def _json_dump(value: object) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), default=str)


def _json_load(value: object, fallback: object) -> object:
    if not value:
        return fallback
    try:
        return json.loads(str(value))
    except (TypeError, json.JSONDecodeError):
        return fallback


def _canonical_item_status(event_type: str, payload: dict[str, object]) -> str:
    if event_type == "tool.started":
        return "in_progress"
    if event_type == "tool.completed":
        return "completed"
    if event_type == "tool.failed":
        return "failed"
    if event_type == "tool.cancelled":
        return "cancelled"
    if event_type == "approval.required":
        return "pending"
    if event_type == "approval.resolved":
        return str(payload.get("status") or "resolved")
    if event_type == "source.added":
        return "available"
    if event_type == "artifact.created":
        return "created"
    if event_type == "message.completed":
        return "completed"
    return "in_progress"


def _canonical_turn_status(run_status: str) -> str:
    return {
        "queued": "queued",
        "running": "in_progress",
        "requires_action": "waiting_for_approval",
        "completed": "completed",
        "failed": "failed",
        "cancelled": "cancelled",
    }.get(run_status, "queued")


def _foreign_key_errors(connection: sqlite3.Connection) -> list[str]:
    return [
        ":".join(str(value) for value in row)
        for row in connection.execute("PRAGMA foreign_key_check")
    ]


def _raise_on_foreign_key_errors(connection: sqlite3.Connection) -> None:
    errors = _foreign_key_errors(connection)
    if errors:
        raise MigrationError("canonical schema failed SQLite foreign_key_check: %s" % "; ".join(errors))


def _event_payload(row: sqlite3.Row) -> dict[str, object]:
    payload = _json_load(row["payload_json"], {})
    return payload if isinstance(payload, dict) else {}


def _event_item_descriptor(
    event_type: str,
    payload: dict[str, object],
    event_id: int,
    *,
    existing_agent_external_id: str | None,
) -> tuple[str, str, str] | None:
    """Map a historical Event to one canonical Item identity.

    The fallback is intentionally per domain object, not per event, for text
    deltas: old runtimes frequently emitted deltas without a message id.
    """

    if event_type in {"message.delta", "message.completed"}:
        message = payload.get("message")
        message_payload = message if isinstance(message, dict) else {}
        external_id = str(
            existing_agent_external_id
            or message_payload.get("id")
            or payload.get("message_id")
            or payload.get("id")
            or "agent_message"
        )
        if existing_agent_external_id:
            external_id = existing_agent_external_id
        return "agent_message", external_id, _canonical_item_status(event_type, payload)

    if event_type in {"tool.started", "tool.completed", "tool.failed", "tool.cancelled"}:
        tool = payload.get("tool_call")
        tool_payload = tool if isinstance(tool, dict) else {}
        external_id = str(
            tool_payload.get("tool_call_id")
            or tool_payload.get("call_id")
            or payload.get("tool_call_id")
            or payload.get("call_id")
            or payload.get("id")
            or "event_%s" % event_id
        )
        return "tool_call", external_id, _canonical_item_status(event_type, payload)

    if event_type in {"approval.required", "approval.resolved"}:
        approval = payload.get("approval")
        approval_payload = approval if isinstance(approval, dict) else {}
        external_id = str(
            approval_payload.get("id")
            or payload.get("approval_id")
            or payload.get("id")
            or "event_%s" % event_id
        )
        return "approval_request", external_id, _canonical_item_status(event_type, payload)

    if event_type == "source.added":
        external_id = str(
            payload.get("id")
            or payload.get("source_id")
            or payload.get("citation")
            or payload.get("url")
            or "event_%s" % event_id
        )
        return "source", external_id, _canonical_item_status(event_type, payload)

    if event_type == "artifact.created":
        artifact = payload.get("artifact")
        artifact_payload = artifact if isinstance(artifact, dict) else {}
        external_id = str(
            artifact_payload.get("id")
            or payload.get("artifact_id")
            or payload.get("id")
            or "event_%s" % event_id
        )
        return "artifact", external_id, _canonical_item_status(event_type, payload)

    return None


def _backfill_canonical_schema(connection: sqlite3.Connection) -> None:
    """Create Turn/Item projections and deterministically backfill old data."""

    connection.row_factory = sqlite3.Row
    connection.execute(
        """
        CREATE TABLE IF NOT EXISTS turns (
            id TEXT PRIMARY KEY,
            thread_id TEXT NOT NULL REFERENCES threads(id) ON DELETE CASCADE,
            trigger_message_id TEXT NOT NULL REFERENCES messages(id) ON DELETE CASCADE,
            status TEXT NOT NULL CHECK (
                status IN ('queued', 'in_progress', 'waiting_for_approval',
                           'completed', 'failed', 'cancelled')
            ),
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            completed_at TEXT
        )
        """
    )
    connection.execute(
        """
        CREATE TABLE IF NOT EXISTS items (
            id TEXT PRIMARY KEY,
            thread_id TEXT NOT NULL REFERENCES threads(id) ON DELETE CASCADE,
            turn_id TEXT NOT NULL REFERENCES turns(id) ON DELETE CASCADE,
            run_id TEXT REFERENCES runs(id) ON DELETE CASCADE,
            type TEXT NOT NULL CHECK (type IN ('user_message', 'agent_message',
                'tool_call', 'approval_request', 'source', 'artifact')),
            external_id TEXT NOT NULL,
            status TEXT NOT NULL,
            payload_json TEXT NOT NULL DEFAULT '{}',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        )
        """
    )
    _ensure_column(connection, "runs", "turn_id", "TEXT REFERENCES turns(id)")
    _ensure_column(connection, "runs", "attempt_ordinal", "INTEGER NOT NULL DEFAULT 1")
    _ensure_column(connection, "runs", "resume_count", "INTEGER")
    _ensure_column(connection, "events", "sequence", "INTEGER NOT NULL DEFAULT 0")
    _ensure_column(connection, "events", "turn_id", "TEXT REFERENCES turns(id)")
    _ensure_column(connection, "events", "item_id", "TEXT REFERENCES items(id)")

    runs = connection.execute("SELECT * FROM runs ORDER BY created_at ASC, id ASC").fetchall()
    run_by_id = {str(row["id"]): row for row in runs}
    root_by_run: dict[str, str] = {}
    visiting: set[str] = set()

    def resolve_root(run_id: str) -> str:
        if run_id in root_by_run:
            return root_by_run[run_id]
        if run_id in visiting:
            raise MigrationError("retry chain contains a cycle at run %s" % run_id)
        row = run_by_id.get(run_id)
        if row is None:
            raise MigrationError("retry chain references missing run %s" % run_id)
        visiting.add(run_id)
        parent_id = str(row["retry_of_run_id"] or "")
        if not parent_id:
            root_id = run_id
        else:
            parent = run_by_id.get(parent_id)
            if parent is None:
                raise MigrationError("run %s references missing retry parent %s" % (run_id, parent_id))
            if str(parent["thread_id"]) != str(row["thread_id"]):
                raise MigrationError("retry chain changes thread for run %s" % run_id)
            if str(parent["trigger_message_id"]) != str(row["trigger_message_id"]):
                raise MigrationError("retry chain changes trigger message for run %s" % run_id)
            root_id = resolve_root(parent_id)
        visiting.remove(run_id)
        root_by_run[run_id] = root_id
        return root_id

    for row in runs:
        resolve_root(str(row["id"]))

    for row in runs:
        trigger = connection.execute(
            "SELECT thread_id, role FROM messages WHERE id = ?",
            (row["trigger_message_id"],),
        ).fetchone()
        if not trigger:
            raise MigrationError(
                "run %s references missing trigger message %s"
                % (row["id"], row["trigger_message_id"])
            )
        if str(trigger["thread_id"]) != str(row["thread_id"]):
            raise MigrationError("run %s trigger message belongs to another thread" % row["id"])
        if str(trigger["role"]) != "user":
            raise MigrationError("run %s trigger message is not a user message" % row["id"])

    runs_by_root: dict[str, list[sqlite3.Row]] = {}
    for row in runs:
        runs_by_root.setdefault(root_by_run[str(row["id"])], []).append(row)

    turn_by_root: dict[str, str] = {}
    turn_by_run: dict[str, str] = {}
    for root_id, grouped_runs in runs_by_root.items():
        root = run_by_id[root_id]
        turn_id = _stable_id("turn", root_id)
        turn_by_root[root_id] = turn_id
        for row in grouped_runs:
            turn_by_run[str(row["id"])] = turn_id
        latest = max(grouped_runs, key=lambda row: (str(row["updated_at"]), str(row["id"])))
        latest_status = str(latest["status"])
        completed_at = latest["completed_at"] if latest_status in {"completed", "failed", "cancelled"} else None
        connection.execute(
            """
            INSERT OR IGNORE INTO turns (
                id, thread_id, trigger_message_id, status, created_at, updated_at, completed_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                turn_id,
                root["thread_id"],
                root["trigger_message_id"],
                _canonical_turn_status(latest_status),
                root["created_at"],
                latest["updated_at"],
                completed_at,
            ),
        )
        ordered = sorted(
            grouped_runs,
            key=lambda row: (0 if str(row["id"]) == root_id else 1, str(row["created_at"]), str(row["id"])),
        )
        for ordinal, row in enumerate(ordered, start=1):
            run_id = str(row["id"])
            event_rows = connection.execute(
                "SELECT type, payload_json FROM events WHERE run_id = ? ORDER BY id ASC",
                (run_id,),
            ).fetchall()
            running_count = 0
            for event_row in event_rows:
                if str(event_row["type"]) != "run.status":
                    continue
                payload = _json_load(event_row["payload_json"], {})
                if isinstance(payload, dict) and payload.get("status") == "running":
                    running_count += 1
            if running_count:
                resume_count: int | None = max(0, running_count - 1)
            elif str(row["status"]) == "queued":
                resume_count = 0
            else:
                resume_count = None
            connection.execute(
                "UPDATE runs SET turn_id = ?, attempt_ordinal = ?, resume_count = ? WHERE id = ?",
                (turn_id, ordinal, resume_count, run_id),
            )

    # Existing Events retain their global integer IDs; sequence is a per-Run
    # cursor assigned strictly in that ID order.
    for run_id, turn_id in turn_by_run.items():
        event_rows = connection.execute(
            "SELECT id FROM events WHERE run_id = ? ORDER BY id ASC", (run_id,)
        ).fetchall()
        for sequence, row in enumerate(event_rows, start=1):
            connection.execute(
                "UPDATE events SET sequence = ?, turn_id = ? WHERE id = ?",
                (sequence, turn_id, row["id"]),
            )

    item_ids: dict[tuple[str, str, str], str] = {}
    agent_item_by_run: dict[str, str] = {}
    agent_external_by_run: dict[str, str] = {}

    def upsert_item(
        *,
        turn_id: str,
        thread_id: str,
        run_id: str | None,
        item_type: str,
        external_id: str,
        status: str,
        payload: dict[str, object],
        created_at: str,
        item_id: str | None = None,
    ) -> str:
        key = (str(run_id or ""), item_type, external_id)
        existing_id = item_ids.get(key)
        if existing_id:
            connection.execute(
                "UPDATE items SET status = ?, payload_json = ?, updated_at = ? WHERE id = ?",
                (status, _json_dump(payload), created_at, existing_id),
            )
            return existing_id
        item_id = item_id or _stable_id(
            "item", "%s/%s/%s/%s" % (turn_id, run_id or "", item_type, external_id)
        )
        connection.execute(
            """
            INSERT OR IGNORE INTO items (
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
        item_ids[key] = item_id
        return item_id

    # Message rows are the most reliable source for durable user/assistant
    # Items.  Event projections below then attach lifecycle facts to them.
    for row in connection.execute("SELECT * FROM messages ORDER BY rowid ASC").fetchall():
        message_id = str(row["id"])
        run_id = str(row["run_id"] or "")
        if str(row["role"]) == "user":
            matching_runs = [item for item in runs if str(item["trigger_message_id"]) == message_id]
            for matching_run in matching_runs:
                root_run_id = root_by_run[str(matching_run["id"])]
                turn_id = turn_by_run[root_run_id]
                upsert_item(
                    turn_id=turn_id,
                    thread_id=str(row["thread_id"]),
                    run_id=root_run_id,
                    item_type="user_message",
                    external_id=message_id,
                    status="completed",
                    payload={
                        "id": message_id,
                        "role": row["role"],
                        "content": row["content"],
                        "metadata": _json_load(row["metadata_json"], {}),
                    },
                    created_at=str(row["created_at"]),
                )
        elif str(row["role"]) == "assistant" and run_id in turn_by_run:
            turn_id = turn_by_run[run_id]
            item_id = upsert_item(
                turn_id=turn_id,
                thread_id=str(row["thread_id"]),
                run_id=run_id,
                item_type="agent_message",
                external_id=message_id,
                status="completed",
                payload={
                    "id": message_id,
                    "role": row["role"],
                    "content": row["content"],
                    "metadata": _json_load(row["metadata_json"], {}),
                },
                created_at=str(row["created_at"]),
            )
            agent_item_by_run[run_id] = item_id
            agent_external_by_run[run_id] = message_id

    # Prefer a domain message identity visible in Events over a synthetic
    # fallback. This lets historical deltas and completion facts converge on
    # one Item even when no assistant Message row was written before a crash.
    for run_id in turn_by_run:
        if run_id in agent_external_by_run:
            continue
        for event_row in connection.execute(
            "SELECT id, type, payload_json FROM events WHERE run_id = ? ORDER BY id ASC",
            (run_id,),
        ).fetchall():
            if str(event_row["type"]) not in {"message.delta", "message.completed"}:
                continue
            payload = _event_payload(event_row)
            message = payload.get("message")
            message_payload = message if isinstance(message, dict) else {}
            message_id = message_payload.get("id") or payload.get("message_id")
            if message_id:
                agent_external_by_run[run_id] = str(message_id)
                break
        if run_id not in agent_external_by_run:
            first_message_event = connection.execute(
                """
                SELECT id FROM events WHERE run_id = ?
                  AND type IN ('message.delta', 'message.completed')
                ORDER BY id ASC LIMIT 1
                """,
                (run_id,),
            ).fetchone()
            if first_message_event:
                agent_external_by_run[run_id] = "event_%s" % first_message_event["id"]

    for event_row in connection.execute("SELECT * FROM events ORDER BY id ASC").fetchall():
        run_id = str(event_row["run_id"])
        turn_id = turn_by_run.get(run_id)
        if not turn_id:
            continue
        payload = _event_payload(event_row)
        descriptor = _event_item_descriptor(
            str(event_row["type"]),
            payload,
            int(event_row["id"]),
            existing_agent_external_id=agent_external_by_run.get(run_id),
        )
        if descriptor is None:
            continue
        item_type, external_id, status = descriptor
        if item_type == "approval_request" and external_id.startswith("event_"):
            approval_payload = payload.get("approval")
            approval_dict = approval_payload if isinstance(approval_payload, dict) else {}
            tool_call_id = str(approval_dict.get("tool_call_id") or payload.get("tool_call_id") or "")
            tool_name = str(approval_dict.get("tool_name") or payload.get("tool") or "")
            approval_rows = connection.execute(
                """
                SELECT id FROM approvals
                WHERE run_id = ? AND ((? <> '' AND tool_call_id = ?) OR (? <> '' AND tool_name = ?))
                ORDER BY created_at ASC, id ASC
                """,
                (run_id, tool_call_id, tool_call_id, tool_name, tool_name),
            ).fetchall()
            if len(approval_rows) == 1:
                external_id = str(approval_rows[0]["id"])
        if item_type == "tool_call" and external_id.startswith("event_"):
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
        run = run_by_id[run_id]
        item_id = upsert_item(
            turn_id=turn_id,
            thread_id=str(run["thread_id"]),
            run_id=run_id,
            item_type=item_type,
            external_id=external_id,
            status=status,
            payload=payload,
            created_at=str(event_row["created_at"]),
            item_id=agent_item_by_run.get(run_id) if item_type == "agent_message" else None,
        )
        if item_type == "agent_message":
            agent_item_by_run[run_id] = item_id
        connection.execute("UPDATE events SET item_id = ? WHERE id = ?", (item_id, event_row["id"]))

    # Rows may exist without their corresponding lifecycle Event in old
    # databases; materialize those facts too.
    for row in connection.execute("SELECT * FROM approvals ORDER BY created_at ASC, id ASC").fetchall():
        run_id = str(row["run_id"])
        turn_id = turn_by_run.get(run_id)
        if not turn_id:
            continue
        run = run_by_id[run_id]
        upsert_item(
            turn_id=turn_id,
            thread_id=str(run["thread_id"]),
            run_id=run_id,
            item_type="approval_request",
            external_id=str(row["id"]),
            status=str(row["status"]),
            payload={
                "id": row["id"],
                "tool_call_id": row["tool_call_id"],
                "tool_name": row["tool_name"],
                "input": _json_load(row["input_json"], {}),
                "status": row["status"],
                "decision_note": row["decision_note"],
            },
            created_at=str(row["created_at"]),
        )
    for row in connection.execute("SELECT * FROM artifacts ORDER BY created_at ASC, id ASC").fetchall():
        run_id = str(row["run_id"])
        turn_id = turn_by_run.get(run_id)
        if not turn_id:
            continue
        run = run_by_id[run_id]
        upsert_item(
            turn_id=turn_id,
            thread_id=str(run["thread_id"]),
            run_id=run_id,
            item_type="artifact",
            external_id=str(row["id"]),
            status="created",
            payload={
                "id": row["id"],
                "kind": row["kind"],
                "name": row["name"],
                "path": row["path"],
                "metadata": _json_load(row["metadata_json"], {}),
            },
            created_at=str(row["created_at"]),
        )

    connection.execute("CREATE INDEX IF NOT EXISTS idx_turns_thread_created ON turns(thread_id, created_at DESC, id)")
    connection.execute("CREATE INDEX IF NOT EXISTS idx_turns_status ON turns(status, updated_at DESC)")
    connection.execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS idx_runs_turn_attempt "
        "ON runs(turn_id, attempt_ordinal)"
    )
    connection.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_events_run_sequence ON events(run_id, sequence)")
    connection.execute("CREATE INDEX IF NOT EXISTS idx_events_turn_sequence ON events(turn_id, sequence, id)")
    connection.execute("CREATE INDEX IF NOT EXISTS idx_items_turn_created ON items(turn_id, created_at, id)")
    connection.execute("CREATE INDEX IF NOT EXISTS idx_items_run_created ON items(run_id, created_at, id)")
    connection.execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS idx_items_identity "
        "ON items(turn_id, COALESCE(run_id, ''), type, external_id)"
    )
    _raise_on_foreign_key_errors(connection)


def _add_canonical_turn_items(connection: sqlite3.Connection) -> None:
    _backfill_canonical_schema(connection)
    # Tool intent/effect/settlement is an additive Harness contract.  Keep it
    # inside the canonical migration so existing databases remain compatible
    # at schema version 3 while gaining the durable boundary lazily.
    connection.execute(
        """
        CREATE TABLE IF NOT EXISTS tool_intents (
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
    # v3 databases created before the durable Tool boundary may already have
    # this table without the reserved Item identity column.  Keep the schema
    # version stable during the strangler migration and add the column
    # idempotently for both fresh and existing databases.
    _ensure_column(connection, "tool_intents", "item_id", "TEXT REFERENCES items(id) ON DELETE SET NULL")
    _ensure_column(connection, "tool_intents", "logical_idempotency_key", "TEXT")
    connection.execute(
        "UPDATE tool_intents SET logical_idempotency_key = idempotency_key "
        "WHERE logical_idempotency_key IS NULL OR logical_idempotency_key = ''"
    )
    connection.execute(
        "CREATE INDEX IF NOT EXISTS idx_tool_intents_run_created "
        "ON tool_intents(run_id, created_at, id)"
    )
    connection.execute(
        "CREATE INDEX IF NOT EXISTS idx_tool_intents_state "
        "ON tool_intents(state, updated_at)"
    )
    connection.execute(
        "CREATE INDEX IF NOT EXISTS idx_tool_intents_logical_key "
        "ON tool_intents(turn_id, logical_idempotency_key)"
    )
    connection.execute(
        "CREATE INDEX IF NOT EXISTS idx_tool_intents_item_id "
        "ON tool_intents(item_id)"
    )


def _add_folder_backed_projects(connection: sqlite3.Connection) -> None:
    """Add durable local-folder Projects without reclassifying legacy Threads."""

    connection.execute(
        """
        CREATE TABLE IF NOT EXISTS projects (
            id TEXT PRIMARY KEY,
            display_name TEXT NOT NULL,
            root_path TEXT NOT NULL,
            root_path_key TEXT NOT NULL UNIQUE,
            root_fingerprint TEXT NOT NULL,
            folder_name TEXT NOT NULL,
            archived INTEGER NOT NULL DEFAULT 0 CHECK (archived IN (0, 1)),
            active_revision_id TEXT,
            scan_status TEXT NOT NULL DEFAULT 'idle' CHECK (
                scan_status IN (
                    'idle', 'scanning', 'ready', 'ready_with_warnings',
                    'stale', 'empty', 'missing', 'error'
                )
            ),
            last_error TEXT,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            last_opened_at TEXT NOT NULL
        )
        """
    )
    connection.execute(
        """
        CREATE TABLE IF NOT EXISTS project_revisions (
            id TEXT PRIMARY KEY,
            project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
            status TEXT NOT NULL CHECK (
                status IN ('building', 'ready', 'ready_with_warnings', 'failed')
            ),
            source_fingerprint TEXT NOT NULL DEFAULT '',
            catalog_hash TEXT NOT NULL DEFAULT '',
            catalog_json TEXT NOT NULL DEFAULT '{}',
            database_path TEXT NOT NULL DEFAULT '',
            file_count INTEGER NOT NULL DEFAULT 0 CHECK (file_count >= 0),
            table_count INTEGER NOT NULL DEFAULT 0 CHECK (table_count >= 0),
            row_count INTEGER NOT NULL DEFAULT 0 CHECK (row_count >= 0),
            warning_count INTEGER NOT NULL DEFAULT 0 CHECK (warning_count >= 0),
            created_at TEXT NOT NULL,
            completed_at TEXT,
            error TEXT
        )
        """
    )
    connection.execute(
        """
        CREATE TABLE IF NOT EXISTS project_files (
            id TEXT PRIMARY KEY,
            revision_id TEXT NOT NULL REFERENCES project_revisions(id) ON DELETE CASCADE,
            relative_path TEXT NOT NULL,
            format TEXT NOT NULL,
            size_bytes INTEGER NOT NULL DEFAULT 0 CHECK (size_bytes >= 0),
            modified_ns INTEGER NOT NULL DEFAULT 0 CHECK (modified_ns >= 0),
            content_hash TEXT NOT NULL DEFAULT '',
            import_status TEXT NOT NULL CHECK (
                import_status IN ('imported', 'ignored', 'warning', 'failed')
            ),
            table_name TEXT,
            error TEXT,
            UNIQUE(revision_id, relative_path)
        )
        """
    )
    connection.execute(
        """
        CREATE TABLE IF NOT EXISTS project_tables (
            id TEXT PRIMARY KEY,
            revision_id TEXT NOT NULL REFERENCES project_revisions(id) ON DELETE CASCADE,
            name TEXT NOT NULL,
            source_file_id TEXT REFERENCES project_files(id) ON DELETE SET NULL,
            source_name TEXT NOT NULL,
            row_count INTEGER NOT NULL DEFAULT 0 CHECK (row_count >= 0),
            column_count INTEGER NOT NULL DEFAULT 0 CHECK (column_count >= 0),
            profile_json TEXT NOT NULL DEFAULT '{}',
            created_at TEXT NOT NULL,
            UNIQUE(revision_id, name)
        )
        """
    )
    connection.execute(
        """
        CREATE TABLE IF NOT EXISTS project_columns (
            id TEXT PRIMARY KEY,
            table_id TEXT NOT NULL REFERENCES project_tables(id) ON DELETE CASCADE,
            ordinal INTEGER NOT NULL CHECK (ordinal >= 0),
            name TEXT NOT NULL,
            source_name TEXT NOT NULL,
            data_type TEXT NOT NULL,
            nullable INTEGER NOT NULL DEFAULT 1 CHECK (nullable IN (0, 1)),
            profile_json TEXT NOT NULL DEFAULT '{}',
            UNIQUE(table_id, ordinal),
            UNIQUE(table_id, name)
        )
        """
    )

    _ensure_column(connection, "threads", "project_id", "TEXT REFERENCES projects(id) ON DELETE RESTRICT")
    _ensure_column(connection, "runs", "project_id", "TEXT REFERENCES projects(id) ON DELETE RESTRICT")
    _ensure_column(
        connection,
        "runs",
        "project_revision_id",
        "TEXT REFERENCES project_revisions(id) ON DELETE RESTRICT",
    )

    connection.execute(
        "CREATE INDEX IF NOT EXISTS idx_projects_last_opened "
        "ON projects(archived, last_opened_at DESC, id)"
    )
    connection.execute(
        "CREATE INDEX IF NOT EXISTS idx_project_revisions_project_created "
        "ON project_revisions(project_id, created_at DESC, id)"
    )
    connection.execute(
        "CREATE INDEX IF NOT EXISTS idx_project_files_revision_path "
        "ON project_files(revision_id, relative_path)"
    )
    connection.execute(
        "CREATE INDEX IF NOT EXISTS idx_project_tables_revision_name "
        "ON project_tables(revision_id, name)"
    )
    connection.execute(
        "CREATE INDEX IF NOT EXISTS idx_project_columns_table_ordinal "
        "ON project_columns(table_id, ordinal)"
    )
    connection.execute(
        "CREATE INDEX IF NOT EXISTS idx_threads_project_updated "
        "ON threads(project_id, updated_at DESC, id)"
    )
    connection.execute(
        "CREATE INDEX IF NOT EXISTS idx_runs_project_created "
        "ON runs(project_id, created_at DESC, id)"
    )

    connection.execute("DROP TRIGGER IF EXISTS trg_threads_project_immutable")
    connection.execute(
        """
        CREATE TRIGGER trg_threads_project_immutable
        BEFORE UPDATE OF project_id ON threads
        WHEN OLD.project_id IS NOT NEW.project_id
        BEGIN
            SELECT RAISE(ABORT, 'thread project_id is immutable');
        END
        """
    )
    connection.execute("DROP TRIGGER IF EXISTS trg_projects_active_revision_valid")
    connection.execute(
        """
        CREATE TRIGGER trg_projects_active_revision_valid
        BEFORE UPDATE OF active_revision_id ON projects
        WHEN NEW.active_revision_id IS NOT NULL
          AND NOT EXISTS (
              SELECT 1 FROM project_revisions r
              WHERE r.id = NEW.active_revision_id
                AND r.project_id = NEW.id
                AND r.status IN ('ready', 'ready_with_warnings')
          )
        BEGIN
            SELECT RAISE(ABORT, 'active revision does not belong to project');
        END
        """
    )
    connection.execute("DROP TRIGGER IF EXISTS trg_runs_project_insert_valid")
    connection.execute(
        """
        CREATE TRIGGER trg_runs_project_insert_valid
        BEFORE INSERT ON runs
        WHEN (SELECT project_id FROM threads WHERE id = NEW.thread_id) IS NOT NEW.project_id
          OR (
              NEW.project_revision_id IS NOT NULL
              AND NOT EXISTS (
                  SELECT 1 FROM project_revisions r
                  WHERE r.id = NEW.project_revision_id
                    AND r.project_id = NEW.project_id
                    AND r.status IN ('ready', 'ready_with_warnings')
              )
          )
        BEGIN
            SELECT RAISE(ABORT, 'run project binding is invalid');
        END
        """
    )
    connection.execute("DROP TRIGGER IF EXISTS trg_runs_project_update_valid")
    connection.execute(
        """
        CREATE TRIGGER trg_runs_project_update_valid
        BEFORE UPDATE OF thread_id, project_id, project_revision_id ON runs
        WHEN (SELECT project_id FROM threads WHERE id = NEW.thread_id) IS NOT NEW.project_id
          OR (
              NEW.project_revision_id IS NOT NULL
              AND NOT EXISTS (
                  SELECT 1 FROM project_revisions r
                  WHERE r.id = NEW.project_revision_id
                    AND r.project_id = NEW.project_id
                    AND r.status IN ('ready', 'ready_with_warnings')
              )
          )
        BEGIN
            SELECT RAISE(ABORT, 'run project binding is invalid');
        END
        """
    )
    _raise_on_foreign_key_errors(connection)


def _stabilize_project_revision_contract(connection: sqlite3.Connection) -> None:
    """Add immutable revision identity and repair early v4 development databases."""

    _ensure_column(connection, "project_revisions", "catalog_json", "TEXT NOT NULL DEFAULT '{}'")
    _ensure_column(connection, "project_revisions", "revision_hash", "TEXT NOT NULL DEFAULT ''")
    _raise_on_foreign_key_errors(connection)


MIGRATIONS: tuple[Migration, ...] = (
    Migration(1, "baseline_schema", _create_baseline_schema),
    Migration(2, "execution_snapshot", _add_execution_snapshot),
    Migration(3, "canonical_turn_items", _add_canonical_turn_items),
    Migration(4, "folder_backed_projects", _add_folder_backed_projects),
    Migration(5, "project_revision_contract", _stabilize_project_revision_contract),
)

LATEST_SCHEMA_VERSION = MIGRATIONS[-1].version


def _validate_migrations(migrations: Sequence[Migration]) -> None:
    versions = [migration.version for migration in migrations]
    if versions != list(range(1, len(migrations) + 1)):
        raise MigrationError("SQLite migrations must use contiguous versions starting at 1")


def _integrity_errors(connection: sqlite3.Connection) -> list[str]:
    return [str(row[0]) for row in connection.execute("PRAGMA integrity_check") if str(row[0]) != "ok"]


def verify_database_integrity(connection: sqlite3.Connection, *, label: str = "database") -> None:
    """Raise ``MigrationError`` when SQLite reports structural corruption."""

    try:
        errors = _integrity_errors(connection)
    except sqlite3.Error as exc:
        raise MigrationError("%s could not run SQLite integrity_check: %s" % (label, exc)) from exc
    if errors:
        raise MigrationError("%s failed SQLite integrity_check: %s" % (label, "; ".join(errors)))


def restore_backup_smoke_test(backup_path: str | Path) -> None:
    """Restore a backup into a disposable database and verify the result."""

    source_path = Path(backup_path).expanduser().resolve()
    if not source_path.is_file():
        raise MigrationError("SQLite backup does not exist: %s" % source_path)

    try:
        with tempfile.TemporaryDirectory(prefix="knowledge-agent-restore-", dir=source_path.parent) as directory:
            restored_path = Path(directory) / "restored.db"
            with sqlite3.connect(str(source_path)) as backup_connection:
                backup_version = int(backup_connection.execute("PRAGMA user_version").fetchone()[0])
                backup_schema_count = int(
                    backup_connection.execute(
                        "SELECT COUNT(*) FROM sqlite_master WHERE type IN ('table', 'index', 'trigger', 'view')"
                    ).fetchone()[0]
                )
                verify_database_integrity(backup_connection, label="SQLite backup")
                with sqlite3.connect(str(restored_path)) as restored_connection:
                    backup_connection.backup(restored_connection)
                    verify_database_integrity(restored_connection, label="restored SQLite backup")
                    restored_version = int(restored_connection.execute("PRAGMA user_version").fetchone()[0])
                    restored_schema_count = int(
                        restored_connection.execute(
                            "SELECT COUNT(*) FROM sqlite_master WHERE type IN ('table', 'index', 'trigger', 'view')"
                        ).fetchone()[0]
                    )
            if (restored_version, restored_schema_count) != (backup_version, backup_schema_count):
                raise MigrationError("SQLite backup restore smoke test produced different schema metadata")
    except MigrationError:
        raise
    except (OSError, sqlite3.Error) as exc:
        raise MigrationError("SQLite backup restore smoke test failed: %s" % exc) from exc


def create_verified_backup(
    source_connection: sqlite3.Connection,
    database_path: str | Path,
    *,
    from_version: int,
    to_version: int,
) -> Path:
    """Create, integrity-check, and restore-test a consistent SQLite backup."""

    source_path = Path(database_path).expanduser().resolve()
    backup_path = source_path.with_name(
        "%s.pre-migration-v%d-to-v%d-%s.bak"
        % (source_path.name, from_version, to_version, uuid.uuid4().hex)
    )
    try:
        with sqlite3.connect(str(backup_path)) as backup_connection:
            source_connection.backup(backup_connection)
        with sqlite3.connect(str(backup_path)) as backup_connection:
            verify_database_integrity(backup_connection, label="SQLite backup")
        restore_backup_smoke_test(backup_path)
    except MigrationError:
        backup_path.unlink(missing_ok=True)
        raise
    except (OSError, sqlite3.Error) as exc:
        backup_path.unlink(missing_ok=True)
        raise MigrationError("Could not create a verified SQLite backup: %s" % exc) from exc
    return backup_path


def run_migrations(
    connection: sqlite3.Connection,
    *,
    database_path: str | Path | None = None,
    existing_file: bool = False,
    migrations: Sequence[Migration] = MIGRATIONS,
) -> MigrationResult:
    """Apply all pending migrations atomically and update ``user_version``."""

    _validate_migrations(migrations)
    try:
        current_version = int(connection.execute("PRAGMA user_version").fetchone()[0])
    except sqlite3.Error as exc:
        raise MigrationError("Could not read the SQLite schema version: %s" % exc) from exc
    latest_version = migrations[-1].version if migrations else 0
    if current_version > latest_version:
        raise MigrationError(
            "Database schema version %d is newer than this application supports (%d)"
            % (current_version, latest_version)
        )
    if current_version == latest_version:
        return MigrationResult(current_version, current_version)

    backup_path = None
    if existing_file:
        if database_path is None:
            raise MigrationError("A database path is required to back up an existing SQLite database")
        backup_path = create_verified_backup(
            connection,
            database_path,
            from_version=current_version,
            to_version=latest_version,
        )

    pending = [migration for migration in migrations if migration.version > current_version]
    active_migration: Migration | None = None
    try:
        connection.execute("BEGIN IMMEDIATE")
        for migration in pending:
            active_migration = migration
            migration.apply(connection)
            connection.execute("PRAGMA user_version = %d" % migration.version)
        verify_database_integrity(connection, label="migrated database")
        connection.commit()
    except Exception as exc:
        connection.rollback()
        try:
            verify_database_integrity(connection, label="original database after migration rollback")
        except MigrationError as integrity_exc:
            recovery = " Restore from %s." % backup_path if backup_path else ""
            raise MigrationError(
                "SQLite migration failed and rollback integrity could not be verified.%s" % recovery
            ) from integrity_exc
        recovery = " Verified backup: %s." % backup_path if backup_path else ""
        migration_name = active_migration.name if active_migration else "transaction_start"
        raise MigrationError("SQLite migration %s failed: %s.%s" % (migration_name, exc, recovery)) from exc

    return MigrationResult(current_version, latest_version, backup_path)
