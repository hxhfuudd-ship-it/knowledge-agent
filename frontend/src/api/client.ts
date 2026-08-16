import type {
  AgentEvent,
  AgentMessage,
  AgentRun,
  AgentThread,
  Artifact,
  AttachmentInput,
  CreateRunInput,
  PluginMarketplace,
  PluginSummary,
  Project,
  ProjectCatalog,
  RuntimeStatus,
  SkillCapability,
  CanonicalAttempt,
  CanonicalEvent,
  CanonicalItem,
  CanonicalTurn,
  ToolIntent,
  ToolReconciliationDisposition,
} from "../types";
import {
  asRecord,
  normalizeEvent,
  normalizeMessage,
  normalizePlugin,
  normalizePluginMarketplace,
  normalizeProject,
  normalizeProjectCatalog,
  normalizeRun,
  normalizeThread,
  normalizeToolIntent,
  unwrapList,
} from "./normalizers";
import {
  normalizeCanonicalAttempt,
  normalizeCanonicalEvent,
  normalizeCanonicalItem,
  normalizeCanonicalTurn,
} from "../canonicalReplay";

let resolvedApiBase: Promise<string> | null = null;

function withApiPath(value: string) {
  const trimmed = value.replace(/\/$/, "");
  return trimmed.endsWith("/api") ? trimmed : `${trimmed}/api`;
}

async function getApiBase() {
  if (!resolvedApiBase) {
    resolvedApiBase = (async () => {
      if (window.knowledgeAgentDesktop) {
        const desktopBase = await window.knowledgeAgentDesktop.getBackendBaseUrl();
        if (desktopBase) return withApiPath(desktopBase);
      }
      return (import.meta.env.VITE_API_BASE_URL || "/api").replace(/\/$/, "");
    })();
  }
  return resolvedApiBase;
}

async function resolveArtifactUrl(value: string) {
  const href = value.trim();
  if (/^https?:\/\//i.test(href) || href.startsWith("blob:")) return href;
  if (href.startsWith("/api/")) {
    const apiBase = await getApiBase();
    return `${apiBase}${href.slice(4)}`;
  }
  throw new Error("产物下载地址不受支持");
}

async function responseError(response: Response, fallback: string) {
  const contentType = response.headers.get("content-type") || "";
  const body = contentType.includes("application/json")
    ? await response.json().catch(() => null)
    : await response.text().catch(() => "");
  const detail = asRecord(body);
  return new ApiError(String(detail.detail || detail.message || fallback), response.status, body);
}

function normalizeRuntimeStatus(value: unknown): RuntimeStatus {
  const item = asRecord(value);
  const agentReady = item.agent_ready !== false;
  const dispatcherReady = item.dispatcher_ready !== false;
  const setupHint = typeof item.setup_hint === "string"
    ? item.setup_hint
    : !dispatcherReady
      ? "Agent 调度器未就绪，请重新启动应用后再试。"
      : undefined;
  return {
    agentName: "Veyrin",
    model: String(item.model || "Agent Runtime"),
    provider: String(item.provider || "FastAPI"),
    status: agentReady && dispatcherReady ? "ready" : "degraded",
    agentReady,
    dispatcherReady,
    dispatcherStatus: String(item.dispatcher_status || (dispatcherReady ? "ready" : "degraded")),
    queuedRuns: typeof item.queued_runs === "number" ? item.queued_runs : undefined,
    credentialEnv: typeof item.credential_env === "string" ? item.credential_env : undefined,
    setupHint,
  };
}

export class ApiError extends Error {
  status: number;
  body?: unknown;

  constructor(message: string, status: number, body?: unknown) {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.body = body;
  }
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const apiBase = await getApiBase();
  const response = await fetch(`${apiBase}${path}`, {
    ...init,
    headers: {
      Accept: "application/json",
      ...(init?.body ? { "Content-Type": "application/json" } : {}),
      ...init?.headers,
    },
  });

  const contentType = response.headers.get("content-type") || "";
  const body = contentType.includes("application/json")
    ? await response.json().catch(() => null)
    : await response.text().catch(() => "");

  if (!response.ok) {
    const detail = asRecord(body);
    throw new ApiError(
      String(detail.detail || detail.message || `请求失败（${response.status}）`),
      response.status,
      body,
    );
  }
  return body as T;
}

function fileToBase64(file: File): Promise<string> {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onerror = () => reject(reader.error || new Error(`无法读取附件 ${file.name}`));
    reader.onload = () => {
      const result = String(reader.result || "");
      const separator = result.indexOf(",");
      if (separator < 0) {
        reject(new Error(`无法编码附件 ${file.name}`));
        return;
      }
      resolve(result.slice(separator + 1));
    };
    reader.readAsDataURL(file);
  });
}

