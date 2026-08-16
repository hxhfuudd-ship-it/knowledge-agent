export type ConnectionState = "connecting" | "online" | "offline";

export type AppView = "chat" | "plugins" | "project";

export type ProjectScanStatus =
  | "idle"
  | "scanning"
  | "ready"
  | "ready_with_warnings"
  | "stale"
  | "empty"
  | "missing"
  | "error"
  | (string & {});

export interface Project {
  id: string;
  displayName: string;
  folderName: string;
  rootPath: string;
  rootFingerprint?: string;
  archived: boolean;
  activeRevisionId?: string;
  scanStatus: ProjectScanStatus;
  lastError?: string;
  fileCount: number;
  tableCount: number;
  rowCount: number;
  warningCount: number;
  createdAt: string;
  updatedAt: string;
  lastOpenedAt?: string;
}

export interface ProjectRevision {
  id: string;
  projectId: string;
  status: "building" | "ready" | "ready_with_warnings" | "failed" | (string & {});
  sourceFingerprint?: string;
  catalogHash?: string;
  engine?: string;
  fileCount: number;
  tableCount: number;
  rowCount: number;
  warningCount: number;
  createdAt?: string;
  completedAt?: string;
  error?: string;
}

export interface ProjectCatalogColumn {
  name: string;
  sourceName: string;
  sqlName: string;
  type: string;
  nullCount?: number;
  nullRate?: number;
  approximateDistinctCount?: number;
  min?: string | number | boolean | null;
  max?: string | number | boolean | null;
}

export interface ProjectTablePreview {
  columns: string[];
  rows: unknown[][];
}

export interface ProjectCatalogTable {
  name: string;
  sourceName?: string;
  sourceFile?: string;
  rowCount: number;
  columnCount: number;
  profile: Record<string, unknown>;
  columns: ProjectCatalogColumn[];
  primaryKeyCandidates: string[];
  preview?: ProjectTablePreview;
}

export interface ProjectCatalogFile {
  relativePath: string;
  format: string;
  sizeBytes?: number;
  importStatus: "imported" | "ignored" | "warning" | "failed" | (string & {});
  tableName?: string;
  error?: string;
}

export interface ProjectRelationship {
  leftTable: string;
  leftColumn: string;
  rightTable: string;
  rightColumn: string;
  overlapRatio?: number;
  confidence?: number;
  inferred: boolean;
}

export interface ProjectCatalogWarning {
  relativePath?: string;
  code?: string;
  message: string;
}

export interface ProjectCatalog {
  project: Project;
  revision?: ProjectRevision;
  tables: ProjectCatalogTable[];
  files: ProjectCatalogFile[];
  relationships: ProjectRelationship[];
  warnings: ProjectCatalogWarning[];
}

export type PluginSourceKind =
  | "builtin"
  | "marketplace-git"
  | "marketplace-local"
  | "personal-git"
  | "personal-local"
  | "personal-zip"
  | string;

export interface PluginSkillSummary {
  name: string;
  displayName: string;
  description: string;
  shortDescription?: string;
  defaultPrompt?: string;
  allowedTools?: string[];
  plugin?: string | null;
}

export interface PluginIntegration {
  name: string;
  type: string;
  description?: string;
  status?: "available" | "requires_setup" | "unsupported" | string;
}

export interface PluginSummary {
  id: string;
  name: string;
  displayName: string;
  description: string;
  shortDescription?: string;
  developer?: string;
  category?: string;
  version: string;
  origin: string;
  sourceKind?: PluginSourceKind;
  source?: string;
  marketplace?: string;
  installed: boolean;
  enabled: boolean;
  builtIn: boolean;
  uninstallable: boolean;
  skillCount: number;
  skills?: PluginSkillSummary[];
  integrations?: PluginIntegration[];
}

export interface PluginMarketplace {
  name: string;
  displayName: string;
  description?: string;
  sourceKind: PluginSourceKind;
  source: string;
  enabled: boolean;
  lastRefreshedAt?: string;
  lastError?: string;
  pluginCount?: number;
}

export interface SkillCapability {
  name: string;
  displayName: string;
  shortDescription: string;
  defaultPrompt: string;
  plugin: string | null;
}

export type RunStatus =
  | "queued"
  | "running"
  | "waiting_approval"
  | "completed"
  | "failed"
  | "cancelled";

export type ToolCallStatus =
  | "queued"
  | "running"
  | "waiting_approval"
  | "completed"
  | "failed"
  | "cancelled";

export interface AgentThread {
  id: string;
  title: string;
  preview?: string;
  projectId?: string;
  createdAt: string;
  updatedAt: string;
  messageCount?: number;
  archived?: boolean;
  artifacts?: Artifact[];
}

