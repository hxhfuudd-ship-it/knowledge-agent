import { asRecord, normalizeApproval, normalizeArtifact, normalizeSource } from "./api/normalizers";
import type { AgentEvent, RunStep } from "./types";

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

function runStepStatus(value: unknown): RunStep["status"] {
  const status = scalarText(value).toLowerCase();
  if (
    status === "pending" ||
    status === "running" ||
    status === "completed" ||
    status === "failed" ||
    status === "waiting" ||
    status === "cancelled"
  ) {
    return status;
  }
  if (status === "canceled") return "cancelled";
  return "running";
}

function isDefaultAgentIdentityStep(step: Record<string, unknown>) {
  const label = scalarText(getValue(step, "label", "name", "title")).trim();
  const agent = scalarText(getValue(step, "agent", "agent_name", "agentName")).trim();
  const normalizedLabel = label.replace(/^agent:\s*/i, "").trim();
  return ["knowledge agent", "veyrin"].includes(normalizedLabel.toLowerCase()) ||
    ["knowledge agent", "veyrin"].includes(agent.toLowerCase());
}

function agentChangeLabel(step: Record<string, unknown>) {
  const label = scalarText(getValue(step, "label", "name", "title")).trim();
  const agent = scalarText(getValue(step, "agent", "agent_name", "agentName")).trim();
  const target = agent || label.replace(/^agent:\s*/i, "").trim();
  return target ? `切换 Agent: ${target}` : "切换 Agent";
}

function eventIdentity(event: AgentEvent, index: number) {
  return event.id === undefined ? `local:${index + 1}` : String(event.id);
}

function stepMarker(kind: string, key?: string) {
  return `::${kind}${key ? `:${encodeURIComponent(key)}` : ""}`;
}

function stepId(eventId: string, marker: string) {
  return `event:${encodeURIComponent(eventId)}${marker}`;
}

function appendEventId(step: RunStep, eventId: string) {
  const eventIds = step.eventIds || [];
  return eventIds.includes(eventId) ? eventIds : [...eventIds, eventId];
}

function upsertProjectedStep(
  steps: RunStep[],
  eventId: string,
  marker: string,
  incoming: Omit<RunStep, "id" | "eventIds">,
) {
  const index = steps.findIndex((step) => step.id.endsWith(marker));
  if (index < 0) {
    return [...steps, { ...incoming, id: stepId(eventId, marker), eventIds: [eventId] }];
  }
  const current = steps[index];
  const preserveTerminalStatus =
    (current.status === "completed" || current.status === "failed" || current.status === "cancelled") &&
    (incoming.status === "pending" || incoming.status === "running" || incoming.status === "waiting");
  const next = [...steps];
  next[index] = {
    ...current,
    ...incoming,
    id: current.id,
    status: preserveTerminalStatus ? current.status : incoming.status,
    detail: incoming.detail || current.detail,
    timestamp: incoming.timestamp || current.timestamp,
    eventIds: appendEventId(current, eventId),
  };
  return next;
}

function projectSkill(steps: RunStep[], skill: string, eventId: string, timestamp?: string) {
  return upsertProjectedStep(steps, eventId, stepMarker("skill", skill), {
    label: `使用 Skill: ${skill}`,
    status: "completed",
    detail: `已匹配并加载 ${skill}`,
    timestamp,
  });
}

function settleActiveSteps(
  steps: RunStep[],
  eventId: string,
  status: "completed" | "cancelled",
  detail?: string,
) {
  return steps.map((step) =>
    step.status === "running" || step.status === "waiting"
      ? {
          ...step,
          status,
          detail: detail || step.detail,
          eventIds: appendEventId(step, eventId),
        }
      : step,
  );
}

function failLastActiveStep(steps: RunStep[], eventId: string, detail?: string) {
  const next = [...steps];
  for (let index = next.length - 1; index >= 0; index -= 1) {
    const step = next[index];
    if (step.status !== "running" && step.status !== "waiting") continue;
    next[index] = {
      ...step,
      status: "failed",
      detail: detail || step.detail,
      eventIds: appendEventId(step, eventId),
    };
    break;
  }
  return next;
}