async function serializeAttachments(attachments: AttachmentInput[]) {
  return Promise.all(
    attachments.map(async (attachment) => ({
      id: attachment.id,
      name: attachment.name,
      size: attachment.size,
      type: attachment.file.type || undefined,
      content_base64: await fileToBase64(attachment.file),
    })),
  );
}

export function parseSseBlock(block: string): AgentEvent | null {
  let eventType = "event";
  let eventId: string | undefined;
  const dataLines: string[] = [];

  for (const rawLine of block.split(/\r?\n/)) {
    const line = rawLine.trimEnd();
    if (!line || line.startsWith(":")) continue;
    const separator = line.indexOf(":");
    const field = separator === -1 ? line : line.slice(0, separator);
    const value = separator === -1 ? "" : line.slice(separator + 1).replace(/^ /, "");
    if (field === "event") eventType = value;
    if (field === "id") eventId = value;
    if (field === "data") dataLines.push(value);
  }

  if (!dataLines.length && eventType === "event") return null;
  const dataText = dataLines.join("\n");
  let parsed: unknown = { content: dataText };
  if (dataText) {
    try {
      parsed = JSON.parse(dataText);
    } catch {
      parsed = { content: dataText };
    }
  }
  return normalizeEvent(parsed, eventType, eventId);
}

async function* parseEventStream(response: Response): AsyncGenerator<AgentEvent> {
  if (!response.body) return;
  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";

  while (true) {
    const { value, done } = await reader.read();
    buffer = `${buffer}${decoder.decode(value, { stream: !done })}`.replace(/\r\n/g, "\n");
    let boundary = buffer.indexOf("\n\n");
    while (boundary >= 0) {
      const block = buffer.slice(0, boundary);
      buffer = buffer.slice(boundary + 2);
      const event = parseSseBlock(block);
      if (event) yield event;
      boundary = buffer.indexOf("\n\n");
    }
    if (done) break;
  }
  if (buffer.trim()) {
    const event = parseSseBlock(buffer);
    if (event) yield event;
  }
}

