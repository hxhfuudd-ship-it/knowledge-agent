import { useEffect, useMemo, useRef, useState } from "react";
import { api } from "../api/client";
import { projectCanonicalTurn } from "../canonicalReplay";
import {
  asRecord,
  normalizeApproval,
  normalizeArtifact,
  normalizeMessage,
  normalizeRun,
  normalizeSource,
  normalizeToolCall,
  normalizeTrace,
} from "../api/normalizers";
import { DEMO_THREAD_ID, demoMessages, demoRuns, demoRuntime, demoThreads } from "../demo";
import { projectRunEvent } from "../runSteps";
import type {
  AgentEvent,
  AgentMessage,
  AgentRun,
  AgentThread,
  ApprovalRequest,
  Artifact,
  ComposerSubmit,
  ConnectionState,
  Project,
  ProjectCatalog,
  RuntimeStatus,
  SkillCapability,
  Source,
  ToolCall,
  ToolIntent,
  ToolReconciliationDisposition,
  CanonicalAttempt,
  CanonicalEvent,
  CanonicalItem,
  CanonicalTurn,
  CanonicalTurnProjection,
} from "../types";
import { getErrorMessage, titleFromPrompt } from "../utils";

const TERMINAL_STATUSES = new Set(["completed", "failed", "cancelled"]);

/**
 * Demo data is a deliberate development aid, never a production recovery path.
 * Keep the environment check at the point of use so tests and local Vite
 * sessions can opt in without baking demo behavior into a production bundle.
 */
function demoFallbackEnabled() {
  return import.meta.env.DEV && import.meta.env.VITE_ENABLE_DEMO_FALLBACK === "true";
}

function loadSkillCapabilities() {
  return typeof api.listSkills === "function" ? api.listSkills().catch(() => []) : Promise.resolve([]);
}

function loadProjects() {
  return typeof api.listProjects === "function" ? api.listProjects().catch(() => []) : Promise.resolve([]);
}

function makeId(prefix: string) {
  return `${prefix}-${Date.now()}-${Math.random().toString(36).slice(2, 8)}`;
}

function getValue(record: Record<string, unknown>, ...keys: string[]) {
  for (const key of keys) {
    if (record[key] !== undefined && record[key] !== null) return record[key];
  }
  return undefined;
}

function scalarText(value: unknown) {
  return typeof value === "string" || typeof value === "number" || typeof value === "boolean"
    ? String(value)
    : "";
}

function errorStatus(value: unknown) {
  if (!value || typeof value !== "object" || !("status" in value)) return undefined;
  const status = Number((value as { status?: unknown }).status);
  return Number.isFinite(status) ? status : undefined;
}

function eventPayload(event: AgentEvent) {
  const nested = asRecord(getValue(event.data, "payload", "data"));
  return Object.keys(nested).length ? nested : event.data;
}

function nestedEventObject(record: Record<string, unknown>, ...keys: string[]) {
  for (const key of keys) {
    const candidate = asRecord(record[key]);
    if (Object.keys(candidate).length) return candidate;
  }
  return record;
}

function eventText(event: AgentEvent) {
  const payload = eventPayload(event);
  const delta = asRecord(payload.delta);
  const message = asRecord(payload.message);
  const value =
    getValue(payload, "content", "text", "token", "delta") ??
    getValue(delta, "content", "text", "value") ??
    getValue(message, "content", "text");
  if (typeof value === "string") return value;
  const valueRecord = asRecord(value);
  return String(getValue(valueRecord, "value", "text", "content") || "");
}

function eventSkillName(payload: Record<string, unknown>) {
  const message = asRecord(payload.message);
  const metadata = asRecord(message.metadata);
  return scalarText(
    getValue(payload, "canonical_name", "canonicalName") ??
    getValue(message, "canonical_name", "canonicalName") ??
    getValue(metadata, "canonical_name", "canonicalName") ??
    getValue(payload, "skill", "skill_name", "skillName") ??
    getValue(message, "skill", "skill_name", "skillName") ??
    getValue(metadata, "skill", "skill_name", "skillName"),
  ).trim();
}

type ToolCallPatch = Partial<ToolCall> & Pick<ToolCall, "status">;

function toolEventPatch(value: Record<string, unknown>, status: ToolCall["status"]): ToolCallPatch {
  const normalized = normalizeToolCall({ ...value, status });
  const patch: ToolCallPatch = { status };
  const id = scalarText(getValue(value, "id", "tool_call_id", "toolCallId"));
  const name = scalarText(getValue(value, "name", "tool", "tool_name", "toolName"));
  if (id) patch.id = id;
  if (name) patch.name = name;
  if (getValue(value, "input", "arguments", "args") !== undefined) patch.input = normalized.input;
  if (getValue(value, "output", "result") !== undefined) patch.output = normalized.output;
  if (getValue(value, "duration_ms", "durationMs") !== undefined) patch.durationMs = normalized.durationMs;
  if (getValue(value, "started_at", "startedAt") !== undefined) patch.startedAt = normalized.startedAt;
  if (getValue(value, "completed_at", "completedAt") !== undefined) patch.completedAt = normalized.completedAt;
  if (getValue(value, "success", "ok") !== undefined) patch.success = normalized.success;
  if (value.policy !== undefined && value.policy !== null) patch.policy = normalized.policy;
  return patch;
}

function mergeToolCalls(current: ToolCall[], patch: ToolCallPatch, fallbackId: string) {
  let index = patch.id ? current.findIndex((tool) => tool.id === patch.id) : -1;
  if (index < 0 && !patch.id && patch.name && TERMINAL_STATUSES.has(patch.status)) {
    for (let candidate = current.length - 1; candidate >= 0; candidate -= 1) {
      if (current[candidate].name === patch.name && current[candidate].status === "running") {
        index = candidate;
        break;
      }
    }
    if (index < 0) {
      for (let candidate = current.length - 1; candidate >= 0; candidate -= 1) {
        if (current[candidate].name === patch.name && TERMINAL_STATUSES.has(current[candidate].status)) {
          index = candidate;
          break;
        }
      }
    }
  }

  if (index < 0) {
    const tool: ToolCall = {
      id: patch.id || fallbackId,
      name: patch.name || "unknown_tool",
      status: patch.status,
      ...Object.fromEntries(Object.entries(patch).filter(([, item]) => item !== undefined)),
    };
    return { calls: [...current, tool], tool };
  }

  const next = [...current];
  const tool = {
    ...next[index],
    ...Object.fromEntries(Object.entries(patch).filter(([, item]) => item !== undefined)),
    id: next[index].id,
  } as ToolCall;
  next[index] = tool;
  return { calls: next, tool };
}

function sourceFingerprint(source: Source) {
  if (source.citation) return `citation:${source.citation}`;
  if (source.uri) return `uri:${source.uri}`;
  if (source.chunkId) return `chunk:${source.title}:${source.chunkId}`;
  return `source:${source.title}:${source.excerpt || ""}`;
}

function artifactFingerprint(artifact: Artifact) {
  if (artifact.path) return `path:${artifact.path}`;
  if (artifact.url) return `url:${artifact.url}`;
  return `artifact:${artifact.type}:${artifact.title}`;
}

function mergeRun(current: AgentRun | undefined, incoming: AgentRun): AgentRun {
  if (!current) return { ...incoming, steps: [] };
  const mergedApprovals = incoming.approvals.length ? incoming.approvals : current.approvals;
  const approvals = incoming.status === "cancelled"
    ? mergedApprovals.map((approval) =>
        approval.status === "pending" ? { ...approval, status: "rejected" as const } : approval,
      )
    : mergedApprovals;
  const merged: AgentRun = {
    ...current,
    ...incoming,
    skill: incoming.skill || current.skill,
    model: incoming.model || current.model,
    steps: current.steps,
    toolCalls: incoming.toolCalls.length ? incoming.toolCalls : current.toolCalls,
    sources: incoming.sources.length ? incoming.sources : current.sources,
    artifacts: incoming.artifacts.length ? incoming.artifacts : current.artifacts,
    trace: incoming.trace || current.trace,
    approvals,
    approval: approvals.find((approval) => approval.status === "pending") ||
      (incoming.status === "cancelled" ? undefined : incoming.approval),
  };
  return merged;
}

function legacyRunStatus(value: string): AgentRun["status"] {
  switch (value) {
    case "in_progress":
      return "running";
    case "waiting_for_approval":
      return "waiting_approval";
    case "cancelled":
      return "cancelled";
    case "completed":
      return "completed";
    case "failed":
    case "interrupted":
      return "failed";
    default:
      return "queued";
  }
}

function legacyToolStatus(value: string): ToolCall["status"] {
  switch (value) {
    case "in_progress":
      return "running";
    case "waiting_for_approval":
      return "waiting_approval";
    case "completed":
    case "approved":
      return "completed";
    case "failed":
    case "rejected":
      return "failed";
    case "cancelled":
      return "cancelled";
    default:
      return "queued";
  }
}

function canonicalPayloadObject(item: CanonicalItem, key: string) {
  const nested = asRecord(item.payload[key]);
  return Object.keys(nested).length ? nested : item.payload;
}

