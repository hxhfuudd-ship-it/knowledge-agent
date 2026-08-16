import type {
  AgentEvent,
  AgentMessage,
  AgentRun,
  AgentThread,
  ApprovalRequest,
  Artifact,
  RunStatus,
  RunStep,
  Source,
  ToolCall,
  ToolCallStatus,
  ToolIntent,
  ToolPolicy,
  Trace,
  TraceSpan,
  PluginIntegration,
  PluginMarketplace,
  PluginSkillSummary,
  PluginSummary,
  Project,
  ProjectCatalog,
  ProjectCatalogColumn,
  ProjectCatalogFile,
  ProjectCatalogTable,
  ProjectCatalogWarning,
  ProjectRelationship,
  ProjectRevision,
} from "../types";

type JsonRecord = Record<string, unknown>;

export function asRecord(value: unknown): JsonRecord {
  return value && typeof value === "object" && !Array.isArray(value) ? (value as JsonRecord) : {};
}

function asString(value: unknown, fallback = "") {
  if (typeof value === "string") return value;
  if (typeof value === "number" || typeof value === "boolean") return String(value);
  return fallback;
}

function asNumber(value: unknown, fallback = 0) {
  const parsed = typeof value === "number" ? value : Number(value);
  return Number.isFinite(parsed) ? parsed : fallback;
}

function asBoolean(value: unknown, fallback = false) {
  if (typeof value === "boolean") return value;
  if (value === "true" || value === 1) return true;
  if (value === "false" || value === 0) return false;
  return fallback;
}

function asStringList(value: unknown) {
  return Array.isArray(value)
    ? value.map((entry) => asString(entry)).filter(Boolean)
    : [];
}

function asScalar(value: unknown): string | number | boolean | null | undefined {
  return value === null || typeof value === "string" || typeof value === "number" || typeof value === "boolean"
    ? value
    : undefined;
}

function first<T>(record: JsonRecord, ...keys: string[]): T | undefined {
  for (const key of keys) {
    if (record[key] !== undefined && record[key] !== null) return record[key] as T;
  }
  return undefined;
}

function toIso(value: unknown) {
  const text = asString(value);
  if (!text) return new Date().toISOString();
  const parsed = new Date(text);
  return Number.isNaN(parsed.getTime()) ? new Date().toISOString() : parsed.toISOString();
}

function normalizeRunStatus(value: unknown): RunStatus {
  switch (asString(value).toLowerCase()) {
    case "pending":
    case "created":
    case "queued":
      return "queued";
    case "in_progress":
    case "streaming":
    case "running":
      return "running";
    case "requires_action":
    case "waiting_for_approval":
    case "waiting_approval":
      return "waiting_approval";
    case "complete":
    case "completed":
    case "succeeded":
      return "completed";
    case "canceled":
    case "cancelled":
      return "cancelled";
    case "error":
    case "failed":
      return "failed";
    default:
      return "queued";
  }
}

function normalizeToolStatus(value: unknown, success?: boolean): ToolCallStatus {
  if (success === true) return "completed";
  if (success === false) return "failed";
  return normalizeRunStatus(value) as ToolCallStatus;
}

function normalizePolicy(value: unknown): ToolPolicy | undefined {
  const item = asRecord(value);
  if (!Object.keys(item).length) return undefined;
  const scopes = first<unknown[]>(item, "allowed_scopes", "allowedScopes");
  return {
    riskLevel: asString(first(item, "risk_level", "riskLevel"), "low"),
    requiresConfirmation: asBoolean(first(item, "requires_confirmation", "requiresConfirmation")),
    approved: asBoolean(item.approved),
    readOnly: asBoolean(first(item, "read_only", "readOnly")),
    destructive: asBoolean(item.destructive),
    externalAccess: asBoolean(first(item, "external_access", "externalAccess")),
    allowedScopes: Array.isArray(scopes) ? scopes.map((entry) => asString(entry)).filter(Boolean) : [],
    permissionEnforced: asBoolean(first(item, "permission_enforced", "permissionEnforced")),
    permissionAllowed: asBoolean(first(item, "permission_allowed", "permissionAllowed"), true),
    permissionReason: asString(first(item, "permission_reason", "permissionReason")),
  };
}