export interface AgentMessage {
  id: string;
  threadId: string;
  role: "user" | "assistant" | "system";
  content: string;
  createdAt: string;
  runId?: string;
  runStatus?: RunStatus;
  skill?: string | null;
  toolCalls?: ToolCall[];
  sources?: Source[];
  artifacts?: Artifact[];
  trace?: Trace;
  streaming?: boolean;
  error?: string;
}

export interface ToolPolicy {
  riskLevel?: "low" | "medium" | "high" | string;
  requiresConfirmation?: boolean;
  approved?: boolean;
  readOnly?: boolean;
  destructive?: boolean;
  externalAccess?: boolean;
  allowedScopes?: string[];
  permissionEnforced?: boolean;
  permissionAllowed?: boolean;
  permissionReason?: string;
}

export type ToolIntentState = "intent" | "effect" | "settled" | "effect_unknown" | string;

export type ToolReconciliationDisposition =
  | "applied"
  | "not_applied"
  | "failed"
  | "cancelled"
  | "unknown";

export interface ToolIntent {
  id: string;
  runId: string;
  turnId?: string;
  itemId?: string;
  toolCallId: string;
  toolName: string;
  arguments?: Record<string, unknown>;
  argumentsHash?: string;
  capabilityHash?: string;
  idempotencyKey?: string;
  replayPolicy?: string;
  state: ToolIntentState;
  status?: string;
  effect?: Record<string, unknown>;
  settlement?: Record<string, unknown>;
  error?: string;
  needsReconciliation: boolean;
  createdAt?: string;
  updatedAt?: string;
  settledAt?: string;
}

export interface ToolCall {
  id: string;
  name: string;
  status: ToolCallStatus;
  input?: Record<string, unknown>;
  output?: string;
  durationMs?: number;
  startedAt?: string;
  completedAt?: string;
  success?: boolean;
  policy?: ToolPolicy;
}

export interface ApprovalRequest {
  id: string;
  runId: string;
  toolCallId?: string;
  toolName: string;
  reason: string;
  riskLevel: "low" | "medium" | "high" | string;
  status: "pending" | "approved" | "rejected";
  input?: Record<string, unknown>;
}

export interface Source {
  id: string;
  title: string;
  uri?: string;
  citation?: string;
  excerpt?: string;
  score?: number;
  chunkId?: string;
}

export interface Artifact {
  id: string;
  title: string;
  type: "chart" | "table" | "file" | "report" | "image" | string;
  url?: string;
  path?: string;
  mimeType?: string;
  size?: number;
  createdAt?: string;
  preview?: string;
  metadata?: Record<string, unknown>;
}

export interface TraceSpan {
  id: string;
  parentId?: string | null;
  type: "run" | "llm" | "tool" | "error" | string;
  name: string;
  status: string;
  durationMs: number;
  timestamp?: string;
  metadata?: Record<string, unknown>;
  error?: string;
}

export interface Trace {
  traceId: string;
  totalDurationMs: number;
  llmCalls: number;
  toolCalls: number;
  toolErrors: number;
  tokens: {
    input: number;
    output: number;
    total: number;
  };
  spans: TraceSpan[];
}

export interface RunStep {
  id: string;
  eventIds?: string[];
  label: string;
  detail?: string;
  status: "pending" | "running" | "completed" | "failed" | "waiting" | "cancelled";
  timestamp?: string;
}

export interface AgentRun {
  id: string;
  threadId: string;
  /** Durable trigger identity used to join a legacy Run to its canonical Turn. */
  triggerMessageId?: string;
  retryOfRunId?: string;
  /** Canonical v2 identity, optional while v1 payloads are in flight. */
  turnId?: string;
  attemptOrdinal?: number;
  resumeCount?: number;
  status: RunStatus;
  input?: string;
  createdAt: string;
  startedAt?: string;
  completedAt?: string;
  skill?: string | null;
  model?: string;
  steps: RunStep[];
  toolCalls: ToolCall[];
  /** Durable Tool intent/effect/settlement records that need operator review. */
  toolIntents?: ToolIntent[];
  sources: Source[];
  artifacts: Artifact[];
  trace?: Trace;
  approvals: ApprovalRequest[];
  /** @deprecated Prefer approvals. Kept for compatibility with older API payloads. */
  approval?: ApprovalRequest;
  error?: string;
}

export interface RuntimeStatus {
  agentName: string;
  model: string;
  provider?: string;
  status: "ready" | "busy" | "degraded" | "offline";
  tools?: number;
  skills?: number;
  agentReady?: boolean;
  dispatcherReady?: boolean;
  dispatcherStatus?: string;
  queuedRuns?: number;
  credentialEnv?: string;
  setupHint?: string;
}

export interface AttachmentInput {
  id: string;
  file: File;
  name: string;
  size: number;
}

export type AgentEventType =
  | "run.created"
  | "run.status"
  | "run.step"
  | "skill.selected"
  | "message.created"
  | "message.delta"
  | "message.completed"
  | "tool.started"
  | "tool.completed"
  | "tool.failed"
  | "tool.cancelled"
  | "approval.required"
  | "approval.resolved"
  | "source.added"
  | "artifact.created"
  | "trace.updated"
  | "run.completed"
  | "run.failed"
  | "run.cancelled"
  | "error"
  | string;