function projectToolEvent(steps: RunStep[], event: AgentEvent, eventId: string, payload: Record<string, unknown>) {
  const tool = nestedEventObject(payload, "tool_call", "toolCall");
  const explicitId = scalarText(getValue(tool, "id", "tool_call_id", "toolCallId"));
  const name = scalarText(getValue(tool, "name", "tool", "tool_name", "toolName")) || "unknown_tool";
  const status: RunStep["status"] = event.type === "tool.started"
    ? "running"
    : event.type === "tool.failed"
      ? "failed"
      : event.type === "tool.cancelled"
        ? "cancelled"
        : "completed";

  let marker = explicitId ? stepMarker("tool", `id:${explicitId}`) : "";
  if (!marker && event.type !== "tool.started") {
    const existing = [...steps].reverse().find(
      (step) => step.id.includes("::tool:") && step.label === name && step.status === "running",
    ) || [...steps].reverse().find((step) => step.id.includes("::tool:") && step.label === name)
      || [...steps].reverse().find((step) => step.id.includes("::tool:") && step.label === "unknown_tool");
    if (existing) marker = existing.id.slice(existing.id.indexOf("::tool:"));
  }
  if (!marker) marker = stepMarker("tool", `name:${name}:${eventId}`);

  const error = scalarText(getValue(tool, "error", "message", "detail"));
  const detail = status === "running"
    ? `正在调用 ${name}`
    : status === "failed"
      ? error || `${name} 执行失败`
      : status === "cancelled"
        ? `${name} 已取消`
        : `${name} 执行完成`;
  return upsertProjectedStep(steps, eventId, marker, {
    label: name,
    status,
    detail,
    timestamp: event.timestamp,
  });
}

function projectPermissionEvent(
  steps: RunStep[],
  event: AgentEvent,
  eventId: string,
  payload: Record<string, unknown>,
) {
  if (event.type === "approval.required") {
    const approval = normalizeApproval(getValue(payload, "approval", "request") || payload);
    if (!approval) return steps;
    const key = approval.id || eventId;
    return upsertProjectedStep(steps, eventId, stepMarker("permission", key), {
      label: `确认 ${approval.toolName}`,
      status: "waiting",
      detail: approval.reason || `等待确认 ${approval.toolName}`,
      timestamp: event.timestamp,
    });
  }

  const approvalId = scalarText(getValue(payload, "approval_id", "approvalId", "id"));
  let marker = approvalId ? stepMarker("permission", approvalId) : "";
  if (!marker || !steps.some((step) => step.id.endsWith(marker))) {
    const waiting = [...steps].reverse().find(
      (step) => step.id.includes("::permission:") && step.status === "waiting",
    );
    if (waiting) marker = waiting.id.slice(waiting.id.indexOf("::permission:"));
  }
  if (!marker) marker = stepMarker("permission", approvalId || eventId);
  const decision = scalarText(getValue(payload, "status", "decision")).toLowerCase();
  const toolName = scalarText(getValue(payload, "tool_name", "toolName", "tool")) || "受保护工具";
  return upsertProjectedStep(steps, eventId, marker, {
    label: `确认 ${toolName}`,
    status: "completed",
    detail: decision === "rejected" ? "已拒绝" : "已批准",
    timestamp: event.timestamp,
  });
}

function sourceKey(source: ReturnType<typeof normalizeSource>, payload: Record<string, unknown>) {
  const explicitId = scalarText(getValue(payload, "id", "source_id", "sourceId", "chunk_id", "chunkId"));
  if (explicitId) return `id:${explicitId}`;
  if (source.citation) return `citation:${source.citation}`;
  if (source.uri) return `uri:${source.uri}`;
  if (source.chunkId) return `chunk:${source.chunkId}`;
  return `source:${source.title}:${source.excerpt || ""}`;
}

function artifactKey(artifact: ReturnType<typeof normalizeArtifact>, payload: Record<string, unknown>) {
  const explicitId = scalarText(getValue(payload, "id", "artifact_id", "artifactId"));
  if (explicitId) return `id:${explicitId}`;
  if (artifact.path) return `path:${artifact.path}`;
  if (artifact.url) return `url:${artifact.url}`;
  return `artifact:${artifact.type}:${artifact.title}`;
}