export function normalizeArtifact(value: unknown, index = 0): Artifact {
  const item = asRecord(value);
  const path = asString(first(item, "path", "file_path", "filePath"));
  const url = asString(first(item, "url", "download_url", "downloadUrl"));
  const type = asString(first(item, "type", "kind", "artifact_type", "artifactType"), "file");
  return {
    id: asString(first(item, "id", "artifact_id", "artifactId"), `artifact-${index}`),
    title: asString(first(item, "title", "name", "filename"), path.split("/").pop() || `产物 ${index + 1}`),
    type,
    url: url || undefined,
    path: path || undefined,
    mimeType: asString(first(item, "mime_type", "mimeType")) || undefined,
    size: asNumber(first(item, "size", "size_bytes", "sizeBytes")) || undefined,
    createdAt: asString(first(item, "created_at", "createdAt")) || undefined,
    preview: asString(first(item, "preview", "description", "summary")) || undefined,
    metadata: asRecord(item.metadata),
  };
}

export function normalizeSource(value: unknown, index = 0): Source {
  const item = asRecord(value);
  return {
    id: asString(first(item, "id", "source_id", "sourceId", "chunk_id", "chunkId"), `source-${index}`),
    title: asString(first(item, "title", "name", "source", "citation"), `来源 ${index + 1}`),
    uri: asString(first(item, "uri", "url", "path")) || undefined,
    citation: asString(item.citation) || undefined,
    excerpt: asString(first(item, "excerpt", "content", "text", "body")) || undefined,
    score: asNumber(first(item, "score", "relevance")) || undefined,
    chunkId: asString(first(item, "chunk_id", "chunkId")) || undefined,
  };
}

export function normalizeToolCall(value: unknown, index = 0): ToolCall {
  const item = asRecord(value);
  const successValue = first<boolean>(item, "success", "ok");
  const success = typeof successValue === "boolean" ? successValue : undefined;
  return {
    id: asString(first(item, "id", "tool_call_id", "toolCallId"), `tool-${index}`),
    name: asString(first(item, "name", "tool", "tool_name", "toolName"), "unknown_tool"),
    status: normalizeToolStatus(first(item, "status", "state"), success),
    input: asRecord(first(item, "input", "arguments", "args")),
    output: asString(first(item, "output", "result")) || undefined,
    durationMs: asNumber(first(item, "duration_ms", "durationMs")) || undefined,
    startedAt: asString(first(item, "started_at", "startedAt")) || undefined,
    completedAt: asString(first(item, "completed_at", "completedAt")) || undefined,
    success,
    policy: normalizePolicy(item.policy),
  };
}

export function normalizeToolIntent(value: unknown, index = 0): ToolIntent {
  const item = asRecord(value);
  const settlement = asRecord(first(item, "settlement"));
  const effect = asRecord(first(item, "effect"));
  const state = asString(first(item, "state", "status"), "intent");
  return {
    id: asString(first(item, "id", "intent_id", "intentId"), `intent-${index}`),
    runId: asString(first(item, "run_id", "runId")),
    turnId: asString(first(item, "turn_id", "turnId")) || undefined,
    itemId: asString(first(item, "item_id", "itemId")) || undefined,
    toolCallId: asString(first(item, "tool_call_id", "toolCallId")),
    toolName: asString(first(item, "tool_name", "toolName", "name"), "unknown_tool"),
    arguments: asRecord(first(item, "arguments", "input", "args")),
    argumentsHash: asString(first(item, "arguments_hash", "argumentsHash")) || undefined,
    capabilityHash: asString(first(item, "capability_hash", "capabilityHash")) || undefined,
    idempotencyKey: asString(first(item, "idempotency_key", "idempotencyKey")) || undefined,
    replayPolicy: asString(first(item, "replay_policy", "replayPolicy")) || undefined,
    state,
    status: asString(first(item, "status", "state")) || undefined,
    effect: Object.keys(effect).length ? effect : undefined,
    settlement: Object.keys(settlement).length ? settlement : undefined,
    error: asString(first(item, "error", "reason")) || undefined,
    needsReconciliation: asBoolean(
      first(item, "needs_reconciliation", "needsReconciliation"),
      state === "effect_unknown",
    ) || state === "effect_unknown",
    createdAt: asString(first(item, "created_at", "createdAt")) || undefined,
    updatedAt: asString(first(item, "updated_at", "updatedAt")) || undefined,
    settledAt: asString(first(item, "settled_at", "settledAt")) || undefined,
  };
}