export interface AgentEvent {
  id?: string;
  type: AgentEventType;
  runId?: string;
  timestamp?: string;
  data: Record<string, unknown>;
}

export interface CreateRunInput {
  messageId?: string;
  input?: string;
  attachments?: AttachmentInput[];
}

export interface ComposerSubmit {
  content: string;
  attachments: AttachmentInput[];
}

/**
 * Canonical v2 execution model.  The existing Agent* types above remain the
 * v1 renderer contract while the UI migrates to durable Turn/Item replay.
 */
export type CanonicalTurnStatus =
  | "queued"
  | "in_progress"
  | "waiting_for_approval"
  | "completed"
  | "failed"
  | "cancelled";

export type CanonicalAttemptStatus =
  | CanonicalTurnStatus
  | "cancelling"
  | "interrupted";

export type CanonicalItemType =
  | "user_message"
  | "agent_message"
  | "tool_call"
  | "approval_request"
  | "source"
  | "artifact";

export type CanonicalItemStatus =
  | "queued"
  | "in_progress"
  | "pending"
  | "completed"
  | "failed"
  | "cancelled"
  | "approved"
  | "rejected"
  | "resolved"
  | "available"
  | "created"
  | (string & {});

export type CanonicalEventType =
  | "thread/started"
  | "thread/updated"
  | "turn/started"
  | "turn/updated"
  | "turn/completed"
  | "run/created"
  | "run/started"
  | "run/status"
  | "run/waitingForApproval"
  | "run/cancelling"
  | "run/interrupted"
  | "run/completed"
  | "run/failed"
  | "run/cancelled"
  | "capability/skillSelected"
  | "item/started"
  | "item/agentMessage/delta"
  | "item/completed"
  | "item/failed"
  | "approval/requested"
  | "approval/resolved"
  | "trace/updated"
  | "runtime/compatibilityEvent"
  | (string & {});

export interface CanonicalThread {
  id: string;
  title: string;
  createdAt: string;
  updatedAt: string;
  archived: boolean;
  preview?: string;
  messageCount?: number;
}

export interface CanonicalTurn {
  id: string;
  threadId: string;
  triggerMessageId?: string;
  status: CanonicalTurnStatus;
  createdAt: string;
  updatedAt: string;
  completedAt?: string;
}

export interface CanonicalAttempt {
  id: string;
  threadId: string;
  turnId: string;
  status: CanonicalAttemptStatus;
  attemptOrdinal: number;
  resumeCount?: number;
  legacyAttempt?: number;
  retryOfRunId?: string;
  createdAt: string;
  updatedAt?: string;
  startedAt?: string;
  completedAt?: string;
  error?: string;
}

export interface CanonicalItem {
  id: string;
  threadId: string;
  turnId: string;
  runId?: string;
  type: CanonicalItemType;
  externalId?: string;
  status: CanonicalItemStatus;
  payload: Record<string, unknown>;
  createdAt: string;
  updatedAt?: string;
}

export type CanonicalEventId = string | number;

export interface CanonicalEvent {
  id: CanonicalEventId;
  sequence: number;
  schemaVersion: number;
  type: CanonicalEventType;
  threadId?: string;
  turnId?: string;
  runId?: string;
  itemId?: string;
  createdAt: string;
  payload: Record<string, unknown>;
}

export interface CanonicalProjectedItem extends CanonicalItem {
  eventIds: CanonicalEventId[];
}

/** Raw v2 API collections may be arrays or `{ items: [...] }` envelopes. */
export interface CanonicalReplayEnvelope {
  thread?: unknown;
  turn: unknown;
  attempts?: unknown;
  runs?: unknown;
  items?: unknown;
  events?: unknown;
}

export interface CanonicalTurnProjection {
  thread?: CanonicalThread;
  turn: CanonicalTurn;
  attempts: CanonicalAttempt[];
  latestAttempt?: CanonicalAttempt;
  items: CanonicalProjectedItem[];
  events: CanonicalEvent[];
  turnItems: CanonicalProjectedItem[];
  turnEvents: CanonicalEvent[];
  itemsByAttempt: Record<string, CanonicalProjectedItem[]>;
  eventsByAttempt: Record<string, CanonicalEvent[]>;
  unassignedItems: CanonicalProjectedItem[];
  unassignedEvents: CanonicalEvent[];
}

// Short aliases mirror the protocol vocabulary for code that is already
// scoped to the canonical v2 layer. Existing AgentThread/AgentEvent names
// remain untouched for v1 compatibility.
export type Thread = CanonicalThread;
export type Turn = CanonicalTurn;
export type Attempt = CanonicalAttempt;
export type Item = CanonicalItem;
export type Event = CanonicalEvent;
