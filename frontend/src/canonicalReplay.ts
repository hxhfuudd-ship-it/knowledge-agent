import type {
  CanonicalAttempt,
  CanonicalAttemptStatus,
  CanonicalEvent,
  CanonicalEventId,
  CanonicalEventType,
  CanonicalItem,
  CanonicalItemStatus,
  CanonicalItemType,
  CanonicalProjectedItem,
  CanonicalReplayEnvelope,
  CanonicalThread,
  CanonicalTurn,
  CanonicalTurnProjection,
  CanonicalTurnStatus,
} from "./types";

type RecordValue = Record<string, unknown>;

const ITEM_TYPES = new Set<CanonicalItemType>([
  "user_message",
  "agent_message",
  "tool_call",
  "approval_request",
  "source",
  "artifact",
]);

const EVENT_ALIASES: Record<string, CanonicalEventType> = {
  "thread.created": "thread/started",
  "thread.updated": "thread/updated",
  "run.created": "run/created",
  "run.started": "run/started",
  "run.status": "run/status",
  "run.completed": "run/completed",
  "run.failed": "run/failed",
  "run.cancelled": "run/cancelled",
  "approval.required": "approval/requested",
  "approval.resolved": "approval/resolved",
  "skill.selected": "capability/skillSelected",
  "message.delta": "item/agentMessage/delta",
  "message.completed": "item/completed",
  "tool.started": "item/started",
  "tool.completed": "item/completed",
  "tool.failed": "item/failed",
  "tool.cancelled": "item/completed",
  "source.added": "item/completed",
  "artifact.created": "item/completed",
  "trace.updated": "trace/updated",
  "run.step": "runtime/compatibilityEvent",
  runtime_event: "runtime/compatibilityEvent",
};

const TERMINAL_ITEM_STATUSES = new Set(["completed", "failed", "cancelled", "approved", "rejected"]);

function record(value: unknown): RecordValue {
  return value && typeof value === "object" && !Array.isArray(value) ? value as RecordValue : {};
}

function get(value: RecordValue, ...keys: string[]) {
  for (const key of keys) {
    if (value[key] !== undefined && value[key] !== null) return value[key];
  }
  return undefined;
}

function text(value: unknown, fallback = "") {
  return typeof value === "string" || typeof value === "number" || typeof value === "boolean"
    ? String(value)
    : fallback;
}

function number(value: unknown, fallback = 0) {
  const result = typeof value === "number" ? value : Number(value);
  return Number.isFinite(result) ? result : fallback;
}

function iso(value: unknown) {
  const valueText = text(value).trim();
  if (!valueText) return "";
  const date = new Date(valueText);
  return Number.isNaN(date.getTime()) ? valueText : date.toISOString();
}

function bool(value: unknown) {
  return value === true || value === 1 || value === "1" || value === "true";
}

function asList(value: unknown, ...keys: string[]) {
  if (Array.isArray(value)) return [...value];
  const object = record(value);
  for (const key of [...keys, "items", "data", "results"]) {
    if (Array.isArray(object[key])) return [...object[key] as unknown[]];
  }
  return [];
}

function payload(value: unknown): RecordValue {
  const object = record(value);
  const nested = record(get(object, "payload", "data"));
  if (Object.keys(nested).length) return nested;
  return object;
}

function status(value: unknown, fallback: CanonicalAttemptStatus = "queued"): CanonicalAttemptStatus {
  const normalized = text(value).toLowerCase();
  if (["running", "streaming", "in_progress"].includes(normalized)) return "in_progress";
  if (["requires_action", "waiting_approval", "waiting_for_approval"].includes(normalized)) {
    return "waiting_for_approval";
  }
  if (normalized === "cancelling") return "cancelling";
  if (normalized === "interrupted") return "interrupted";
  if (["complete", "completed", "succeeded"].includes(normalized)) return "completed";
  if (["cancelled", "canceled"].includes(normalized)) return "cancelled";
  if (["failed", "error"].includes(normalized)) return "failed";
  if (["pending", "created", "queued"].includes(normalized)) return "queued";
  return fallback;
}