export function normalizeApproval(value: unknown, runId = ""): ApprovalRequest | undefined {
  const item = asRecord(value);
  if (!Object.keys(item).length) return undefined;
  const status = asString(item.status, "pending").toLowerCase();
  return {
    id: asString(first(item, "id", "approval_id", "approvalId")),
    runId: asString(first(item, "run_id", "runId"), runId),
    toolCallId: asString(first(item, "tool_call_id", "toolCallId")) || undefined,
    toolName: asString(first(item, "tool_name", "toolName", "tool"), "受保护工具"),
    reason: asString(first(item, "reason", "message", "description"), "该操作需要你的确认后才能继续。"),
    riskLevel: asString(first(item, "risk_level", "riskLevel"), "high"),
    status: status === "approved" ? "approved" : status === "rejected" ? "rejected" : "pending",
    input: asRecord(first(item, "input", "arguments", "args")),
  };
}

export function normalizeTrace(value: unknown): Trace | undefined {
  const trace = asRecord(value);
  if (!Object.keys(trace).length) return undefined;
  const summary = asRecord(trace.summary);
  const tokenData = asRecord(first(summary, "tokens", "usage"));
  const spansValue = first<unknown[]>(trace, "spans", "events");
  const spans: TraceSpan[] = Array.isArray(spansValue)
    ? spansValue.map((entry, index) => {
        const span = asRecord(entry);
        return {
          id: asString(first(span, "span_id", "spanId", "id"), `span-${index}`),
          parentId: asString(first(span, "parent_id", "parentId")) || null,
          type: asString(span.type, "event"),
          name: asString(span.name, "event"),
          status: asString(span.status, "completed"),
          durationMs: asNumber(first(span, "duration_ms", "durationMs")),
          timestamp: asString(span.timestamp) || undefined,
          metadata: asRecord(span.metadata),
          error: asString(span.error) || undefined,
        };
      })
    : [];
  const input = asNumber(first(tokenData, "input", "input_tokens", "prompt_tokens"));
  const output = asNumber(first(tokenData, "output", "output_tokens", "completion_tokens"));
  return {
    traceId: asString(first(trace, "trace_id", "traceId", "id"), "trace-unavailable"),
    totalDurationMs: asNumber(first(summary, "total_duration_ms", "totalDurationMs", "duration_ms", "durationMs")),
    llmCalls: asNumber(first(summary, "llm_calls", "llmCalls")),
    toolCalls: asNumber(first(summary, "tool_calls", "toolCalls")),
    toolErrors: asNumber(first(summary, "tool_errors", "toolErrors")),
    tokens: {
      input,
      output,
      total: asNumber(first(tokenData, "total", "total_tokens"), input + output),
    },
    spans,
  };
}

export function normalizeThread(value: unknown): AgentThread {
  const item = asRecord(value);
  const artifactsValue = first<unknown[]>(item, "artifacts");
  return {
    id: asString(first(item, "id", "thread_id", "threadId")),
    title: asString(first(item, "title", "name"), "新任务"),
    preview: asString(first(item, "preview", "last_message", "lastMessage")) || undefined,
    projectId: asString(first(item, "project_id", "projectId")) || undefined,
    createdAt: toIso(first(item, "created_at", "createdAt")),
    updatedAt: toIso(first(item, "updated_at", "updatedAt", "created_at", "createdAt")),
    messageCount: asNumber(first(item, "message_count", "messageCount")) || undefined,
    archived: asBoolean(item.archived),
    artifacts: Array.isArray(artifactsValue)
      ? artifactsValue.map((entry, index) => normalizeArtifact(entry, index))
      : [],
  };
}