export const api = {
  async getHealth(): Promise<RuntimeStatus> {
    const payload = await request<unknown>("/health");
    return normalizeRuntimeStatus(payload);
  },

  async listSkills(): Promise<SkillCapability[]> {
    const payload = await request<unknown>("/skills");
    return unwrapList(payload, "skills")
      .map((value) => {
        const item = asRecord(value);
        return {
          name: String(item.name || ""),
          displayName: String(item.display_name || item.displayName || item.name || ""),
          shortDescription: String(item.short_description || item.shortDescription || ""),
          defaultPrompt: String(item.default_prompt || item.defaultPrompt || ""),
          plugin: typeof item.plugin === "string" ? item.plugin : null,
        };
      })
      .filter((skill) => (
        skill.name && skill.displayName && skill.shortDescription && skill.defaultPrompt
      ));
  },

  async listPlugins(): Promise<PluginSummary[]> {
    const payload = await request<unknown>("/plugins");
    return unwrapList(payload, "plugins")
      .map(normalizePlugin)
      .filter((plugin) => plugin.name);
  },

  async getPlugin(pluginName: string): Promise<PluginSummary> {
    const payload = await request<unknown>(`/plugins/${encodeURIComponent(pluginName)}`);
    const item = asRecord(payload);
    return normalizePlugin(item.plugin || item.item || payload);
  },

  async installPlugin(sourcePath: string): Promise<PluginSummary> {
    const payload = await request<unknown>("/plugins/install", {
      method: "POST",
      body: JSON.stringify({ source_path: sourcePath }),
    });
    const item = asRecord(payload);
    return normalizePlugin(item.plugin || item.item || payload);
  },

  async enablePlugin(pluginName: string): Promise<PluginSummary> {
    const payload = await request<unknown>(`/plugins/${encodeURIComponent(pluginName)}/enable`, {
      method: "POST",
      body: JSON.stringify({}),
    });
    const item = asRecord(payload);
    return normalizePlugin(item.plugin || item.item || payload);
  },

  async disablePlugin(pluginName: string): Promise<PluginSummary> {
    const payload = await request<unknown>(`/plugins/${encodeURIComponent(pluginName)}/disable`, {
      method: "POST",
      body: JSON.stringify({}),
    });
    const item = asRecord(payload);
    return normalizePlugin(item.plugin || item.item || payload);
  },

  async uninstallPlugin(pluginName: string): Promise<void> {
    await request<unknown>(`/plugins/${encodeURIComponent(pluginName)}`, { method: "DELETE" });
  },

  async listPluginMarketplaces(): Promise<PluginMarketplace[]> {
    const payload = await request<unknown>("/plugin-marketplaces");
    return unwrapList(payload, "marketplaces")
      .map(normalizePluginMarketplace)
      .filter((marketplace) => marketplace.name);
  },

  async listThreads(): Promise<AgentThread[]> {
    const payload = await request<unknown>("/threads");
    return unwrapList(payload, "threads").map(normalizeThread).filter((thread) => thread.id);
  },

  async createThread(title = "新任务", projectId?: string | null): Promise<AgentThread> {
    const payload = await request<unknown>("/threads", {
      method: "POST",
      body: JSON.stringify({ title, ...(projectId ? { project_id: projectId } : {}) }),
    });
    return normalizeThread(asRecord(payload).thread || payload);
  },

  async listProjects(): Promise<Project[]> {
    const payload = await request<unknown>("/projects");
    return unwrapList(payload, "projects").map(normalizeProject).filter((project) => project.id && !project.archived);
  },

  async openProject(rootPath: string): Promise<Project> {
    const payload = await request<unknown>("/projects/open", {
      method: "POST",
      body: JSON.stringify({ root_path: rootPath }),
    });
    const item = asRecord(payload);
    return normalizeProject(item.project || item.item || payload);
  },

  async getProject(projectId: string): Promise<Project> {
    const payload = await request<unknown>(`/projects/${encodeURIComponent(projectId)}`);
    const item = asRecord(payload);
    return normalizeProject(item.project || item.item || payload);
  },

  async updateProject(
    projectId: string,
    changes: { displayName?: string; archived?: boolean },
  ): Promise<Project> {
    const payload = await request<unknown>(`/projects/${encodeURIComponent(projectId)}`, {
      method: "PATCH",
      body: JSON.stringify({
        ...(changes.displayName !== undefined ? { display_name: changes.displayName } : {}),
        ...(changes.archived !== undefined ? { archived: changes.archived } : {}),
      }),
    });
    const item = asRecord(payload);
    return normalizeProject(item.project || item.item || payload);
  },

  async rescanProject(projectId: string): Promise<Project> {
    const payload = await request<unknown>(`/projects/${encodeURIComponent(projectId)}/rescan`, {
      method: "POST",
      body: JSON.stringify({}),
    });
    const item = asRecord(payload);
    return normalizeProject(item.project || item.item || payload);
  },

  async relocateProject(projectId: string, rootPath: string): Promise<Project> {
    const payload = await request<unknown>(`/projects/${encodeURIComponent(projectId)}/relocate`, {
      method: "POST",
      body: JSON.stringify({ root_path: rootPath }),
    });
    const item = asRecord(payload);
    return normalizeProject(item.project || item.item || payload);
  },

  async getProjectCatalog(projectId: string): Promise<ProjectCatalog> {
    const payload = await request<unknown>(`/projects/${encodeURIComponent(projectId)}/catalog`);
    return normalizeProjectCatalog(payload);
  },

  async getThread(threadId: string): Promise<AgentThread> {
    const payload = await request<unknown>(`/threads/${encodeURIComponent(threadId)}`);
    return normalizeThread(asRecord(payload).thread || payload);
  },

  async updateThread(threadId: string, changes: { title?: string; archived?: boolean }): Promise<AgentThread> {
    const payload = await request<unknown>(`/threads/${encodeURIComponent(threadId)}`, {
      method: "PATCH",
      body: JSON.stringify(changes),
    });
    return normalizeThread(asRecord(payload).thread || payload);
  },

  async deleteThread(threadId: string): Promise<void> {
    await request<unknown>(`/threads/${encodeURIComponent(threadId)}`, { method: "DELETE" });
  },

  async listMessages(threadId: string): Promise<AgentMessage[]> {
    const payload = await request<unknown>(`/threads/${encodeURIComponent(threadId)}/messages`);
    return unwrapList(payload, "messages").map(normalizeMessage).filter((message) => message.id);
  },

  async createMessage(
    threadId: string,
    content: string,
    attachments: AttachmentInput[] = [],
  ): Promise<AgentMessage> {
    const serializedAttachments = await serializeAttachments(attachments);
    const payload = await request<unknown>(`/threads/${encodeURIComponent(threadId)}/messages`, {
      method: "POST",
      body: JSON.stringify({
        role: "user",
        content,
        attachments: serializedAttachments,
      }),
    });
    return normalizeMessage(asRecord(payload).message || payload);
  },

  async createRun(threadId: string, input: CreateRunInput): Promise<AgentRun> {
    const serializedAttachments = await serializeAttachments(input.attachments || []);
    const payload = await request<unknown>(`/threads/${encodeURIComponent(threadId)}/runs`, {
      method: "POST",
      body: JSON.stringify({
        message_id: input.messageId,
        input: input.input,
        attachments: serializedAttachments,
      }),
    });
    return normalizeRun(asRecord(payload).run || payload);
  },

  async startRun(
    threadId: string,
    content: string,
    attachments: AttachmentInput[] = [],
  ): Promise<{ run: AgentRun; message?: AgentMessage }> {
    const serializedAttachments = await serializeAttachments(attachments);
    const payload = await request<unknown>(`/threads/${encodeURIComponent(threadId)}/runs`, {
      method: "POST",
      body: JSON.stringify({ input: content, attachments: serializedAttachments }),
    });
    const item = asRecord(payload);
    const inputMessage = asRecord(item.input_message);
    return {
      run: normalizeRun(item.run || payload),
      message: Object.keys(inputMessage).length ? normalizeMessage(inputMessage) : undefined,
    };
  },

  async startTurn(
    threadId: string,
    content: string,
    attachments: AttachmentInput[] = [],
  ): Promise<{
    turn: CanonicalTurn;
    run: CanonicalAttempt;
    inputMessage?: AgentMessage;
  }> {
    const serializedAttachments = await serializeAttachments(attachments);
    const payload = await request<unknown>(`/threads/${encodeURIComponent(threadId)}/turns`, {
      method: "POST",
      body: JSON.stringify({ input: content, attachments: serializedAttachments }),
    });
    const item = asRecord(payload);
    const turn = normalizeCanonicalTurn(item.turn);
    const run = normalizeCanonicalAttempt(item.run, turn?.id || "");
    if (!turn || !run) throw new Error("服务端返回的 Turn/Attempt 不完整");
    const inputMessage = asRecord(item.input_message);
    return {
      turn,
      run,
      inputMessage: Object.keys(inputMessage).length ? normalizeMessage(inputMessage) : undefined,
    };
  },

  async listRuns(threadId: string): Promise<AgentRun[]> {
    const payload = await request<unknown>(`/threads/${encodeURIComponent(threadId)}/runs`);
    return unwrapList(payload, "runs").map(normalizeRun).filter((run) => run.id);
  },

  async getTurn(turnId: string): Promise<CanonicalTurn> {
    const payload = await request<unknown>(`/turns/${encodeURIComponent(turnId)}`);
    const turn = normalizeCanonicalTurn(payload);
    if (!turn) throw new Error("服务端返回的 Turn 不完整");
    return turn;
  },

  async listTurns(threadId: string): Promise<CanonicalTurn[]> {
    const payload = await request<unknown>(`/threads/${encodeURIComponent(threadId)}/turns`);
    return unwrapList(payload, "turns")
      .map((value) => normalizeCanonicalTurn(value))
      .filter((turn): turn is CanonicalTurn => Boolean(turn));
  },

  async listTurnRuns(turnId: string): Promise<CanonicalAttempt[]> {
    const payload = await request<unknown>(`/turns/${encodeURIComponent(turnId)}/runs`);
    const turn = await this.getTurn(turnId);
    return unwrapList(payload, "runs")
      .map((value) => normalizeCanonicalAttempt(value, turn.id))
      .filter((run): run is CanonicalAttempt => Boolean(run));
  },

  async listTurnItems(turnId: string): Promise<CanonicalItem[]> {
    const payload = await request<unknown>(`/turns/${encodeURIComponent(turnId)}/items`);
    return unwrapList(payload, "items")
      .map((value) => normalizeCanonicalItem(value, { turnId }))
      .filter((item): item is CanonicalItem => Boolean(item));
  },

  async listRunItems(runId: string): Promise<CanonicalItem[]> {
    const payload = await request<unknown>(`/runs/${encodeURIComponent(runId)}/items`);
    return unwrapList(payload, "items")
      .map((value) => normalizeCanonicalItem(value, { runId }))
      .filter((item): item is CanonicalItem => Boolean(item));
  },

  async listCanonicalEvents(runId: string): Promise<CanonicalEvent[]> {
    const events: CanonicalEvent[] = [];
    let after = 0;
    const limit = 5_000;
    while (true) {
      const query = new URLSearchParams({
        after: String(after),
        limit: String(limit),
        canonical: "true",
      });
      const payload = await request<unknown>(`/runs/${encodeURIComponent(runId)}/events?${query}`);
      const page = unwrapList(payload, "events")
        .map((value) => normalizeCanonicalEvent(value))
        .filter((event): event is CanonicalEvent => Boolean(event));
      events.push(...page);
      if (page.length < limit) break;
      const nextAfter = Number(page.at(-1)?.id);
      if (!Number.isFinite(nextAfter) || nextAfter <= after) break;
      after = nextAfter;
    }
    return events;
  },

  async getRun(runId: string): Promise<AgentRun> {
    const payload = await request<unknown>(`/runs/${encodeURIComponent(runId)}`);
    return normalizeRun(asRecord(payload).run || payload);
  },

  async listToolIntents(runId: string, state?: string): Promise<ToolIntent[]> {
    const query = state ? `?state=${encodeURIComponent(state)}` : "";
    const payload = await request<unknown>(`/runs/${encodeURIComponent(runId)}/tool-intents${query}`);
    return unwrapList(payload, "items")
      .map((value, index) => normalizeToolIntent(value, index))
      .filter((intent) => intent.id);
  },

  async reconcileToolIntent(
    intentId: string,
    disposition: ToolReconciliationDisposition,
    options: { note?: string; receipt?: Record<string, unknown>; reference?: string } = {},
  ): Promise<ToolIntent> {
    const payload = await request<unknown>(`/tool-intents/${encodeURIComponent(intentId)}/reconcile`, {
      method: "POST",
      body: JSON.stringify({
        disposition,
        ...(options.note ? { note: options.note } : {}),
        ...(options.receipt ? { receipt: options.receipt } : {}),
        ...(options.reference ? { reference: options.reference } : {}),
      }),
    });
    const item = asRecord(payload);
    return normalizeToolIntent(item.intent || item.item || payload);
  },

  async listRunEvents(runId: string): Promise<AgentEvent[]> {
    const events: AgentEvent[] = [];
    let after = 0;
    const limit = 5_000;

    while (true) {
      const query = new URLSearchParams({ after: String(after), limit: String(limit) });
      const payload = await request<unknown>(`/runs/${encodeURIComponent(runId)}/events?${query}`);
      const page = unwrapList(payload, "events").map((event) => normalizeEvent(event));
      events.push(...page);
      if (page.length < limit) break;

      const nextAfter = Number(page.at(-1)?.id);
      if (!Number.isFinite(nextAfter) || nextAfter <= after) break;
      after = nextAfter;
    }

    return events;
  },

  async *runEvents(
    runId: string,
    signal?: AbortSignal,
    after?: string | number,
  ): AsyncGenerator<AgentEvent> {
    const apiBase = await getApiBase();
    const cursor = after === undefined || after === null ? "" : String(after);
    const query = new URLSearchParams({ stream: "true" });
    if (cursor && cursor !== "0") query.set("after", cursor);
    const url = `${apiBase}/runs/${encodeURIComponent(runId)}/events?${query}`;
    const response = await fetch(url, {
      headers: {
        Accept: "text/event-stream, application/json",
        ...(cursor && cursor !== "0" ? { "Last-Event-ID": cursor } : {}),
      },
      signal,
    });
    if (!response.ok) {
      const body = await response.text().catch(() => "");
      throw new ApiError(body || `无法订阅运行事件（${response.status}）`, response.status, body);
    }
    const contentType = response.headers.get("content-type") || "";
    if (contentType.includes("text/event-stream")) {
      yield* parseEventStream(response);
      return;
    }
    const payload = await response.json();
    for (const event of unwrapList(payload, "events")) yield normalizeEvent(event);
  },

  async cancelRun(runId: string): Promise<AgentRun> {
    const payload = await request<unknown>(`/runs/${encodeURIComponent(runId)}/cancel`, { method: "POST" });
    return normalizeRun(asRecord(payload).run || payload);
  },

  async retryRun(runId: string): Promise<AgentRun> {
    const payload = await request<unknown>(`/runs/${encodeURIComponent(runId)}/retry`, { method: "POST" });
    return normalizeRun(asRecord(payload).run || payload);
  },

  async approve(approvalId: string, remember = false): Promise<AgentRun | null> {
    const payload = await request<unknown>(`/approvals/${encodeURIComponent(approvalId)}/approve`, {
      method: "POST",
      body: JSON.stringify({ remember }),
    });
    const run = asRecord(payload).run;
    return Object.keys(asRecord(run)).length ? normalizeRun(run) : null;
  },

  async reject(approvalId: string): Promise<AgentRun | null> {
    const payload = await request<unknown>(`/approvals/${encodeURIComponent(approvalId)}/reject`, {
      method: "POST",
      body: JSON.stringify({}),
    });
    const run = asRecord(payload).run;
    return Object.keys(asRecord(run)).length ? normalizeRun(run) : null;
  },

  async downloadArtifact(artifact: Artifact): Promise<void> {
    if (!artifact.url) throw new Error("该产物没有可用的下载地址");
    const url = await resolveArtifactUrl(artifact.url);
    const response = await fetch(url, { headers: { Accept: "application/octet-stream" } });
    if (!response.ok) {
      throw await responseError(response, `无法下载产物（${response.status}）`);
    }

    const objectUrl = URL.createObjectURL(await response.blob());
    try {
      const link = document.createElement("a");
      link.href = objectUrl;
      link.download = artifact.title || "artifact";
      link.style.display = "none";
      document.body.append(link);
      link.click();
      link.remove();
    } finally {
      URL.revokeObjectURL(objectUrl);
    }
  },
};