function turnStatus(value: unknown): CanonicalTurnStatus {
  const normalized = status(value);
  return normalized === "cancelling" || normalized === "interrupted" ? "failed" : normalized;
}

function itemStatus(value: unknown, fallback: CanonicalItemStatus = "in_progress") {
  const normalized = text(value).toLowerCase();
  if (!normalized) return fallback;
  return (normalized === "canceled" ? "cancelled" : normalized) as CanonicalItemStatus;
}

function itemType(value: unknown): CanonicalItemType | undefined {
  const normalized = text(value).toLowerCase() as CanonicalItemType;
  return ITEM_TYPES.has(normalized) ? normalized : undefined;
}

function eventType(value: unknown): CanonicalEventType {
  const normalized = text(value, "runtime/compatibilityEvent");
  return EVENT_ALIASES[normalized] || normalized;
}

function eventId(value: unknown): CanonicalEventId | undefined {
  if (typeof value === "number" && Number.isFinite(value)) return value;
  const normalized = text(value).trim();
  return normalized || undefined;
}

function idKey(value: CanonicalEventId) {
  return String(value);
}

/** Read a v2 Thread without touching the legacy v1 normalizers. */
export function normalizeCanonicalThread(value: unknown): CanonicalThread | null {
  const object = record(value);
  const id = text(get(object, "id", "thread_id", "threadId"));
  if (!id) return null;
  return {
    id,
    title: text(get(object, "title", "name"), "新对话"),
    createdAt: iso(get(object, "created_at", "createdAt")),
    updatedAt: iso(get(object, "updated_at", "updatedAt", "created_at", "createdAt")),
    archived: bool(get(object, "archived", "is_archived", "isArchived")),
    preview: text(get(object, "preview", "last_message", "lastMessage")) || undefined,
    messageCount: get(object, "message_count", "messageCount") === undefined
      ? undefined
      : number(get(object, "message_count", "messageCount")),
  };
}

/** Read a v2 Turn and keep its durable identity separate from Attempts. */
export function normalizeCanonicalTurn(value: unknown): CanonicalTurn | null {
  const object = record(value);
  const id = text(get(object, "id", "turn_id", "turnId"));
  const threadId = text(get(object, "thread_id", "threadId"));
  if (!id || !threadId) return null;
  return {
    id,
    threadId,
    triggerMessageId: text(get(object, "trigger_message_id", "triggerMessageId")) || undefined,
    status: turnStatus(object.status),
    createdAt: iso(get(object, "created_at", "createdAt")),
    updatedAt: iso(get(object, "updated_at", "updatedAt", "created_at", "createdAt")),
    completedAt: iso(get(object, "completed_at", "completedAt")) || undefined,
  };
}

/** Map a v2 Run row to the canonical Attempt vocabulary. */
export function normalizeCanonicalAttempt(value: unknown, fallbackTurnId = ""): CanonicalAttempt | null {
  const object = record(value);
  const id = text(get(object, "id", "run_id", "runId"));
  const threadId = text(get(object, "thread_id", "threadId"));
  const turnId = text(get(object, "turn_id", "turnId"), fallbackTurnId);
  if (!id || !threadId || !turnId) return null;
  const ordinal = Math.max(1, Math.trunc(number(get(object, "attempt_ordinal", "attemptOrdinal"), number(object.attempt, 1))));
  const resume = get(object, "resume_count", "resumeCount");
  const legacy = get(object, "legacy_attempt", "legacyAttempt", "attempt");
  return {
    id,
    threadId,
    turnId,
    status: status(object.status),
    attemptOrdinal: ordinal,
    resumeCount: resume === undefined || resume === null ? undefined : Math.max(0, Math.trunc(number(resume))),
    legacyAttempt: legacy === undefined ? undefined : Math.max(1, Math.trunc(number(legacy, 1))),
    retryOfRunId: text(get(object, "retry_of_run_id", "retryOfRunId")) || undefined,
    createdAt: iso(get(object, "created_at", "createdAt")),
    updatedAt: iso(get(object, "updated_at", "updatedAt")) || undefined,
    startedAt: iso(get(object, "started_at", "startedAt")) || undefined,
    completedAt: iso(get(object, "completed_at", "completedAt")) || undefined,
    error: text(get(object, "error", "last_error", "lastError")) || undefined,
  };
}