export function normalizeProject(value: unknown): Project {
  const item = asRecord(value);
  const revision = asRecord(first(item, "active_revision", "activeRevision", "revision"));
  const summary = asRecord(first(item, "summary", "catalog_summary", "catalogSummary"));
  return {
    id: asString(first(item, "id", "project_id", "projectId")),
    displayName: asString(first(item, "display_name", "displayName", "name"), "未命名项目"),
    folderName: asString(first(item, "folder_name", "folderName", "basename")),
    rootPath: asString(first(item, "root_path", "rootPath")),
    rootFingerprint: asString(first(item, "root_fingerprint", "rootFingerprint")) || undefined,
    archived: asBoolean(item.archived),
    activeRevisionId: asString(
      first(item, "active_revision_id", "activeRevisionId") ?? first(revision, "id", "revision_id", "revisionId"),
    ) || undefined,
    scanStatus: asString(first(item, "scan_status", "scanStatus", "status"), "idle") as Project["scanStatus"],
    lastError: asString(first(item, "last_error", "lastError", "error")) || undefined,
    fileCount: asNumber(
      first(item, "file_count", "fileCount") ?? first(revision, "file_count", "fileCount") ?? first(summary, "file_count", "fileCount"),
    ),
    tableCount: asNumber(
      first(item, "table_count", "tableCount") ?? first(revision, "table_count", "tableCount") ?? first(summary, "table_count", "tableCount"),
    ),
    rowCount: asNumber(
      first(item, "row_count", "rowCount") ?? first(revision, "row_count", "rowCount") ?? first(summary, "row_count", "rowCount"),
    ),
    warningCount: asNumber(
      first(item, "warning_count", "warningCount") ?? first(revision, "warning_count", "warningCount") ?? first(summary, "warning_count", "warningCount"),
    ),
    createdAt: toIso(first(item, "created_at", "createdAt")),
    updatedAt: toIso(first(item, "updated_at", "updatedAt", "created_at", "createdAt")),
    lastOpenedAt: asString(first(item, "last_opened_at", "lastOpenedAt")) || undefined,
  };
}

export function normalizeProjectRevision(value: unknown, projectId = ""): ProjectRevision | undefined {
  const item = asRecord(value);
  if (!Object.keys(item).length) return undefined;
  const summary = asRecord(item.summary);
  return {
    id: asString(first(item, "id", "revision_id", "revisionId")),
    projectId: asString(first(item, "project_id", "projectId"), projectId),
    status: asString(item.status, "building") as ProjectRevision["status"],
    sourceFingerprint: asString(first(item, "source_fingerprint", "sourceFingerprint")) || undefined,
    catalogHash: asString(first(item, "catalog_hash", "catalogHash")) || undefined,
    engine: asString(item.engine) || undefined,
    fileCount: asNumber(first(item, "file_count", "fileCount") ?? first(summary, "file_count", "fileCount")),
    tableCount: asNumber(first(item, "table_count", "tableCount") ?? first(summary, "table_count", "tableCount")),
    rowCount: asNumber(first(item, "row_count", "rowCount") ?? first(summary, "row_count", "rowCount")),
    warningCount: asNumber(first(item, "warning_count", "warningCount") ?? first(summary, "warning_count", "warningCount")),
    createdAt: asString(first(item, "created_at", "createdAt")) || undefined,
    completedAt: asString(first(item, "completed_at", "completedAt")) || undefined,
    error: asString(item.error) || undefined,
  };
}

function normalizeProjectColumn(value: unknown, index: number): ProjectCatalogColumn {
  const item = asRecord(value);
  const profile = asRecord(item.profile);
  const sourceName = asString(first(item, "source_name", "sourceName", "name"), `column_${index + 1}`);
  const sqlName = asString(first(item, "sql_name", "sqlName", "name"), sourceName);
  const nullCount = first(item, "null_count", "nullCount") ?? first(profile, "null_count", "nullCount");
  const nullRate = first(item, "null_rate", "nullRate") ?? first(profile, "null_rate", "nullRate");
  const distinctCount = first(
    item,
    "approx_distinct_count",
    "approxDistinctCount",
    "approximate_distinct_count",
    "approximateDistinctCount",
  ) ?? first(
    profile,
    "approx_distinct_count",
    "approxDistinctCount",
    "approximate_distinct_count",
    "approximateDistinctCount",
  );
  return {
    name: asString(item.name, sqlName),
    sourceName,
    sqlName,
    type: asString(first(item, "type", "data_type", "dataType"), "unknown"),
    nullCount: nullCount === undefined ? undefined : asNumber(nullCount),
    nullRate: nullRate === undefined ? undefined : asNumber(nullRate),
    approximateDistinctCount: distinctCount === undefined ? undefined : asNumber(distinctCount),
    min: asScalar(item.min) ?? asScalar(profile.min),
    max: asScalar(item.max) ?? asScalar(profile.max),
  };
}