function canonicalSkillName(projection: CanonicalTurnProjection, runId: string) {
  const event = (projection.eventsByAttempt[runId] || []).find(
    (candidate) => candidate.type === "capability/skillSelected",
  );
  const payload = asRecord(event?.payload);
  return scalarText(getValue(payload, "canonical_name", "canonicalName", "skill", "name")) || undefined;
}

function canonicalTrace(projection: CanonicalTurnProjection, runId: string) {
  const event = (projection.eventsByAttempt[runId] || []).find(
    (candidate) => candidate.type === "trace/updated",
  );
  if (!event) return undefined;
  const payload = asRecord(event.payload);
  return normalizeTrace(getValue(payload, "trace") || payload);
}

function projectCanonicalRun(
  current: AgentRun,
  projection: CanonicalTurnProjection,
  attempt: CanonicalAttempt,
) {
  const items = projection.itemsByAttempt[attempt.id] || [];
  const toolCalls = items
    .filter((item) => item.type === "tool_call")
    .map((item, index) => normalizeToolCall({
      ...item.payload,
      id: item.externalId || item.id,
      status: legacyToolStatus(item.status),
    }, index));
  const sources = items
    .filter((item) => item.type === "source")
    .map((item, index) => normalizeSource(canonicalPayloadObject(item, "source"), index));
  const artifacts = items
    .filter((item) => item.type === "artifact")
    .map((item, index) => normalizeArtifact(canonicalPayloadObject(item, "artifact"), index));
  const approvals = items
    .filter((item) => item.type === "approval_request")
    .map((item) => normalizeApproval(canonicalPayloadObject(item, "approval"), attempt.id))
    .filter((item): item is ApprovalRequest => Boolean(item));
  const userItem = projection.turnItems.find((item) => item.type === "user_message");
  const inputPayload = userItem ? canonicalPayloadObject(userItem, "message") : undefined;
  return {
    ...current,
    turnId: projection.turn.id,
    attemptOrdinal: attempt.attemptOrdinal,
    resumeCount: attempt.resumeCount,
    status: legacyRunStatus(attempt.status),
    input: current.input || scalarText(getValue(inputPayload || {}, "content", "text", "input")) || undefined,
    skill: current.skill || canonicalSkillName(projection, attempt.id) || null,
    toolCalls: items.length ? toolCalls : current.toolCalls,
    sources: items.length ? sources : current.sources,
    artifacts: items.length ? artifacts : current.artifacts,
    trace: current.trace || canonicalTrace(projection, attempt.id),
    approvals: items.length ? approvals : current.approvals,
    approval: (items.length ? approvals : current.approvals).find((item) => item.status === "pending") ||
      current.approval,
  };
}

function canonicalMessageFromItem(item: CanonicalItem): AgentMessage | null {
  if (item.type !== "user_message" && item.type !== "agent_message") return null;
  const nested = asRecord(item.payload.message);
  const payload = Object.keys(nested).length ? nested : item.payload;
  const role = item.type === "user_message" ? "user" : "assistant";
  return normalizeMessage({
    ...payload,
    id: scalarText(getValue(payload, "id", "message_id", "messageId")) || item.id,
    thread_id: item.threadId,
    run_id: item.runId,
    role: getValue(payload, "role") || role,
    content: getValue(payload, "content", "text", "response") || "",
    created_at: item.createdAt,
  });
}

type CanonicalApi = {
  listTurns?: (threadId: string) => Promise<CanonicalTurn[]>;
  listTurnRuns?: (turnId: string) => Promise<CanonicalAttempt[]>;
  listTurnItems?: (turnId: string) => Promise<CanonicalItem[]>;
  listCanonicalEvents?: (runId: string) => Promise<CanonicalEvent[]>;
};

function canonicalItemPayload(item: CanonicalItem) {
  const payload = asRecord(item.payload);
  const nested = asRecord(getValue(payload, "message", "agent_message", "agentMessage"));
  return Object.keys(nested).length ? nested : payload;
}

function canonicalItemContent(item: CanonicalItem) {
  const payload = canonicalItemPayload(item);
  const value = getValue(payload, "content", "text", "response", "value");
  if (typeof value === "string") return value;
  const nested = asRecord(value);
  return scalarText(getValue(nested, "content", "text", "value"));
}

function canonicalAttemptRun(attempt: CanonicalAttempt, projection: CanonicalTurnProjection): AgentRun {
  const userItem = projection.turnItems.find((item) => item.type === "user_message");
  const userPayload = userItem ? canonicalPayloadObject(userItem, "message") : {};
  return {
    id: attempt.id,
    threadId: attempt.threadId,
    turnId: attempt.turnId,
    attemptOrdinal: attempt.attemptOrdinal,
    resumeCount: attempt.resumeCount,
    status: legacyRunStatus(attempt.status),
    input: scalarText(getValue(userPayload, "content", "text", "input")) || undefined,
    createdAt: attempt.createdAt,
    startedAt: attempt.startedAt,
    completedAt: attempt.completedAt,
    steps: [],
    toolCalls: [],
    sources: [],
    artifacts: [],
    approvals: [],
    error: attempt.error,
  };
}

export function mergeMessages(current: AgentMessage[], incoming: AgentMessage[]) {
  const byKey = new Map<string, AgentMessage>();
  const runRoleKeys = new Map<string, string>();
  for (const message of current) {
    const key = message.id || `${message.role}-${message.runId}`;
    byKey.set(key, message);
    if (message.runId) runRoleKeys.set(`${message.role}-${message.runId}`, key);
  }
  for (const message of incoming) {
    const fallback = message.runId ? `${message.role}-${message.runId}` : message.id;
    const existingKey = byKey.has(message.id) ? message.id : runRoleKeys.get(fallback);
    const existing = existingKey ? byKey.get(existingKey) : undefined;
    const merged = existing ? { ...existing, ...message, streaming: false } : message;
    const nextKey = message.id || fallback;
    if (existingKey && existingKey !== nextKey) byKey.delete(existingKey);
    byKey.set(nextKey, merged);
    if (message.runId) runRoleKeys.set(fallback, nextKey);
  }
  return [...byKey.values()].sort((a, b) => new Date(a.createdAt).getTime() - new Date(b.createdAt).getTime());
}

function runFromMessage(message: AgentMessage): AgentRun | null {
  if (!message.runId || message.role !== "assistant") return null;
  const status = message.runStatus || (message.error ? "failed" : "completed");
  return {
    id: message.runId,
    threadId: message.threadId,
    status,
    createdAt: message.createdAt,
    completedAt: message.createdAt,
    skill: message.skill,
    steps: [],
    toolCalls: message.toolCalls || [],
    sources: message.sources || [],
    artifacts: message.artifacts || [],
    approvals: [],
    trace: message.trace,
    error: message.error,
  };
}

function cloneDemoRuns() {
  return Object.fromEntries(Object.entries(demoRuns).map(([id, run]) => [id, structuredClone(run)]));
}

function wait(ms: number, signal?: AbortSignal) {
  return new Promise<void>((resolve, reject) => {
    const timer = window.setTimeout(resolve, ms);
    signal?.addEventListener(
      "abort",
      () => {
        window.clearTimeout(timer);
        reject(new DOMException("Aborted", "AbortError"));
      },
      { once: true },
    );
  });
}