function itemData(object: RecordValue) {
  const raw = get(object, "payload", "data", "payload_json");
  if (typeof raw === "string") {
    try {
      return record(JSON.parse(raw));
    } catch {
      return {};
    }
  }
  return record(raw);
}

/** Unsupported future kinds (for example fabricated reasoning/plan Items) are ignored. */
export function normalizeCanonicalItem(
  value: unknown,
  context: { threadId?: string; turnId?: string; runId?: string } = {},
): CanonicalItem | null {
  const object = record(value);
  const id = text(get(object, "id", "item_id", "itemId"));
  const type = itemType(get(object, "type", "item_type", "itemType"));
  const threadId = text(get(object, "thread_id", "threadId"), context.threadId || "");
  const turnId = text(get(object, "turn_id", "turnId"), context.turnId || "");
  if (!id || !type || !threadId || !turnId) return null;
  return {
    id,
    threadId,
    turnId,
    runId: text(get(object, "run_id", "runId"), context.runId || "") || undefined,
    type,
    externalId: text(get(object, "external_id", "externalId")) || undefined,
    status: itemStatus(object.status),
    payload: itemData(object),
    createdAt: iso(get(object, "created_at", "createdAt")),
    updatedAt: iso(get(object, "updated_at", "updatedAt")) || undefined,
  };
}

/** Read one canonical Event. IDs are mandatory because they are the replay cursor. */
export function normalizeCanonicalEvent(value: unknown): CanonicalEvent | null {
  const object = record(value);
  const id = eventId(get(object, "id", "event_id", "eventId"));
  if (id === undefined) return null;
  const sequence = Math.max(0, Math.trunc(number(get(object, "sequence", "seq"), number(id, 0))));
  return {
    id,
    sequence,
    schemaVersion: Math.max(1, Math.trunc(number(get(object, "schema_version", "schemaVersion"), 1))),
    type: eventType(get(object, "type", "event", "event_type", "eventType")),
    threadId: text(get(object, "thread_id", "threadId")) || undefined,
    turnId: text(get(object, "turn_id", "turnId")) || undefined,
    runId: text(get(object, "run_id", "runId", "run")) || undefined,
    itemId: text(get(object, "item_id", "itemId")) || undefined,
    createdAt: iso(get(object, "created_at", "createdAt", "timestamp")),
    payload: payload(value),
  };
}

function compareText(a: string, b: string) {
  return a < b ? -1 : a > b ? 1 : 0;
}

function compareAttempt(a: CanonicalAttempt, b: CanonicalAttempt) {
  return a.attemptOrdinal - b.attemptOrdinal || compareText(a.createdAt, b.createdAt) || compareText(a.id, b.id);
}

function compareEvent(a: CanonicalEvent, b: CanonicalEvent, ordinals: Map<string, number>) {
  const aOrdinal = a.runId ? ordinals.get(a.runId) : undefined;
  const bOrdinal = b.runId ? ordinals.get(b.runId) : undefined;
  if (aOrdinal !== undefined && bOrdinal !== undefined && aOrdinal !== bOrdinal) return aOrdinal - bOrdinal;
  if (a.runId && a.runId === b.runId && a.sequence !== b.sequence) return a.sequence - b.sequence;
  if (aOrdinal === undefined && bOrdinal !== undefined) return -1;
  if (aOrdinal !== undefined && bOrdinal === undefined) return 1;
  return a.sequence - b.sequence || compareText(a.createdAt, b.createdAt) || compareText(String(a.id), String(b.id));
}