export function projectRunEvent(steps: RunStep[], event: AgentEvent, index: number) {
  const payload = eventPayload(event);
  const eventId = eventIdentity(event, index);

  if (event.type === "skill.selected") {
    const skill = eventSkillName(payload) || scalarText(getValue(payload, "name"));
    return skill ? projectSkill(steps, skill, eventId, event.timestamp) : steps;
  }

  if (event.type === "run.step") {
    const rawStep = nestedEventObject(payload, "step", "data");
    if (isDefaultAgentIdentityStep(rawStep)) return steps;
    const rawId = scalarText(getValue(rawStep, "id", "step_id", "stepId"));
    const rawLabel = scalarText(getValue(rawStep, "label", "name", "title")) || "执行步骤";
    const isAgentChange = rawId.toLowerCase() === "agent" || /^agent:\s*/i.test(rawLabel) || Boolean(rawStep.agent);
    return upsertProjectedStep(steps, eventId, stepMarker("run-step", rawId || eventId), {
      label: isAgentChange ? agentChangeLabel(rawStep) : rawLabel,
      detail: scalarText(getValue(rawStep, "detail", "description", "message")) || undefined,
      status: runStepStatus(getValue(rawStep, "status", "state")),
      timestamp: event.timestamp,
    });
  }

  if (
    event.type === "tool.started" ||
    event.type === "tool.completed" ||
    event.type === "tool.failed" ||
    event.type === "tool.cancelled"
  ) {
    return projectToolEvent(steps, event, eventId, payload);
  }

  if (event.type === "approval.required" || event.type === "approval.resolved") {
    return projectPermissionEvent(steps, event, eventId, payload);
  }

  if (event.type === "source.added") {
    const sourcePayload = nestedEventObject(payload, "source");
    const source = normalizeSource(sourcePayload);
    return upsertProjectedStep(steps, eventId, stepMarker("source", sourceKey(source, sourcePayload)), {
      label: `来源: ${source.title}`,
      status: "completed",
      detail: source.citation || source.excerpt,
      timestamp: event.timestamp,
    });
  }

  if (event.type === "artifact.created") {
    const artifactPayload = nestedEventObject(payload, "artifact");
    const artifact = normalizeArtifact(artifactPayload);
    return upsertProjectedStep(steps, eventId, stepMarker("artifact", artifactKey(artifact, artifactPayload)), {
      label: `生成产物: ${artifact.title}`,
      status: "completed",
      detail: artifact.type,
      timestamp: event.timestamp,
    });
  }

  if (event.type === "message.delta" || event.type === "message.completed") {
    const skill = eventSkillName(payload);
    const withSkill = skill ? projectSkill(steps, skill, eventId, event.timestamp) : steps;
    return upsertProjectedStep(withSkill, eventId, stepMarker("message"), {
      label: "回复消息",
      status: event.type === "message.completed" ? "completed" : "running",
      detail: event.type === "message.completed" ? "回复已完成" : "正在输出回复",
      timestamp: event.timestamp,
    });
  }

  if (
    event.type === "run.completed" ||
    event.type === "run.failed" ||
    event.type === "run.cancelled" ||
    event.type === "error"
  ) {
    const error = scalarText(getValue(payload, "message", "error", "detail"));
    const terminalStatus: RunStep["status"] = event.type === "run.completed"
      ? "completed"
      : event.type === "run.cancelled"
        ? "cancelled"
        : "failed";
    const settled = terminalStatus === "completed"
      ? settleActiveSteps(steps, eventId, "completed")
      : terminalStatus === "cancelled"
        ? settleActiveSteps(steps, eventId, "cancelled", "运行已取消")
        : failLastActiveStep(steps, eventId, error || "运行失败");
    const label = terminalStatus === "completed"
      ? "运行完成"
      : terminalStatus === "cancelled"
        ? "运行已取消"
        : "运行失败";
    return upsertProjectedStep(settled, eventId, stepMarker("terminal"), {
      label,
      status: terminalStatus,
      detail: error || undefined,
      timestamp: event.timestamp,
    });
  }

  return steps;
}

export function projectRunSteps(events: AgentEvent[]) {
  return events.reduce<RunStep[]>((steps, event, index) => projectRunEvent(steps, event, index), []);
}