export function useAgentWorkspace() {
  const [threads, setThreads] = useState<AgentThread[]>([]);
  const [projects, setProjects] = useState<Project[]>([]);
  const [catalogsByProject, setCatalogsByProject] = useState<Record<string, ProjectCatalog>>({});
  const [activeThreadId, setActiveThreadId] = useState<string | null>(null);
  const [activeProjectId, setActiveProjectId] = useState<string | null>(null);
  const [projectCatalogLoading, setProjectCatalogLoading] = useState(false);
  const [projectAction, setProjectAction] = useState<string | null>(null);
  const [messagesByThread, setMessagesByThread] = useState<Record<string, AgentMessage[]>>({});
  const [runs, setRuns] = useState<Record<string, AgentRun>>({});
  const [canonicalProjections, setCanonicalProjections] = useState<Record<string, CanonicalTurnProjection>>({});
  const [selectedRunId, setSelectedRunId] = useState<string | null>(null);
  const [connection, setConnection] = useState<ConnectionState>("connecting");
  const [runtime, setRuntime] = useState<RuntimeStatus>({
    agentName: "Veyrin",
    model: "Agent Runtime",
    status: "ready",
    agentReady: true,
    dispatcherReady: true,
  });
  const [booting, setBooting] = useState(true);
  const [skills, setSkills] = useState<SkillCapability[]>([]);
  const [error, setError] = useState<string | null>(null);
  const abortRef = useRef<AbortController | null>(null);
  const abortRunIdRef = useRef<string | null>(null);
  const threadsRef = useRef<AgentThread[]>([]);
  const projectsRef = useRef<Project[]>([]);
  const seenEventsRef = useRef<Record<string, Set<string>>>({});
  const eventCursorRef = useRef<Record<string, string | number>>({});
  const runEventsRef = useRef<Record<string, AgentEvent[]>>({});
  const runStepsRef = useRef<Record<string, AgentRun["steps"]>>({});
  const demoPendingRef = useRef<{ threadId: string; runId: string; prompt: string } | null>(null);
  const connectionRef = useRef<ConnectionState>("connecting");
  const activeThreadIdRef = useRef<string | null>(null);
  const activeProjectIdRef = useRef<string | null>(null);
  const canonicalProjectionRef = useRef<Record<string, CanonicalTurnProjection>>({});
  const canonicalHydratedAtRef = useRef<Record<string, number>>({});
  const reconcilingToolIntentsRef = useRef<Set<string>>(new Set());

  const updateThreads = (updater: AgentThread[] | ((current: AgentThread[]) => AgentThread[])) => {
    setThreads((current) => {
      const next = typeof updater === "function" ? updater(current) : updater;
      threadsRef.current = next;
      return next;
    });
  };

  const updateProjects = (updater: Project[] | ((current: Project[]) => Project[])) => {
    setProjects((current) => {
      const next = typeof updater === "function" ? updater(current) : updater;
      projectsRef.current = next;
      return next;
    });
  };

  const setActiveProjectSelection = (projectId: string | null) => {
    activeProjectIdRef.current = projectId;
    setActiveProjectId(projectId);
  };

  const storeProject = (project: Project) => {
    updateProjects((current) => {
      const existing = current.some((item) => item.id === project.id);
      const next = existing
        ? current.map((item) => (item.id === project.id ? project : item))
        : [project, ...current];
      return next.filter((item) => !item.archived);
    });
  };

  const loadProjectCatalog = async (project: Project, showLoading = true) => {
    if (typeof api.getProjectCatalog !== "function") return null;
    if (showLoading) setProjectCatalogLoading(true);
    try {
      const catalog = await api.getProjectCatalog(project.id);
      setCatalogsByProject((current) => ({ ...current, [project.id]: catalog }));
      if (catalog.project.id) storeProject(catalog.project);
      return catalog;
    } catch (requestError) {
      if (errorStatus(requestError) !== 404 && activeProjectIdRef.current === project.id) {
        setError(`无法加载项目数据目录：${getErrorMessage(requestError)}`);
      }
      return null;
    } finally {
      if (showLoading && activeProjectIdRef.current === project.id) setProjectCatalogLoading(false);
    }
  };

  const abortCurrentWork = () => {
    const controller = abortRef.current;
    abortRef.current = null;
    abortRunIdRef.current = null;
    controller?.abort();
  };

  const bindController = (controller: AbortController, runId: string | null) => {
    abortRef.current = controller;
    abortRunIdRef.current = runId;
  };

  const bindControllerRun = (controller: AbortController, runId: string) => {
    if (abortRef.current === controller) abortRunIdRef.current = runId;
  };

  const abortRunWork = (runId: string) => {
    if (abortRunIdRef.current === runId) abortCurrentWork();
  };

  const setConnectionState = (value: ConnectionState) => {
    connectionRef.current = value;
    setConnection(value);
  };

  const storeMessages = (threadId: string, updater: (messages: AgentMessage[]) => AgentMessage[]) => {
    setMessagesByThread((current) => ({
      ...current,
      [threadId]: updater(current[threadId] || []),
    }));
  };

  const storeRun = (run: AgentRun, select = true) => {
    setRuns((current) => ({ ...current, [run.id]: mergeRun(current[run.id], run) }));
    if (select) setSelectedRunId(run.id);
    if (run.model) setRuntime((current) => ({ ...current, model: run.model || current.model }));
  };

  const resetRunReplay = (runId: string) => {
    runEventsRef.current[runId] = [];
    runStepsRef.current[runId] = [];
    seenEventsRef.current[runId] = new Set<string>();
    delete eventCursorRef.current[runId];
    setRuns((current) => current[runId]
      ? { ...current, [runId]: { ...current[runId], steps: [] } }
      : current);
  };

  const hydrateMessages = (threadId: string, messages: AgentMessage[], select = true) => {
    storeMessages(threadId, (current) => mergeMessages(current, messages));
    for (const message of messages) {
      const run = runFromMessage(message);
      if (run) storeRun(run, select);
    }
    const latestRunMessage = [...messages].reverse().find((message) => message.runId);
    if (select && latestRunMessage?.runId) setSelectedRunId(latestRunMessage.runId);
  };

  const storeCanonicalProjection = (projection: CanonicalTurnProjection) => {
    canonicalProjectionRef.current[projection.turn.id] = projection;
    setCanonicalProjections((current) => ({ ...current, [projection.turn.id]: projection }));
  };

  const canonicalApiAvailable = () => (
    typeof api.getTurn === "function" &&
    typeof api.listTurnRuns === "function" &&
    typeof api.listTurnItems === "function" &&
    typeof api.listCanonicalEvents === "function"
  );

  const findCanonicalTurnForRun = async (threadId: string, runId: string) => {
    if (!canonicalApiAvailable() || typeof api.listTurns !== "function") return null;
    try {
      const turns = await api.listTurns(threadId);
      for (const turn of turns) {
        const attempts = await api.listTurnRuns(turn.id);
        if (attempts.some((attempt) => attempt.id === runId)) return turn.id;
      }
    } catch {
      // A v1-only backend is expected to fail this lookup; callers retain
      // the already-loaded v1 run in that case.
    }
    return null;
  };

  /**
   * Hydrate one durable Turn without making the legacy renderer depend on v2.
   * The canonical projection is best-effort: an older packaged backend can
   * return 404/501 and the v1 message/run replay remains authoritative.
   */
  const hydrateCanonicalTurn = async (
    threadId: string,
    turnId: string,
    force = false,
  ): Promise<CanonicalTurnProjection | null> => {
    if (!canonicalApiAvailable()) return null;
    const now = Date.now();
    const hydratedAt = canonicalHydratedAtRef.current[turnId] || 0;
    if (!force && now - hydratedAt < 750) return canonicalProjectionRef.current[turnId] || null;
    canonicalHydratedAtRef.current[turnId] = now;

    try {
      const [turnResult, attemptsResult, itemsResult] = await Promise.allSettled([
        api.getTurn(turnId),
        api.listTurnRuns(turnId),
        api.listTurnItems(turnId),
      ]);
      if (turnResult.status !== "fulfilled" || attemptsResult.status !== "fulfilled") return null;

      const turn = turnResult.value;
      const attempts = attemptsResult.value;
      const items = itemsResult.status === "fulfilled" ? itemsResult.value : [];
      const eventResults = await Promise.allSettled(
        attempts.map((attempt) => api.listCanonicalEvents(attempt.id)),
      );
      const events = eventResults.flatMap((result) => result.status === "fulfilled" ? result.value : []);
      const projection = projectCanonicalTurn({
        thread: threadsRef.current.find((thread) => thread.id === threadId),
        turn,
        attempts,
        items,
        events,
      });
      if (!projection) return null;
      storeCanonicalProjection(projection);

      setRuns((current) => {
        const next = { ...current };
        for (const attempt of projection.attempts) {
          const existing = next[attempt.id];
          const base = existing || canonicalAttemptRun(attempt, projection);
          next[attempt.id] = projectCanonicalRun(base, projection, attempt);
        }
        return next;
      });

      const userMessages = projection.turnItems
        .filter((item) => item.type === "user_message")
        .map((item) => canonicalMessageFromItem(item))
        .filter((message): message is AgentMessage => Boolean(message));
      if (userMessages.length) {
        storeMessages(threadId, (current) => mergeMessages(current, userMessages));
      }

      const assistantItems = projection.items.filter(
        (item) => item.type === "agent_message" && item.runId,
      );
      if (assistantItems.length) {
        storeMessages(threadId, (current) => {
          let next = [...current];
          for (const item of assistantItems) {
            const content = canonicalItemContent(item);
            if (!content) continue;
            const existingIndex = next.findIndex(
              (message) => message.runId === item.runId && message.role === "assistant",
            );
            const streaming = item.status === "in_progress" || item.status === "queued";
            if (existingIndex >= 0) {
              next[existingIndex] = {
                ...next[existingIndex],
                content,
                streaming,
              };
            } else {
              next.push({
                id: item.externalId || item.id,
                threadId,
                runId: item.runId,
                role: "assistant",
                content,
                createdAt: item.createdAt,
                streaming,
              });
            }
          }
          return mergeMessages([], next);
        });
      }
      return projection;
    } catch {
      // v1 remains the compatibility path; canonical hydration must never
      // turn a healthy legacy connection into an offline state.
      return null;
    }
  };

  useEffect(() => {
    let disposed = false;
    async function initialize() {
      try {
        const [remoteThreads, remoteProjects, health, capabilities] = await Promise.all([
          api.listThreads(),
          loadProjects(),
          api.getHealth(),
          loadSkillCapabilities(),
        ]);
        if (disposed) return;
        setConnectionState("online");
        setRuntime((current) => ({ ...current, ...health }));
        setSkills(capabilities);
        updateThreads(remoteThreads);
        updateProjects(remoteProjects);
        if (remoteThreads[0]) {
          activeThreadIdRef.current = remoteThreads[0].id;
          if (!disposed) await loadThread(remoteThreads[0].id);
        } else if (remoteProjects[0]) {
          setActiveProjectSelection(remoteProjects[0].id);
          if (!disposed) await loadProjectCatalog(remoteProjects[0]);
        }
      } catch (requestError) {
        if (disposed) return;
        if (demoFallbackEnabled()) {
          setConnectionState("offline");
          setRuntime(demoRuntime);
          updateThreads(demoThreads.map((thread) => ({ ...thread })));
          updateProjects([]);
          setMessagesByThread(
            Object.fromEntries(Object.entries(demoMessages).map(([id, messages]) => [id, structuredClone(messages)])),
          );
          setRuns(cloneDemoRuns());
          activeThreadIdRef.current = DEMO_THREAD_ID;
          setActiveThreadId(DEMO_THREAD_ID);
          setSelectedRunId("run-demo-001");
          return;
        }

        // A real backend outage must remain visible as an outage.  Loading
        // canned conversations here would make a production build look
        // healthy and could cause a user to mistake simulated output for a
        // durable run.
        const message = `无法连接 Agent 服务：${getErrorMessage(requestError)}`;
        setConnectionState("offline");
        setRuntime((current) => ({
          ...current,
          status: "degraded",
          agentReady: false,
          setupHint: message,
        }));
        updateThreads([]);
        updateProjects([]);
        setCatalogsByProject({});
        setMessagesByThread({});
        setRuns({});
        setCanonicalProjections({});
        activeThreadIdRef.current = null;
        setActiveThreadId(null);
        setActiveProjectSelection(null);
        setSelectedRunId(null);
        setError(message);
      } finally {
        if (!disposed) setBooting(false);
      }
    }
    void initialize();
    return () => {
      disposed = true;
      abortCurrentWork();
    };
  }, []);

  const loadThread = async (threadId: string) => {
    abortCurrentWork();
    const thread = threadsRef.current.find((item) => item.id === threadId);
    setActiveProjectSelection(thread?.projectId || null);
    activeThreadIdRef.current = threadId;
    setActiveThreadId(threadId);
    setError(null);
    const knownMessages = messagesByThread[threadId] || [];
    const latestKnownRun = [...knownMessages].reverse().find((message) => message.runId)?.runId;
    setSelectedRunId(latestKnownRun || null);
    if (connectionRef.current !== "online") return;
    try {
      const [messages, remoteRuns] = await Promise.all([api.listMessages(threadId), api.listRuns(threadId)]);
      const isStillActive = activeThreadIdRef.current === threadId;
      hydrateMessages(threadId, messages, isStillActive);
      for (const run of remoteRuns) {
        storeRun(run, false);
        ensureAssistantMessage(threadId, run);
      }

      // Canonical history is an additive projection.  Do not make the v1
      // thread load fail when an older backend has not exposed Turns yet.
      const canonicalTurns = typeof api.listTurns === "function"
        ? await api.listTurns(threadId).catch(() => [])
        : [];

      const latestRun = remoteRuns[0];
      if (isStillActive && latestRun) {
        const hasDurableAssistantContent = messages.some(
          (message) => message.runId === latestRun.id && message.role === "assistant" && Boolean(message.content),
        );
        setSelectedRunId(latestRun.id);
        const [snapshot, events] = await Promise.all([api.getRun(latestRun.id), api.listRunEvents(latestRun.id)]);
        if (activeThreadIdRef.current !== threadId) return;
        resetRunReplay(latestRun.id);
        storeRun(snapshot);
        ensureAssistantMessage(threadId, snapshot);
        for (const event of events) {
          if (!shouldApplyEvent(latestRun.id, event)) continue;
          const isMessageEvent = event.type === "message.delta" || event.type === "message.completed";
          applyEvent(threadId, latestRun.id, event, false, !isMessageEvent || !hasDurableAssistantContent);
        }
        if (!TERMINAL_STATUSES.has(snapshot.status)) {
          if (snapshot.status !== "waiting_approval") followRun(threadId, snapshot.id);
        }

        const canonicalTurnId = latestRun.turnId || canonicalTurns.find(
          (turn) => turn.triggerMessageId === latestRun.triggerMessageId,
        )?.id;
        if (canonicalTurnId) await hydrateCanonicalTurn(threadId, canonicalTurnId, true);
      }
    } catch (requestError) {
      if (activeThreadIdRef.current !== threadId) return;
      setError(getErrorMessage(requestError));
      setConnectionState("offline");
      setRuntime((current) => ({ ...current, status: "degraded", agentReady: false }));
    }
  };

  const createThread = async (
    title = "新任务",
    projectId: string | null = activeProjectIdRef.current,
  ) => {
    let thread: AgentThread;
    if (connectionRef.current === "online") {
      try {
        thread = await api.createThread(title, projectId);
      } catch (requestError) {
        setError(getErrorMessage(requestError));
        throw requestError;
      }
    } else if (demoFallbackEnabled()) {
      const createdAt = new Date().toISOString();
      thread = { id: makeId("thread"), title, createdAt, updatedAt: createdAt, projectId: projectId || undefined };
    } else {
      const errorMessage = "Agent 服务当前不可用，请重新连接后再试。";
      setError(errorMessage);
      throw new Error(errorMessage);
    }
    updateThreads((current) => [thread, ...current]);
    setMessagesByThread((current) => ({ ...current, [thread.id]: [] }));
    activeThreadIdRef.current = thread.id;
    setActiveThreadId(thread.id);
    setActiveProjectSelection(thread.projectId || projectId || null);
    setSelectedRunId(null);
    return thread;
  };

  const renameThread = async (threadId: string, title: string) => {
    const trimmed = title.trim();
    if (!trimmed) return;
    updateThreads((current) => current.map((thread) => (thread.id === threadId ? { ...thread, title: trimmed } : thread)));
    if (connectionRef.current !== "online") return;
    try {
      const updated = await api.updateThread(threadId, { title: trimmed });
      updateThreads((current) => current.map((thread) => (thread.id === threadId ? updated : thread)));
    } catch (requestError) {
      setError(getErrorMessage(requestError));
    }
  };

  const deleteThread = async (threadId: string) => {
    if (connectionRef.current === "online") {
      try {
        await api.deleteThread(threadId);
      } catch (requestError) {
        setError(getErrorMessage(requestError));
        return;
      }
    }
    const deletingActiveThread = activeThreadIdRef.current === threadId;
    if (deletingActiveThread) abortCurrentWork();
    const remaining = threadsRef.current.filter((thread) => thread.id !== threadId);
    updateThreads(remaining);
    setMessagesByThread((current) => {
      const next = { ...current };
      delete next[threadId];
      return next;
    });
    setRuns((current) => Object.fromEntries(
      Object.entries(current).filter(([, run]) => run.threadId !== threadId),
    ));
    if (deletingActiveThread) {
      const nextThreadId = remaining[0]?.id || null;
      activeThreadIdRef.current = nextThreadId;
      setActiveThreadId(nextThreadId);
      setSelectedRunId(null);
      if (nextThreadId && connectionRef.current === "online") void loadThread(nextThreadId);
    }
  };

  const selectProject = async (projectId: string) => {
    abortCurrentWork();
    activeThreadIdRef.current = null;
    setActiveThreadId(null);
    setSelectedRunId(null);
    setActiveProjectSelection(projectId);
    setError(null);
    const known = projectsRef.current.find((project) => project.id === projectId);
    if (!known || connectionRef.current !== "online") return;
    try {
      const project = typeof api.getProject === "function" ? await api.getProject(projectId) : known;
      if (activeProjectIdRef.current !== projectId) return;
      storeProject(project);
      await loadProjectCatalog(project);
    } catch (requestError) {
      if (activeProjectIdRef.current === projectId) setError(`无法打开项目：${getErrorMessage(requestError)}`);
    }
  };

  const openProjectFolder = async () => {
    const picker = window.knowledgeAgentDesktop?.selectProjectFolder;
    if (!picker) {
      setError("打开文件夹需要使用 Veyrin 桌面版。");
      return null;
    }
    setError(null);
    try {
      const rootPath = await picker();
      if (!rootPath) return null;
      setProjectAction("open");
      const project = await api.openProject(rootPath);
      storeProject(project);
      abortCurrentWork();
      activeThreadIdRef.current = null;
      setActiveThreadId(null);
      setSelectedRunId(null);
      setActiveProjectSelection(project.id);
      if (project.scanStatus !== "scanning") await loadProjectCatalog(project);
      return project;
    } catch (requestError) {
      setError(`无法打开项目文件夹：${getErrorMessage(requestError)}`);
      return null;
    } finally {
      setProjectAction(null);
    }
  };

  const rescanProject = async (projectId: string) => {
    const project = projectsRef.current.find((item) => item.id === projectId);
    if (!project || typeof api.rescanProject !== "function") return;
    setProjectAction(`rescan:${projectId}`);
    setError(null);
    try {
      const updated = await api.rescanProject(projectId);
      storeProject(updated);
    } catch (requestError) {
      setError(`无法重新扫描 ${project.displayName}：${getErrorMessage(requestError)}`);
    } finally {
      setProjectAction(null);
    }
  };

  const revealProject = async (projectId: string) => {
    const project = projectsRef.current.find((item) => item.id === projectId);
    if (!project) return;
    const reveal = window.knowledgeAgentDesktop?.revealProjectFolder;
    if (!reveal) {
      setError("在 Finder 中显示文件夹需要使用 Veyrin 桌面版。");
      return;
    }
    setProjectAction(`reveal:${projectId}`);
    setError(null);
    try {
      await reveal(project.rootPath);
    } catch (requestError) {
      setError(`无法显示项目文件夹：${getErrorMessage(requestError)}`);
    } finally {
      setProjectAction(null);
    }
  };

  const relocateProject = async (projectId: string) => {
    const project = projectsRef.current.find((item) => item.id === projectId);
    const picker = window.knowledgeAgentDesktop?.selectProjectFolder;
    if (!project || !picker || typeof api.relocateProject !== "function") {
      if (!picker) setError("重新定位文件夹需要使用 Veyrin 桌面版。");
      return;
    }
    setError(null);
    try {
      const rootPath = await picker();
      if (!rootPath) return;
      setProjectAction(`relocate:${projectId}`);
      const updated = await api.relocateProject(projectId, rootPath);
      storeProject(updated);
      if (activeProjectIdRef.current === projectId && updated.scanStatus !== "scanning") {
        await loadProjectCatalog(updated);
      }
    } catch (requestError) {
      setError(`无法重新定位 ${project.displayName}：${getErrorMessage(requestError)}`);
    } finally {
      setProjectAction(null);
    }
  };

  const renameProject = async (projectId: string, displayName: string) => {
    const trimmed = displayName.trim();
    if (!trimmed || typeof api.updateProject !== "function") return;
    const previous = projectsRef.current.find((project) => project.id === projectId);
    if (!previous) return;
    storeProject({ ...previous, displayName: trimmed });
    try {
      const updated = await api.updateProject(projectId, { displayName: trimmed });
      storeProject(updated);
    } catch (requestError) {
      storeProject(previous);
      setError(`无法重命名项目：${getErrorMessage(requestError)}`);
    }
  };

  const archiveProject = async (projectId: string) => {
    if (typeof api.updateProject !== "function") return;
    const project = projectsRef.current.find((item) => item.id === projectId);
    if (!project) return;
    setProjectAction(`archive:${projectId}`);
    setError(null);
    try {
      await api.updateProject(projectId, { archived: true });
      updateProjects((current) => current.filter((item) => item.id !== projectId));
      if (activeProjectIdRef.current === projectId) {
        abortCurrentWork();
        setActiveProjectSelection(null);
        const recent = threadsRef.current.find((thread) => !thread.projectId);
        if (recent) await loadThread(recent.id);
        else {
          activeThreadIdRef.current = null;
          setActiveThreadId(null);
          setSelectedRunId(null);
        }
      }
    } catch (requestError) {
      setError(`无法从侧栏移除 ${project.displayName}：${getErrorMessage(requestError)}`);
    } finally {
      setProjectAction(null);
    }
  };

  const pollingProject = activeProjectId
    ? projects.find((project) => project.id === activeProjectId)
    : undefined;

  useEffect(() => {
    if (
      connection !== "online" ||
      !pollingProject ||
      pollingProject.scanStatus !== "scanning" ||
      typeof api.getProject !== "function"
    ) return undefined;
    let cancelled = false;
    const timer = window.setTimeout(async () => {
      try {
        const updated = await api.getProject(pollingProject.id);
        if (cancelled) return;
        storeProject(updated);
        if (updated.scanStatus !== "scanning") await loadProjectCatalog(updated, false);
      } catch (requestError) {
        if (!cancelled && activeProjectIdRef.current === pollingProject.id) {
          setError(`无法刷新项目扫描状态：${getErrorMessage(requestError)}`);
        }
      }
    }, 1_000);
    return () => {
      cancelled = true;
      window.clearTimeout(timer);
    };
  }, [connection, pollingProject?.id, pollingProject?.scanStatus]);

  const applyEvent = (
    threadId: string,
    runId: string,
    event: AgentEvent,
    updateRuntime = true,
    updateMessageContent = true,
  ) => {
    const payload = eventPayload(event);
    const runEvents = [...(runEventsRef.current[runId] || []), event];
    runEventsRef.current[runId] = runEvents;
    const projectedSteps = projectRunEvent(runStepsRef.current[runId] || [], event, runEvents.length - 1);
    runStepsRef.current[runId] = projectedSteps;
    setRuns((current) => {
      const previous = current[runId];
      if (!previous) return current;
      let next: AgentRun = { ...previous };

      if (event.type === "run.status") {
        const statusRun = normalizeRun({
          ...payload,
          id: runId,
          thread_id: threadId,
          created_at: previous.createdAt,
          started_at: previous.startedAt,
          completed_at: previous.completedAt,
        });
        next = mergeRun(previous, statusRun);
      } else if (event.type === "skill.selected") {
        const skill = eventSkillName(payload) || scalarText(getValue(payload, "name"));
        if (skill) next.skill = skill;
      } else if (
        event.type === "tool.started" ||
        event.type === "tool.completed" ||
        event.type === "tool.failed" ||
        event.type === "tool.cancelled"
      ) {
        const toolData = nestedEventObject(payload, "tool_call", "toolCall");
        const status = event.type === "tool.started"
          ? "running"
          : event.type === "tool.failed"
            ? "failed"
            : event.type === "tool.cancelled"
              ? "cancelled"
              : "completed";
        const patch = toolEventPatch(toolData, status);
        const merged = mergeToolCalls(
          next.toolCalls,
          patch,
          event.id ? `tool-event-${event.id}` : makeId("tool"),
        );
        next.toolCalls = merged.calls;
      } else if (event.type === "approval.required") {
        const approval = normalizeApproval(getValue(payload, "approval", "request") || payload, runId);
        if (approval) {
          const approvals = [...next.approvals.filter((item) => item.id !== approval.id), approval];
          next = { ...next, status: "waiting_approval", approvals, approval };
        }
      } else if (event.type === "approval.resolved") {
        const approvalStatus = String(getValue(payload, "status", "decision") || "approved");
        const approvalId = String(getValue(payload, "approval_id", "approvalId", "id") || "");
        const existingApproval = next.approvals.find((approval) => approval.id === approvalId);
        const resolvedApproval: ApprovalRequest = {
          id: approvalId || event.id || makeId("approval"),
          runId,
          toolName: scalarText(getValue(payload, "tool_name", "toolName")) || existingApproval?.toolName || "工具调用",
          reason: existingApproval?.reason || "工具调用审批",
          riskLevel: existingApproval?.riskLevel || "low",
          input: existingApproval?.input,
          toolCallId: existingApproval?.toolCallId,
          status: approvalStatus === "rejected" ? "rejected" : "approved",
        };
        const approvals = existingApproval ? next.approvals.map((approval) =>
          approval.id === approvalId
            ? resolvedApproval
            : approval,
        ) : [...next.approvals, resolvedApproval];
        const pendingApproval = approvals.find((approval) => approval.status === "pending");
        next = {
          ...next,
          status: pendingApproval ? "waiting_approval" : "running",
          approvals,
          approval: pendingApproval,
        };
      } else if (event.type === "source.added") {
        const sourceData = nestedEventObject(payload, "source");
        const explicitId = scalarText(getValue(sourceData, "id", "source_id", "sourceId", "chunk_id", "chunkId"));
        const source = normalizeSource(sourceData, next.sources.length);
        const duplicate = explicitId
          ? next.sources.some((item) => item.id === source.id)
          : next.sources.some((item) => sourceFingerprint(item) === sourceFingerprint(source));
        if (!duplicate) next.sources = [...next.sources, source];
      } else if (event.type === "artifact.created") {
        const artifactData = nestedEventObject(payload, "artifact");
        const explicitId = scalarText(getValue(artifactData, "id", "artifact_id", "artifactId"));
        const artifact = normalizeArtifact(artifactData, next.artifacts.length);
        const duplicate = explicitId
          ? next.artifacts.some((item) => item.id === artifact.id)
          : next.artifacts.some((item) => artifactFingerprint(item) === artifactFingerprint(artifact));
        if (!duplicate) next.artifacts = [...next.artifacts, artifact];
      } else if (event.type === "trace.updated") {
        next.trace = normalizeTrace(getValue(payload, "trace") || payload) || next.trace;
      } else if (event.type === "message.delta" || event.type === "message.completed") {
        const skill = eventSkillName(payload);
        if (skill) {
          next.skill = skill;
        }
      } else if (event.type === "run.completed" || event.type === "run.failed" || event.type === "run.cancelled") {
        const status = event.type === "run.completed" ? "completed" : event.type === "run.failed" ? "failed" : "cancelled";
        next = mergeRun(next, normalizeRun({
          ...payload,
          id: runId,
          thread_id: threadId,
          status,
          created_at: next.createdAt,
          started_at: next.startedAt,
          completed_at: next.completedAt || event.timestamp,
        }));
        next.completedAt = next.completedAt || event.timestamp || new Date().toISOString();
        if (status === "failed") {
          next.error = scalarText(getValue(payload, "message", "error", "detail")) || next.error;
        }
      } else if (event.type === "error") {
        next.status = "failed";
        next.error = String(getValue(payload, "message", "error", "detail") || "运行失败");
      }
      next.steps = projectedSteps;
      return { ...current, [runId]: next };
    });

    if (updateRuntime && (event.type === "run.failed" || event.type === "error")) {
      const category = String(getValue(payload, "category", "error_category", "errorCategory") || "").toLowerCase();
      const message = String(getValue(payload, "message", "error", "detail") || "").toLowerCase();
      const modelFailure = new Set([
        "connection",
        "timeout",
        "rate_limit",
        "authentication",
        "configuration",
        "provider_unavailable",
        "bad_request",
      ]).has(category) || /connection error|无法连接模型|api key|rate limit|模型服务|模型凭据/.test(message);
      if (modelFailure) {
        setRuntime((current) => ({ ...current, status: "degraded" }));
      }
    } else if (updateRuntime && event.type === "run.completed" && connectionRef.current === "online") {
      setRuntime((current) => ({ ...current, status: "ready" }));
    }

    if (event.type === "message.delta" || event.type === "message.completed") {
      const text = eventText(event);
      const skill = eventSkillName(payload);
      storeMessages(threadId, (current) =>
        current.map((message) => {
          if (message.runId !== runId || message.role !== "assistant") return message;
          const content = updateMessageContent
            ? event.type === "message.delta" ? `${message.content}${text}` : text || message.content
            : message.content;
          return { ...message, content, skill: skill || message.skill, streaming: event.type === "message.delta" };
        }),
      );
    }
    if (event.type === "run.completed" || event.type === "run.failed" || event.type === "run.cancelled" || event.type === "error") {
      const fallbackText = eventText(event);
      storeMessages(threadId, (current) =>
        current.map((message) =>
          message.runId === runId
            ? {
                ...message,
                content: message.content || fallbackText,
                streaming: false,
                error: event.type === "run.failed" || event.type === "error" ? fallbackText || "运行失败" : message.error,
              }
            : message,
        ),
      );
    }
  };

  const shouldApplyEvent = (runId: string, event: AgentEvent) => {
    if (event.id) eventCursorRef.current[runId] = event.id;
    const dataSignature = JSON.stringify(event.data).slice(0, 500);
    const signature = event.id || `${event.type}:${event.timestamp || ""}:${dataSignature}`;
    const seen = seenEventsRef.current[runId] || new Set<string>();
    if (seen.has(signature)) return false;
    seen.add(signature);
    seenEventsRef.current[runId] = seen;
    return true;
  };

  const refreshRun = async (threadId: string, runId: string, signal?: AbortSignal) => {
    const [runResult, messagesResult] = await Promise.allSettled([api.getRun(runId), api.listMessages(threadId)]);
    if (signal?.aborted) return null;
    const select = activeThreadIdRef.current === threadId;
    if (runResult.status === "fulfilled") {
      storeRun(runResult.value, select);
      ensureAssistantMessage(threadId, runResult.value);
    }
    if (messagesResult.status === "fulfilled") hydrateMessages(threadId, messagesResult.value, select);
    if (runResult.status === "fulfilled" && runResult.value.turnId) {
      await hydrateCanonicalTurn(
        threadId,
        runResult.value.turnId,
        TERMINAL_STATUSES.has(runResult.value.status) || runResult.value.status === "waiting_approval",
      );
    }
    return runResult.status === "fulfilled" ? runResult.value : null;
  };

  function ensureAssistantMessage(threadId: string, run: AgentRun) {
    storeMessages(threadId, (current) => {
      const fallbackContent = run.status === "failed"
        ? run.error || "运行失败"
        : run.status === "cancelled"
          ? "本次运行已取消。"
          : "";
      let found = false;
      const updated = current.map((message) => {
        if (message.runId !== run.id || message.role !== "assistant") return message;
        found = true;
        if (!TERMINAL_STATUSES.has(run.status)) return message;
        return {
          ...message,
          content: message.content || fallbackContent,
          streaming: false,
          error: run.status === "failed" ? message.error || fallbackContent : message.error,
        };
      });
      if (found) return updated;
      if (run.status === "completed") return updated;
      return [
        ...updated,
        {
          id: makeId("message-assistant"),
          threadId,
          runId: run.id,
          role: "assistant",
          content: fallbackContent,
          createdAt: run.createdAt,
          streaming: !TERMINAL_STATUSES.has(run.status),
          error: run.status === "failed" ? fallbackContent : undefined,
        },
      ];
    });
  }

  function followRun(threadId: string, runId: string) {
    abortCurrentWork();
    const controller = new AbortController();
    bindController(controller, runId);
    void followRemoteRun(threadId, runId, controller);
  }

  async function followRemoteRun(threadId: string, runId: string, controller: AbortController) {
    let cursor = eventCursorRef.current[runId];
    let reconnectAttempts = 0;
    while (!controller.signal.aborted) {
      try {
        const stream = cursor === undefined
          ? api.runEvents(runId, controller.signal)
          : api.runEvents(runId, controller.signal, cursor);
        for await (const event of stream) {
          if (controller.signal.aborted) return;
          if (connectionRef.current !== "online") {
            setConnectionState("online");
            setRuntime((current) => ({ ...current, status: "ready", provider: "FastAPI" }));
            setError(null);
          }
          if (event.id) {
            cursor = event.id;
            eventCursorRef.current[runId] = event.id;
          }
          reconnectAttempts = 0;
          if (shouldApplyEvent(runId, event)) applyEvent(threadId, runId, event);
        }
        if (controller.signal.aborted) return;
        const snapshot = await refreshRun(threadId, runId, controller.signal);
        if (!snapshot) throw new Error("无法刷新运行状态");
        if (TERMINAL_STATUSES.has(snapshot.status) || snapshot.status === "waiting_approval") break;
        reconnectAttempts = 0;
        await wait(250, controller.signal);
      } catch (runError) {
        if (controller.signal.aborted || (runError instanceof DOMException && runError.name === "AbortError")) return;
        const status = errorStatus(runError);
        reconnectAttempts += 1;
        if (status !== undefined && status < 500 && status !== 408 && status !== 429) {
          setConnectionState("offline");
          setRuntime((current) => ({ ...current, status: "degraded" }));
          setError(`与 Agent 服务的连接已中断：${getErrorMessage(runError)}`);
          return;
        }
        if (reconnectAttempts === 5) {
          setConnectionState("offline");
          setRuntime((current) => ({ ...current, status: "degraded" }));
          setError("Agent 服务暂时不可用，正在后台自动重连当前运行…");
        }
        try {
          await wait(Math.min(5_000, 250 * (2 ** (reconnectAttempts - 1))), controller.signal);
        } catch (waitError) {
          if (controller.signal.aborted || (waitError instanceof DOMException && waitError.name === "AbortError")) return;
          throw waitError;
        }
      }
    }
    if (!controller.signal.aborted && connectionRef.current !== "online") {
      setConnectionState("online");
      setRuntime((current) => ({ ...current, status: "ready", provider: "FastAPI" }));
    }
  }

  const finishDemoRun = async (
    threadId: string,
    runId: string,
    prompt: string,
    controller: AbortController,
    toolAllowed = true,
  ) => {
    await wait(220, controller.signal);
    applyEvent(threadId, runId, {
      id: `${runId}:demo:tool-result`,
      type: toolAllowed ? "tool.completed" : "tool.cancelled",
      data: {
        id: `${runId}-tool`,
        name: prompt.includes("Python") ? "python_exec" : "rag_search",
        status: toolAllowed ? "completed" : "cancelled",
        success: toolAllowed ? true : undefined,
        duration_ms: 286,
        output: toolAllowed ? "演示工具执行完成" : "用户拒绝了本次受保护工具调用",
      },
    });
    const answer = !toolAllowed
      ? "你拒绝了受保护工具调用，我已跳过该操作并继续完成本轮。由于缺少工具结果，我不会编造分析结论；你可以调整任务后重试。"
      : prompt.includes("Python")
        ? "已在获得确认后完成 Python 分析。演示模式不会真正执行本地代码；连接 FastAPI 后，这里会展示实际输出、工具策略和完整 Trace。"
        : `我已经完成了这项任务的演示执行：**${prompt}**\n\n当前处于离线演示模式，因此结果使用本地事件流生成。连接 FastAPI 后，同一界面会实时接收模型 token、工具调用、知识来源、产物和 Trace。`;
    const chunks = answer.match(/.{1,18}/gs) || [answer];
    for (const [index, chunk] of chunks.entries()) {
      await wait(45, controller.signal);
      applyEvent(threadId, runId, {
        id: `${runId}:demo:message-delta:${index + 1}`,
        type: "message.delta",
        data: { delta: chunk },
      });
    }
    applyEvent(threadId, runId, {
      id: `${runId}:demo:trace`,
      type: "trace.updated",
      data: {
        trace_id: `${runId}-trace`,
        summary: { total_duration_ms: 1480, llm_calls: 2, tool_calls: 1, tool_errors: 0, tokens: { input_tokens: 620, output_tokens: 148 } },
        spans: [
          { span_id: "root", type: "run", name: "agent.run", status: "completed", duration_ms: 1480 },
          { span_id: "tool", parent_id: "root", type: "tool", name: "demo_tool", status: "completed", duration_ms: 286 },
        ],
      },
    });
    applyEvent(threadId, runId, {
      id: `${runId}:demo:run-completed`,
      type: "run.completed",
      data: { status: "completed" },
    });
    demoPendingRef.current = null;
  };

  const simulateDemoRun = async (threadId: string, runId: string, prompt: string, controller: AbortController) => {
    try {
      await wait(180, controller.signal);
      applyEvent(threadId, runId, {
        id: `${runId}:demo:run-status`,
        type: "run.status",
        data: { status: "running" },
      });
      await wait(280, controller.signal);
      const needsApproval = /(python|代码|导入|重建|删除)/i.test(prompt);
      const toolName = needsApproval ? "python_exec" : "rag_search";
      applyEvent(threadId, runId, {
        id: `${runId}:demo:tool-started`,
        type: "tool.started",
        data: { id: `${runId}-tool`, name: toolName, status: "running", input: { task: prompt } },
      });
      if (needsApproval) {
        const approval: ApprovalRequest = {
          id: `${runId}-approval`,
          runId,
          toolCallId: `${runId}-tool`,
          toolName,
          reason: "该工具可以执行本地代码，需要你确认本次操作。",
          riskLevel: "high",
          status: "pending",
          input: { task: prompt },
        };
        demoPendingRef.current = { threadId, runId, prompt };
        applyEvent(threadId, runId, {
          id: `${runId}:demo:approval-required`,
          type: "approval.required",
          data: approval as unknown as Record<string, unknown>,
        });
        return;
      }
      applyEvent(threadId, runId, {
        id: `${runId}:demo:source`,
        type: "source.added",
        data: { id: `${runId}-source`, title: "business_rules.md", citation: "[business_rules.md]", score: 0.91, excerpt: "离线演示检索结果。" },
      });
      await finishDemoRun(threadId, runId, prompt, controller);
    } catch (runError) {
      if (!(runError instanceof DOMException && runError.name === "AbortError")) setError(getErrorMessage(runError));
    }
  };

  const sendMessage = async ({ content, attachments }: ComposerSubmit) => {
    const prompt = content.trim();
    if (!prompt) return;
    setError(null);
    if (connectionRef.current !== "online" && !demoFallbackEnabled()) {
      setError("Agent 服务当前不可用，请重新连接后再试。");
      return;
    }
    if (runtime.agentReady === false) {
      setError(runtime.setupHint || `请先配置 ${runtime.credentialEnv || "模型凭据"}，再启动 Agent。`);
      return;
    }
    if (runtime.dispatcherReady === false) {
      setError(runtime.setupHint || "Agent 调度器未就绪，请重新启动应用后再试。");
      return;
    }
    abortCurrentWork();
    const controller = new AbortController();
    bindController(controller, null);

    let threadId = activeThreadId;
    if (!threadId) {
      const created = await createThread(titleFromPrompt(prompt));
      threadId = created.id;
    }
    const currentThreadId = threadId;
    const currentThread = threads.find((thread) => thread.id === currentThreadId);
    const generatedTitle = titleFromPrompt(prompt);
    const shouldRenameThread = currentThread?.title === "新任务" || currentThread?.title === "新对话";
    const localMessage: AgentMessage = {
      id: makeId("message-user"),
      threadId: currentThreadId,
      role: "user",
      content: prompt,
      createdAt: new Date().toISOString(),
    };
    storeMessages(currentThreadId, (current) => [...current, localMessage]);
    updateThreads((current) =>
      current.map((thread) =>
        thread.id === currentThreadId
          ? {
              ...thread,
              title: shouldRenameThread ? generatedTitle : thread.title,
              preview: prompt,
              updatedAt: new Date().toISOString(),
            }
          : thread,
      ),
    );

    if (connectionRef.current === "online") {
      try {
        let started: { run: AgentRun; message?: AgentMessage };
        let startedTurnId: string | undefined;
        if (typeof api.startTurn === "function") {
          try {
            const canonical = await api.startTurn(currentThreadId, prompt, attachments);
            startedTurnId = canonical.turn.id;
            started = {
              run: normalizeRun({
                ...canonical.run,
                id: canonical.run.id,
                thread_id: canonical.run.threadId,
                trigger_message_id: canonical.turn.triggerMessageId,
                turn_id: canonical.run.turnId,
                status: canonical.run.status,
                attempt_ordinal: canonical.run.attemptOrdinal,
                resume_count: canonical.run.resumeCount,
                retry_of_run_id: canonical.run.retryOfRunId,
                created_at: canonical.run.createdAt,
                updated_at: canonical.run.updatedAt,
                started_at: canonical.run.startedAt,
                completed_at: canonical.run.completedAt,
                input: prompt,
              }),
              message: canonical.inputMessage,
            };
          } catch (canonicalError) {
            const status = errorStatus(canonicalError);
            if (status !== 404 && status !== 405 && status !== 501) throw canonicalError;
            // A packaged/older backend may expose only the v1 route. Keep the
            // fallback explicit so a real 4xx/5xx execution error is not
            // accidentally retried as a second Turn.
            started = await api.startRun(currentThreadId, prompt, attachments);
          }
        } else {
          started = await api.startRun(currentThreadId, prompt, attachments);
        }
        const run = started.run;
        if (shouldRenameThread) {
          void api.updateThread(currentThreadId, { title: generatedTitle })
            .then((updated) => {
              updateThreads((current) => current.map((thread) => (thread.id === currentThreadId ? updated : thread)));
            })
            .catch(() => undefined);
        }
        if (started.message) {
          storeMessages(currentThreadId, (current) =>
            current.map((message) => (
              message.id === localMessage.id
                ? { ...started.message!, threadId: currentThreadId }
                : message
            )),
          );
        }
        resetRunReplay(run.id);
        storeRun({ ...run, threadId: currentThreadId, steps: [] });
        storeMessages(currentThreadId, (current) => [
          ...current,
          {
            id: makeId("message-assistant"),
            threadId: currentThreadId,
            runId: run.id,
            role: "assistant",
            content: "",
            createdAt: new Date().toISOString(),
            streaming: true,
          },
        ]);
        bindControllerRun(controller, run.id);
        if (startedTurnId) void hydrateCanonicalTurn(currentThreadId, startedTurnId, true);
        void followRemoteRun(currentThreadId, run.id, controller);
        return;
      } catch (requestError) {
        const status = errorStatus(requestError);
        const configurationError = status === 503;
        const serverResponded = status !== undefined;
        setError(
          configurationError
            ? getErrorMessage(requestError)
            : serverResponded
              ? `任务未启动：${getErrorMessage(requestError)}`
              : `Agent 服务连接中断，本次任务未执行：${getErrorMessage(requestError)}`,
        );
        setConnectionState(serverResponded ? "online" : "offline");
        setRuntime((current) => ({
          ...current,
          status: serverResponded && !configurationError ? current.status : "degraded",
          ...(configurationError ? { agentReady: false } : {}),
        }));
        storeMessages(currentThreadId, (current) => [
          ...current,
          {
            id: makeId("message-system"),
            threadId: currentThreadId,
            role: "system",
            content: configurationError
              ? "Agent 运行环境尚未配置，本次任务没有启动。配置模型凭据后可直接重试。"
              : serverResponded
                ? `任务没有启动：${getErrorMessage(requestError)}`
                : "连接在任务启动前中断。为避免产生伪造结果，本次没有切换到演示执行；重新连接后请再次发送。",
            createdAt: new Date().toISOString(),
          },
        ]);
        return;
      }
    }

    const runId = makeId("run");
    const run: AgentRun = {
      id: runId,
      threadId: currentThreadId,
      status: "queued",
      input: prompt,
      createdAt: new Date().toISOString(),
      model: "Offline demo",
      skill: null,
      steps: [],
      toolCalls: [],
      sources: [],
      artifacts: [],
      approvals: [],
    };
    resetRunReplay(runId);
    storeRun(run);
    storeMessages(currentThreadId, (current) => [
      ...current,
      {
        id: makeId("message-assistant"),
        threadId: currentThreadId,
        runId,
        role: "assistant",
        content: "",
        createdAt: new Date().toISOString(),
        streaming: true,
      },
    ]);
    bindControllerRun(controller, runId);
    void simulateDemoRun(currentThreadId, runId, prompt, controller);
  };

  const cancelRun = async (runId: string) => {
    const previous = runs[runId];
    if (!previous || TERMINAL_STATUSES.has(previous.status)) return;
    if (connectionRef.current === "online") {
      try {
        const response = await api.cancelRun(runId);
        storeRun(response, activeThreadIdRef.current === previous.threadId);
        ensureAssistantMessage(previous.threadId, response);
        if (TERMINAL_STATUSES.has(response.status)) {
          try {
            const events = await api.listRunEvents(runId);
            for (const event of events) {
              if (shouldApplyEvent(runId, event)) applyEvent(previous.threadId, runId, event);
            }
          } catch {
            // The Run snapshot remains authoritative for status; activity stays limited to events already received.
          }
          abortRunWork(runId);
          storeMessages(previous.threadId, (current) =>
            current.map((message) => (message.runId === runId ? { ...message, streaming: false } : message)),
          );
        } else {
          followRun(previous.threadId, runId);
        }
        return;
      } catch (requestError) {
        const latest = await refreshRun(previous.threadId, runId);
        if (latest && TERMINAL_STATUSES.has(latest.status)) {
          abortRunWork(runId);
          ensureAssistantMessage(previous.threadId, latest);
          return;
        }
        setError(getErrorMessage(requestError));
        return;
      }
    }
    abortRunWork(runId);
    const completedAt = new Date().toISOString();
    applyEvent(previous.threadId, runId, {
      id: `${runId}:demo:run-cancelled`,
      type: "run.cancelled",
      timestamp: completedAt,
      data: { status: "cancelled", reason: "user_requested" },
    });
    const cancelled = { ...previous, status: "cancelled" as const, completedAt };
    ensureAssistantMessage(previous.threadId, cancelled);
  };

  const retryRun = async (runId: string) => {
    const previous = runs[runId];
    if (!previous) return;
    abortCurrentWork();
    const controller = new AbortController();
    bindController(controller, null);
    if (connectionRef.current === "online") {
      try {
        const nextRun = await api.retryRun(runId);
        resetRunReplay(nextRun.id);
        storeRun(nextRun);
        storeMessages(previous.threadId, (current) => [
          ...current,
          { id: makeId("message-assistant"), threadId: previous.threadId, runId: nextRun.id, role: "assistant", content: "", createdAt: new Date().toISOString(), streaming: true },
        ]);
        bindControllerRun(controller, nextRun.id);
        void followRemoteRun(previous.threadId, nextRun.id, controller);
        return;
      } catch (requestError) {
        setError(getErrorMessage(requestError));
        return;
      }
    }
    const nextRunId = makeId("run-retry");
    const nextRun: AgentRun = { ...previous, id: nextRunId, status: "queued", createdAt: new Date().toISOString(), completedAt: undefined, toolCalls: [], sources: [], artifacts: [], approvals: [], trace: undefined, approval: undefined, error: undefined, steps: [] };
    resetRunReplay(nextRunId);
    storeRun(nextRun);
    storeMessages(previous.threadId, (current) => [
      ...current,
      { id: makeId("message-assistant"), threadId: previous.threadId, runId: nextRunId, role: "assistant", content: "", createdAt: new Date().toISOString(), streaming: true },
    ]);
    bindControllerRun(controller, nextRunId);
    void simulateDemoRun(previous.threadId, nextRunId, previous.input || "重试任务", controller);
  };

  const resolveApproval = async (approval: ApprovalRequest, decision: "approve" | "always" | "reject") => {
    setError(null);
    if (connectionRef.current === "online") {
      try {
        const responseRun = decision === "reject"
          ? await api.reject(approval.id)
          : await api.approve(approval.id, decision === "always");
        setRuns((current) => ({
          ...current,
          [approval.runId]: current[approval.runId]
            ? (() => {
                const approvals = current[approval.runId].approvals.map((item) =>
                  item.id === approval.id
                    ? {
                        ...item,
                        status: decision === "reject" ? "rejected" as const : "approved" as const,
                      }
                    : item,
                );
                const pendingApproval = approvals.find((item) => item.status === "pending");
                return {
                  ...current[approval.runId],
                  status: pendingApproval ? "waiting_approval" : responseRun?.status || "running",
                  approvals,
                  approval: pendingApproval,
                };
              })()
            : current[approval.runId],
        }));
        const run = runs[approval.runId];
        if (run) {
          await refreshRun(run.threadId, run.id);
          followRun(run.threadId, run.id);
        }
      } catch (requestError) {
        setError(getErrorMessage(requestError));
      }
      return;
    }
    const pending = demoPendingRef.current;
    if (!pending || pending.runId !== approval.runId) return;
    if (decision === "reject") {
      applyEvent(pending.threadId, pending.runId, {
        id: `${pending.runId}:demo:approval-resolved`,
        type: "approval.resolved",
        data: { approval_id: approval.id, tool_name: approval.toolName, status: "rejected" },
      });
      abortCurrentWork();
      const controller = new AbortController();
      bindController(controller, pending.runId);
      void finishDemoRun(pending.threadId, pending.runId, pending.prompt, controller, false);
      return;
    }
    applyEvent(pending.threadId, pending.runId, {
      id: `${pending.runId}:demo:approval-resolved`,
      type: "approval.resolved",
      data: { approval_id: approval.id, tool_name: approval.toolName, status: "approved" },
    });
    abortCurrentWork();
    const controller = new AbortController();
    bindController(controller, pending.runId);
    void finishDemoRun(pending.threadId, pending.runId, pending.prompt, controller);
  };

  const reconcileToolIntent = async (
    intent: ToolIntent,
    disposition: ToolReconciliationDisposition,
  ) => {
    if (reconcilingToolIntentsRef.current.has(intent.id)) return;
    const run = runs[intent.runId];
    if (!run) return;
    if (connectionRef.current !== "online") {
      setError("当前无法连接 Agent 服务，暂时不能提交工具效果核对结果。");
      return;
    }

    reconcilingToolIntentsRef.current.add(intent.id);
    setError(null);
    try {
      await api.reconcileToolIntent(intent.id, disposition);
      await refreshRun(run.threadId, run.id);
    } catch (requestError) {
      setError(`无法保存 ${intent.toolName} 的核对结果：${getErrorMessage(requestError)}`);
    } finally {
      reconcilingToolIntentsRef.current.delete(intent.id);
    }
  };

  const messages = activeThreadId ? messagesByThread[activeThreadId] || [] : [];
  const activeThread = threads.find((thread) => thread.id === activeThreadId) || null;
  const activeProject = activeProjectId
    ? projects.find((project) => project.id === activeProjectId) || null
    : null;
  const activeProjectCatalog = activeProjectId ? catalogsByProject[activeProjectId] || null : null;
  const threadRuns = useMemo(
    () => Object.values(runs).filter((run) => run.threadId === activeThreadId).sort((a, b) => new Date(b.createdAt).getTime() - new Date(a.createdAt).getTime()),
    [runs, activeThreadId],
  );
  const selectedRun = (selectedRunId && runs[selectedRunId]) || threadRuns[0] || null;
  const activeRun = threadRuns.find((run) => !TERMINAL_STATUSES.has(run.status)) || null;

  const selectRun = async (runId: string) => {
    setSelectedRunId(runId);
    if (connectionRef.current !== "online") return;
    const known = runs[runId];
    if (!known) return;
    try {
      const [snapshot, events] = await Promise.all([api.getRun(runId), api.listRunEvents(runId)]);
      resetRunReplay(runId);
      storeRun(snapshot);
      ensureAssistantMessage(known.threadId, snapshot);
      const hasAssistantContent = (messagesByThread[known.threadId] || []).some(
        (message) => message.runId === runId && message.role === "assistant" && Boolean(message.content),
      );
      for (const event of events) {
        if (!shouldApplyEvent(runId, event)) continue;
        const isMessageEvent = event.type === "message.delta" || event.type === "message.completed";
        applyEvent(known.threadId, runId, event, false, !isMessageEvent || !hasAssistantContent);
      }
      const canonicalTurnId = known.turnId || await findCanonicalTurnForRun(known.threadId, runId);
      if (canonicalTurnId) await hydrateCanonicalTurn(known.threadId, canonicalTurnId, true);
    } catch (requestError) {
      setError(`无法加载完整运行记录：${getErrorMessage(requestError)}`);
    }
  };

  const reconnect = async () => {
    setError(null);
    setConnectionState("connecting");
    try {
      const [remoteThreads, remoteProjects, health, capabilities] = await Promise.all([
        api.listThreads(),
        loadProjects(),
        api.getHealth(),
        loadSkillCapabilities(),
      ]);
      setConnectionState("online");
      setRuntime((current) => ({ ...current, ...health }));
      setSkills(capabilities);
      updateThreads(remoteThreads);
      updateProjects(remoteProjects);
      const preferred = remoteThreads.find((thread) => thread.id === activeThreadIdRef.current) || remoteThreads[0];
      if (preferred) await loadThread(preferred.id);
      else if (remoteProjects[0]) await selectProject(remoteProjects[0].id);
      else {
        activeThreadIdRef.current = null;
        setActiveThreadId(null);
        setActiveProjectSelection(null);
        setSelectedRunId(null);
      }
    } catch (requestError) {
      setConnectionState("offline");
      setRuntime((current) => ({ ...current, status: "degraded" }));
      setError(`仍无法连接 Agent 服务：${getErrorMessage(requestError)}`);
    }
  };

  const refreshRuntime = async () => {
    try {
      const health = await api.getHealth();
      setConnectionState("online");
      setRuntime((current) => ({ ...current, ...health }));
      setError(null);
    } catch (requestError) {
      setError(`无法检测 Agent 配置：${getErrorMessage(requestError)}`);
    }
  };

  const downloadArtifact = async (artifact: Artifact) => {
    setError(null);
    try {
      await api.downloadArtifact(artifact);
    } catch (requestError) {
      setError(`无法下载 ${artifact.title}：${getErrorMessage(requestError)}`);
    }
  };

  return {
    threads,
    projects,
    activeThread,
    activeThreadId,
    activeProject,
    activeProjectId,
    activeProjectCatalog,
    projectCatalogLoading,
    projectAction,
    messages,
    runs: threadRuns,
    activeRun,
    selectedRun,
    selectedRunId,
    canonicalProjections,
    connection,
    runtime,
    skills,
    booting,
    error,
    selectThread: loadThread,
    selectProject,
    selectRun,
    createThread,
    openProjectFolder,
    rescanProject,
    revealProject,
    relocateProject,
    renameProject,
    archiveProject,
    renameThread,
    deleteThread,
    sendMessage,
    cancelRun,
    retryRun,
    resolveApproval,
    reconcileToolIntent,
    downloadArtifact,
    reconnect,
    refreshRuntime,
    clearError: () => setError(null),
  };
}