function normalizeProjectTable(value: unknown, index: number): ProjectCatalogTable {
  const item = asRecord(value);
  const profile = asRecord(item.profile);
  const columnsValue = first<unknown[]>(item, "columns") ?? first<unknown[]>(profile, "columns");
  const preview = asRecord(first(item, "preview") ?? first(profile, "preview"));
  const previewColumns = first<unknown[]>(preview, "columns");
  const previewRows = first<unknown[]>(preview, "rows");
  const primaryKeys = first<unknown[]>(item, "primary_key_candidates", "primaryKeyCandidates") ??
    first<unknown[]>(profile, "primary_key_candidates", "primaryKeyCandidates");
  return {
    name: asString(first(item, "name", "table_name", "tableName"), `table_${index + 1}`),
    sourceName: asString(first(item, "source_name", "sourceName")) || undefined,
    sourceFile: asString(first(item, "source_file", "sourceFile", "relative_path", "relativePath")) || undefined,
    rowCount: asNumber(first(item, "row_count", "rowCount") ?? first(profile, "row_count", "rowCount")),
    columnCount: asNumber(
      first(item, "column_count", "columnCount") ?? first(profile, "column_count", "columnCount"),
      Array.isArray(columnsValue) ? columnsValue.length : 0,
    ),
    profile,
    columns: Array.isArray(columnsValue)
      ? columnsValue.map((entry, columnIndex) => normalizeProjectColumn(entry, columnIndex))
      : [],
    primaryKeyCandidates: Array.isArray(primaryKeys)
      ? primaryKeys.map((entry) => asString(entry)).filter(Boolean)
      : [],
    preview: Array.isArray(previewRows)
      ? {
          columns: Array.isArray(previewColumns) ? previewColumns.map((entry) => asString(entry)) : [],
          rows: previewRows.map((row) => Array.isArray(row) ? row : [row]),
        }
      : undefined,
  };
}

function normalizeProjectFile(value: unknown): ProjectCatalogFile {
  const item = asRecord(value);
  return {
    relativePath: asString(first(item, "relative_path", "relativePath", "path", "source_name", "sourceName")),
    format: asString(first(item, "format", "type"), "unknown"),
    sizeBytes: first(item, "size_bytes", "sizeBytes") === undefined
      ? undefined
      : asNumber(first(item, "size_bytes", "sizeBytes")),
    importStatus: asString(first(item, "import_status", "importStatus", "status"), "ignored") as ProjectCatalogFile["importStatus"],
    tableName: asString(first(item, "table_name", "tableName")) || undefined,
    error: asString(item.error) || undefined,
  };
}

function normalizeProjectRelationship(value: unknown): ProjectRelationship {
  const item = asRecord(value);
  const left = asRecord(item.left);
  const right = asRecord(item.right);
  return {
    leftTable: asString(first(item, "left_table", "leftTable") ?? first(left, "table", "table_name", "tableName")),
    leftColumn: asString(first(item, "left_column", "leftColumn") ?? first(left, "column", "column_name", "columnName")),
    rightTable: asString(first(item, "right_table", "rightTable") ?? first(right, "table", "table_name", "tableName")),
    rightColumn: asString(first(item, "right_column", "rightColumn") ?? first(right, "column", "column_name", "columnName")),
    overlapRatio: first(item, "overlap_ratio", "overlapRatio") === undefined
      ? undefined
      : asNumber(first(item, "overlap_ratio", "overlapRatio")),
    confidence: item.confidence === undefined ? undefined : asNumber(item.confidence),
    inferred: asBoolean(item.inferred, true),
  };
}

function normalizeProjectWarning(value: unknown): ProjectCatalogWarning {
  const item = asRecord(value);
  if (!Object.keys(item).length) return { message: asString(value) };
  return {
    relativePath: asString(first(item, "relative_path", "relativePath")) || undefined,
    code: asString(item.code) || undefined,
    message: asString(first(item, "message", "error", "detail"), "数据文件处理警告"),
  };
}