/** Sort and idempotently remove reconnect duplicates by stable Event.id. */
export function dedupeCanonicalEvents(events: readonly CanonicalEvent[], ordinals = new Map<string, number>()) {
  const seen = new Set<string>();
  return [...events].sort((a, b) => compareEvent(a, b, ordinals)).filter((event) => {
    const key = idKey(event.id);
    if (seen.has(key)) return false;
    seen.add(key);
    return true;
  });
}

function firstObject(object: RecordValue, ...keys: string[]) {
  for (const key of keys) {
    const candidate = record(object[key]);
    if (Object.keys(candidate).length) return candidate;
  }
  return {};
}

function eventPayload(event: CanonicalEvent) {
  const embedded = firstObject(event.payload, "item");
  if (Object.keys(embedded).length) return embedded;
  const nested = firstObject(event.payload, "tool_call", "toolCall", "approval", "request", "source", "artifact", "message");
  return Object.keys(nested).length ? nested : event.payload;
}

function eventItemType(event: CanonicalEvent, data: RecordValue): CanonicalItemType | undefined {
  const explicit = itemType(get(data, "type", "item_type", "itemType"));
  if (explicit) return explicit;
  if (event.type === "item/agentMessage/delta") return "agent_message";
  if (event.type === "approval/requested" || event.type === "approval/resolved") return "approval_request";
  if (event.type !== "item/started" && event.type !== "item/completed" && event.type !== "item/failed") return undefined;
  if (Object.keys(firstObject(data, "tool_call", "toolCall")).length) return "tool_call";
  if (Object.keys(firstObject(data, "approval", "request")).length) return "approval_request";
  if (Object.keys(record(data.source)).length) return "source";
  if (Object.keys(record(data.artifact)).length) return "artifact";
  return get(data, "role") === "assistant" ? "agent_message" : undefined;
}

function eventItemStatus(event: CanonicalEvent, data: RecordValue): CanonicalItemStatus {
  const explicit = get(data, "status", "state", "item_status", "itemStatus");
  if (explicit !== undefined) return itemStatus(explicit);
  if (event.type === "approval/requested") return "pending";
  if (event.type === "approval/resolved") return itemStatus(get(data, "decision", "resolution"), "resolved");
  if (event.type === "item/completed") return "completed";
  if (event.type === "item/failed") return "failed";
  return "in_progress";
}

function eventExternalId(event: CanonicalEvent, data: RecordValue) {
  const domain = firstObject(data, "tool_call", "toolCall", "approval", "request", "source", "artifact", "message");
  return text(
    get(data, "id", "external_id", "externalId", "tool_call_id", "toolCallId", "approval_id", "approvalId", "message_id", "messageId") ??
    get(domain, "id", "tool_call_id", "toolCallId", "approval_id", "approvalId", "source_id", "sourceId", "artifact_id", "artifactId") ??
    event.itemId,
  );
}

function eventItemId(event: CanonicalEvent, data: RecordValue, items: Map<string, CanonicalProjectedItem>): string {
  const candidates = [event.itemId, text(get(data, "id", "item_id", "itemId")), eventExternalId(event, data)]
    .filter((candidate): candidate is string => Boolean(candidate));
  for (const candidate of candidates) {
    if (items.has(candidate)) return candidate;
    const match = [...items.values()].find((item) => item.externalId === candidate);
    if (match) return match.id;
  }
  return candidates[0] || "";
}

function eventDelta(data: RecordValue) {
  const value = get(data, "delta", "text", "content", "value");
  if (typeof value === "string") return value;
  return text(get(record(value), "text", "content", "value"));
}

function eventItem(event: CanonicalEvent, turn: CanonicalTurn): CanonicalItem | null {
  const data = eventPayload(event);
  const embedded = firstObject(event.payload, "item");
  const type = eventItemType(event, data);
  const id = text(get(embedded, "id", "item_id", "itemId"), event.itemId || eventExternalId(event, data));
  if (!id || !type) return null;
  const embeddedPayload = record(get(embedded, "payload", "data"));
  return {
    id,
    threadId: event.threadId || turn.threadId,
    turnId: event.turnId || turn.id,
    runId: event.runId,
    type,
    externalId: text(get(embedded, "external_id", "externalId")) || eventExternalId(event, data) || undefined,
    status: eventItemStatus(event, data),
    payload: Object.keys(embeddedPayload).length ? embeddedPayload : data,
    createdAt: event.createdAt,
    updatedAt: event.createdAt || undefined,
  };
}

function eventIdsContain(ids: readonly CanonicalEventId[], id: CanonicalEventId) {
  return ids.some((candidate) => idKey(candidate) === idKey(id));
}

function applyEvent(item: CanonicalProjectedItem, event: CanonicalEvent, data: RecordValue) {
  const eventIds = eventIdsContain(item.eventIds, event.id) ? item.eventIds : [...item.eventIds, event.id];
  const next = { ...item, eventIds };
  if (event.type === "item/agentMessage/delta" && item.type === "agent_message") {
    const delta = eventDelta(data);
    if (delta) next.payload = { ...next.payload, content: `${text(get(next.payload, "content", "text"))}${delta}` };
  }
  const nextStatus = eventItemStatus(event, data);
  if (!TERMINAL_ITEM_STATUSES.has(String(item.status)) || TERMINAL_ITEM_STATUSES.has(String(nextStatus))) {
    next.status = nextStatus;
  }
  return next;
}

function projectItems(base: CanonicalItem[], events: CanonicalEvent[], turn: CanonicalTurn) {
  const items = new Map<string, CanonicalProjectedItem>();
  const authoritative = new Set<string>();
  for (const item of base) {
    if (!items.has(item.id)) {
      items.set(item.id, { ...item, eventIds: [] });
      authoritative.add(item.id);
    }
  }
  for (const event of events) {
    const data = eventPayload(event);
    let id = eventItemId(event, data, items);
    let item = id ? items.get(id) : undefined;
    if (!item) {
      const created = eventItem(event, turn);
      if (!created) continue;
      id = created.id;
      item = { ...created, eventIds: [] };
      items.set(id, item);
    }
    if (!authoritative.has(id)) {
      const embedded = eventItem(event, turn);
      const hasAuthoritativeEmbeddedItem = Object.keys(firstObject(event.payload, "item")).length > 0;
      if (embedded && hasAuthoritativeEmbeddedItem) {
        item = { ...item, ...embedded, id: item.id, eventIds: item.eventIds };
      }
      item = applyEvent(item, event, data);
      items.set(id, item);
    } else {
      // A fetched Item is the durable baseline, but a terminal Event may
      // carry a newer authoritative final payload (especially during a
      // refresh/stream race). Deltas never overwrite that baseline.
      const embedded = eventItem(event, turn);
      const terminalEvent = event.type === "item/completed" ||
        event.type === "item/failed" ||
        event.type === "approval/resolved";
      let next = item;
      if (terminalEvent && embedded) {
        next = { ...item, ...embedded, id: item.id, eventIds: item.eventIds };
      }
      next = applyEvent(next, event, data);
      items.set(id, next);
    }
  }
  return [...items.values()];
}

function itemSequences(events: CanonicalEvent[]) {
  return new Map(events.map((event) => [idKey(event.id), event.sequence]));
}

function firstItemSequence(item: CanonicalProjectedItem, sequences: Map<string, number>) {
  let first = Number.MAX_SAFE_INTEGER;
  for (const eventId of item.eventIds) first = Math.min(first, sequences.get(idKey(eventId)) ?? first);
  return first;
}