export function normalizeProjectCatalog(value: unknown, fallbackProject?: Project): ProjectCatalog {
  const item = asRecord(value);
  const catalog = asRecord(first(item, "catalog", "data"));
  const source = Object.keys(catalog).length ? { ...catalog, ...item } : item;
  const projectValue = asRecord(source.project);
  const project = Object.keys(projectValue).length ? normalizeProject(projectValue) : fallbackProject || normalizeProject({});
  const revision = normalizeProjectRevision(source.revision, project.id);
  const tablesValue = first<unknown[]>(source, "tables") ?? first<unknown[]>(catalog, "tables");
  const filesValue = first<unknown[]>(source, "files") ?? first<unknown[]>(catalog, "files");
  const relationshipsValue = first<unknown[]>(source, "relationships") ?? first<unknown[]>(catalog, "relationships");
  const warningsValue = first<unknown[]>(source, "warnings") ?? first<unknown[]>(catalog, "warnings");
  return {
    project,
    revision,
    tables: Array.isArray(tablesValue)
      ? tablesValue.map((entry, index) => normalizeProjectTable(entry, index))
      : [],
    files: Array.isArray(filesValue) ? filesValue.map(normalizeProjectFile) : [],
    relationships: Array.isArray(relationshipsValue)
      ? relationshipsValue.map(normalizeProjectRelationship)
      : [],
    warnings: Array.isArray(warningsValue) ? warningsValue.map(normalizeProjectWarning) : [],
  };
}

export function normalizePluginSkill(value: unknown, index = 0): PluginSkillSummary {
  const item = asRecord(value);
  const name = asString(first(item, "name", "skill_name", "skillName"), `skill-${index + 1}`);
  const description = asString(first(item, "description", "short_description", "shortDescription"), name);
  return {
    name,
    displayName: asString(first(item, "display_name", "displayName", "title"), name),
    description,
    shortDescription: asString(first(item, "short_description", "shortDescription")) || undefined,
    defaultPrompt: asString(first(item, "default_prompt", "defaultPrompt")) || undefined,
    allowedTools: asStringList(first(item, "allowed_tools", "allowedTools")),
    plugin: asString(item.plugin) || null,
  };
}

function normalizePluginIntegration(value: unknown, index = 0): PluginIntegration {
  const item = asRecord(value);
  const type = asString(first(item, "type", "kind"), "integration");
  return {
    name: asString(first(item, "name", "display_name", "displayName"), `${type}-${index + 1}`),
    type,
    description: asString(first(item, "description", "summary")) || undefined,
    status: asString(item.status) || undefined,
  };
}

export function normalizePlugin(value: unknown): PluginSummary {
  const item = asRecord(value);
  const name = asString(first(item, "name", "plugin_name", "pluginName"));
  const origin = asString(first(item, "origin", "source", "source_kind", "sourceKind"), "personal");
  const builtIn = asBoolean(first(item, "built_in", "builtIn"), origin === "bundled" || origin === "builtin");
  const installedValue = first(item, "installed", "is_installed", "isInstalled");
  const installed = typeof installedValue === "undefined"
    ? builtIn || !origin.toLowerCase().includes("marketplace")
    : asBoolean(installedValue);
  const skillsValue = first<unknown[]>(item, "skills", "skill_catalog", "skillCatalog");
  const skills = Array.isArray(skillsValue)
    ? skillsValue.map((entry, index) => normalizePluginSkill(entry, index))
    : undefined;
  const integrationsValue = first<unknown[]>(item, "integrations", "connectors", "apps");
  const integrations = Array.isArray(integrationsValue)
    ? integrationsValue.map((entry, index) => normalizePluginIntegration(entry, index))
    : undefined;
  const marketplace = asString(first(item, "marketplace", "marketplace_name", "marketplaceName")) || undefined;
  const sourceKind = asString(first(item, "source_kind", "sourceKind")) ||
    (builtIn ? "builtin" : origin === "user" ? "personal-local" : undefined);
  return {
    id: asString(first(item, "id", "plugin_id", "pluginId"), `${name}@${marketplace || origin || "personal"}`),
    name,
    displayName: asString(first(item, "display_name", "displayName", "title"), name || "未命名插件"),
    description: asString(first(item, "description", "long_description", "longDescription"), name),
    shortDescription: asString(first(item, "short_description", "shortDescription", "summary")) || undefined,
    developer: asString(first(item, "developer", "author", "publisher")) || undefined,
    category: asString(first(item, "category", "group")) || undefined,
    version: asString(first(item, "version", "plugin_version", "pluginVersion"), "未声明"),
    origin,
    sourceKind,
    source: asString(first(item, "source_value", "sourceValue", "source_url", "sourceUrl")) || undefined,
    marketplace,
    installed,
    enabled: asBoolean(first(item, "enabled", "active"), installed && builtIn),
    builtIn,
    uninstallable: asBoolean(first(item, "uninstallable", "can_uninstall", "canUninstall"), installed && !builtIn),
    skillCount: Number(first(item, "skill_count", "skillCount")) || skills?.length || 0,
    skills,
    integrations,
  };
}