function compareItem(
  a: CanonicalProjectedItem,
  b: CanonicalProjectedItem,
  sequences: Map<string, number>,
  ordinals = new Map<string, number>(),
) {
  const aOrdinal = a.runId ? ordinals.get(a.runId) : undefined;
  const bOrdinal = b.runId ? ordinals.get(b.runId) : undefined;
  if (aOrdinal !== undefined && bOrdinal !== undefined && aOrdinal !== bOrdinal) return aOrdinal - bOrdinal;
  if (aOrdinal === undefined && bOrdinal !== undefined) return -1;
  if (aOrdinal !== undefined && bOrdinal === undefined) return 1;
  return firstItemSequence(a, sequences) - firstItemSequence(b, sequences) ||
    compareText(a.createdAt, b.createdAt) || compareText(a.id, b.id);
}

/**
 * Deterministically replay one Turn. Materialized Items are authoritative;
 * Events fill streaming/history gaps and attach durable lifecycle IDs.
 */
export function projectCanonicalTurn(input: CanonicalReplayEnvelope): CanonicalTurnProjection | null {
  const turn = normalizeCanonicalTurn(input.turn);
  if (!turn) return null;
  const thread = input.thread === undefined ? undefined : normalizeCanonicalThread(input.thread) || undefined;
  const attempts = asList(input.attempts ?? input.runs, "attempts", "runs")
    .map((value) => normalizeCanonicalAttempt(value, turn.id))
    .filter((attempt): attempt is CanonicalAttempt => Boolean(attempt && attempt.turnId === turn.id))
    .filter((attempt, index, all) => all.findIndex((candidate) => candidate.id === attempt.id) === index)
    .sort(compareAttempt);
  const ordinals = new Map(attempts.map((attempt) => [attempt.id, attempt.attemptOrdinal]));
  const events = dedupeCanonicalEvents(
    asList(input.events, "events")
      .map((value) => normalizeCanonicalEvent(value))
      .filter((event): event is CanonicalEvent => Boolean(event))
      .filter((event) => !event.turnId || event.turnId === turn.id)
      .map((event) => ({ ...event, turnId: event.turnId || turn.id })),
    ordinals,
  );
  const baseItems = asList(input.items, "items")
    .map((value) => normalizeCanonicalItem(value, { threadId: turn.threadId, turnId: turn.id }))
    .filter((item): item is CanonicalItem => Boolean(item && item.turnId === turn.id))
    .filter((item, index, all) => all.findIndex((candidate) => candidate.id === item.id) === index);
  const sequences = itemSequences(events);
  const items = projectItems(baseItems, events, turn).sort((a, b) => compareItem(a, b, sequences, ordinals));
  const attemptIds = new Set(attempts.map((attempt) => attempt.id));
  const turnItems = items.filter((item) => item.type === "user_message" || !item.runId);
  const unassignedItems = items.filter(
    (item) => item.type !== "user_message" && Boolean(item.runId) && !attemptIds.has(item.runId as string),
  );
  const itemsByAttempt: Record<string, CanonicalProjectedItem[]> = Object.fromEntries(
    attempts.map((attempt) => [attempt.id, []]),
  );
  for (const item of items) {
    if (item.type !== "user_message" && item.runId && attemptIds.has(item.runId)) itemsByAttempt[item.runId]!.push(item);
  }
  for (const attempt of attempts) itemsByAttempt[attempt.id]!.sort((a, b) => compareItem(a, b, sequences, ordinals));
  const eventsByAttempt: Record<string, CanonicalEvent[]> = Object.fromEntries(
    attempts.map((attempt) => [attempt.id, []]),
  );
  const turnEvents: CanonicalEvent[] = [];
  const unassignedEvents: CanonicalEvent[] = [];
  for (const event of events) {
    if (!event.runId) turnEvents.push(event);
    else if (attemptIds.has(event.runId)) eventsByAttempt[event.runId]!.push(event);
    else unassignedEvents.push(event);
  }
  return {
    thread,
    turn,
    attempts,
    latestAttempt: attempts.at(-1),
    items,
    events,
    turnItems,
    turnEvents,
    itemsByAttempt,
    eventsByAttempt,
    unassignedItems,
    unassignedEvents,
  };
}

export const replayCanonicalTurn = projectCanonicalTurn;
export const projectCanonicalReplay = projectCanonicalTurn;