export function normalizePluginMarketplace(value: unknown): PluginMarketplace {
  const item = asRecord(value);
  const sourceKind = asString(first(item, "source_kind", "sourceKind"), "marketplace-git");
  return {
    name: asString(first(item, "name", "id", "marketplace_name", "marketplaceName")),
    displayName: asString(first(item, "display_name", "displayName", "title", "name"), "未命名 Marketplace"),
    description: asString(first(item, "description", "summary")) || undefined,
    sourceKind,
    source: asString(first(item, "source_value", "sourceValue", "source_url", "sourceUrl", "source")),
    enabled: asBoolean(first(item, "enabled", "active"), true),
    lastRefreshedAt: asString(first(item, "last_refreshed_at", "lastRefreshedAt")) || undefined,
    lastError: asString(first(item, "last_error", "lastError")) || undefined,
    pluginCount: Number(first(item, "plugin_count", "pluginCount")) || undefined,
  };
}

export function normalizeMessage(value: unknown): AgentMessage {
  const item = asRecord(value);
  const roleValue = asString(item.role, "assistant");
  const toolCallsValue = first<unknown[]>(item, "tool_calls", "toolCalls");
  const sourcesValue = first<unknown[]>(item, "sources", "citations");
  const artifactsValue = first<unknown[]>(item, "artifacts");
  return {
    id: asString(first(item, "id", "message_id", "messageId")),
    threadId: asString(first(item, "thread_id", "threadId")),
    role: roleValue === "user" || roleValue === "system" ? roleValue : "assistant",
    content: asString(first(item, "content", "text", "response")),
    createdAt: toIso(first(item, "created_at", "createdAt")),
    runId: asString(first(item, "run_id", "runId")) || undefined,
    runStatus: first(item, "run_status", "runStatus") !== undefined
      ? normalizeRunStatus(first(item, "run_status", "runStatus"))
      : undefined,
    skill: asString(item.skill) || null,
    toolCalls: Array.isArray(toolCallsValue)
      ? toolCallsValue.map((entry, index) => normalizeToolCall(entry, index))
      : [],
    sources: Array.isArray(sourcesValue)
      ? sourcesValue.map((entry, index) => normalizeSource(entry, index))
      : [],
    artifacts: Array.isArray(artifactsValue)
      ? artifactsValue.map((entry, index) => normalizeArtifact(entry, index))
      : [],
    trace: normalizeTrace(item.trace),
    error: asString(item.error) || undefined,
  };
}

function normalizeStep(value: unknown, index = 0): RunStep {
  const item = asRecord(value);
  const rawStatus = asString(item.status, "pending");
  const status: RunStep["status"] =
    rawStatus === "completed" || rawStatus === "failed" || rawStatus === "running" || rawStatus === "waiting" || rawStatus === "cancelled"
      ? rawStatus
      : "pending";
  return {
    id: asString(first(item, "id", "step_id", "stepId"), `step-${index}`),
    label: asString(first(item, "label", "name", "title", "type"), `步骤 ${index + 1}`),
    detail: asString(first(item, "detail", "description", "message")) || undefined,
    status,
    timestamp: asString(item.timestamp) || undefined,
  };
}

export function normalizeRun(value: unknown): AgentRun {
  const item = asRecord(value);
  const toolCallsValue = first<unknown[]>(item, "tool_calls", "toolCalls");
  const sourcesValue = first<unknown[]>(item, "sources", "citations");
  const artifactsValue = first<unknown[]>(item, "artifacts");
  const stepsValue = first<unknown[]>(item, "steps", "timeline");
  const approvalsValue = first<unknown[]>(item, "approvals");
  const toolIntentsValue = first<unknown[]>(item, "tool_intents", "toolIntents");
  const id = asString(first(item, "id", "run_id", "runId"));
  const legacyApproval = normalizeApproval(first(item, "approval", "pending_approval", "pendingApproval"), id);
  const approvals = Array.isArray(approvalsValue)
    ? approvalsValue
        .map((entry) => normalizeApproval(entry, id))
        .filter((entry): entry is ApprovalRequest => Boolean(entry?.id))
    : legacyApproval
      ? [legacyApproval]
      : [];
  return {
    id,
    threadId: asString(first(item, "thread_id", "threadId")),
    triggerMessageId: asString(first(item, "trigger_message_id", "triggerMessageId")) || undefined,
    retryOfRunId: asString(first(item, "retry_of_run_id", "retryOfRunId")) || undefined,
    turnId: asString(first(item, "turn_id", "turnId")) || undefined,
    attemptOrdinal: Number.isFinite(Number(first(item, "attempt_ordinal", "attemptOrdinal")))
      ? Number(first(item, "attempt_ordinal", "attemptOrdinal"))
      : undefined,
    resumeCount: Number.isFinite(Number(first(item, "resume_count", "resumeCount")))
      ? Number(first(item, "resume_count", "resumeCount"))
      : undefined,
    status: normalizeRunStatus(item.status),
    input: asString(first(item, "input", "prompt")) || undefined,
    createdAt: toIso(first(item, "created_at", "createdAt")),
    startedAt: asString(first(item, "started_at", "startedAt")) || undefined,
    completedAt: asString(first(item, "completed_at", "completedAt")) || undefined,
    skill: asString(item.skill) || null,
    model: asString(item.model) || undefined,
    steps: Array.isArray(stepsValue) ? stepsValue.map((entry, index) => normalizeStep(entry, index)) : [],
    toolCalls: Array.isArray(toolCallsValue)
      ? toolCallsValue.map((entry, index) => normalizeToolCall(entry, index))
      : [],
    toolIntents: Array.isArray(toolIntentsValue)
      ? toolIntentsValue.map((entry, index) => normalizeToolIntent(entry, index))
      : [],
    sources: Array.isArray(sourcesValue)
      ? sourcesValue.map((entry, index) => normalizeSource(entry, index))
      : [],
    artifacts: Array.isArray(artifactsValue)
      ? artifactsValue.map((entry, index) => normalizeArtifact(entry, index))
      : [],
    trace: normalizeTrace(item.trace),
    approvals,
    approval: approvals.find((approval) => approval.status === "pending"),
    error: asString(first(item, "error", "last_error", "lastError")) || undefined,
  };
}

export function unwrapList(value: unknown, ...keys: string[]) {
  if (Array.isArray(value)) return value;
  const record = asRecord(value);
  for (const key of [...keys, "data", "items", "results"]) {
    const candidate = record[key];
    if (Array.isArray(candidate)) return candidate;
  }
  return [];
}

function canonicalEventType(value: string): string {
  const type = value.toLowerCase();
  const mappings: Array<[string, string]> = [
    ["requires_action", "approval.required"],
    ["approval_required", "approval.required"],
    ["message_delta", "message.delta"],
    ["message.completed", "message.completed"],
    ["message_completed", "message.completed"],
    ["tool_call.started", "tool.started"],
    ["tool.started", "tool.started"],
    ["tool_call.completed", "tool.completed"],
    ["tool.completed", "tool.completed"],
    ["tool_call.failed", "tool.failed"],
    ["tool.failed", "tool.failed"],
    ["tool_call.cancelled", "tool.cancelled"],
    ["tool.cancelled", "tool.cancelled"],
    ["source", "source.added"],
    ["artifact", "artifact.created"],
    ["run.completed", "run.completed"],
    ["run_complete", "run.completed"],
    ["run.failed", "run.failed"],
    ["run.cancel", "run.cancelled"],
  ];
  for (const [needle, replacement] of mappings) {
    if (type.includes(needle)) return replacement;
  }
  if (type.endsWith(".delta") && type.includes("message")) return "message.delta";
  return value || "event";
}

export function normalizeEvent(value: unknown, explicitType?: string, explicitId?: string): AgentEvent {
  const item = asRecord(value);
  const nestedData = asRecord(item.data);
  const data = Object.keys(nestedData).length ? nestedData : item;
  const rawType = explicitType || asString(first(item, "type", "event", "event_type", "eventType"), "event");
  return {
    id: explicitId || asString(first(item, "id", "event_id", "eventId")) || undefined,
    type: canonicalEventType(rawType),
    runId: asString(first(item, "run_id", "runId", "run")) || undefined,
    timestamp: asString(first(item, "timestamp", "created_at", "createdAt")) || undefined,
    data,
  };
}
