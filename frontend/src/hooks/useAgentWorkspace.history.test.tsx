import { renderHook, waitFor } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { normalizeEvent } from "../api/normalizers";
import type { AgentMessage, AgentRun, AgentThread } from "../types";
import { formatDuration } from "../utils";

const thread: AgentThread = {
  id: "thread_history",
  title: "历史运行回放",
  createdAt: "2026-08-08T00:00:00.000Z",
  updatedAt: "2026-08-08T00:00:02.000Z",
};

const persistedRun: AgentRun = {
  id: "run_history",
  threadId: thread.id,
  status: "completed",
  createdAt: "2026-08-08T00:00:00.000Z",
  startedAt: "2026-08-08T00:00:00.000Z",
  completedAt: "2026-08-08T00:00:02.000Z",
  steps: [],
  toolCalls: [
    {
      id: "call_1",
      name: "rag_search",
      status: "completed",
      input: { query: "GMV" },
      output: "persisted result",
      success: true,
      durationMs: 84,
      startedAt: "2026-08-08T00:00:00.500Z",
      completedAt: "2026-08-08T00:00:01.000Z",
      policy: { riskLevel: "low", readOnly: true },
    },
  ],
  sources: [
    {
      id: "source_1",
      title: "business_rules.md",
      citation: "[business_rules.md#gmv]",
    },
  ],
  artifacts: [
    {
      id: "art_1",
      title: "monthly_gmv.png",
      type: "chart",
      path: "data/charts/monthly_gmv.png",
    },
  ],
  approvals: [],
  trace: {
    traceId: "trace_history",
    totalDurationMs: 1_286,
    llmCalls: 2,
    toolCalls: 1,
    toolErrors: 0,
    tokens: { input: 200, output: 80, total: 280 },
    spans: [],
  },
};

const persistedMessage: AgentMessage = {
  id: "message_history",
  threadId: thread.id,
  runId: persistedRun.id,
  role: "assistant",
  content: "持久化回答",
  createdAt: "2026-08-08T00:00:02.000Z",
  runStatus: "completed",
};

const historyEvents = [
  {
    id: 10,
    run_id: persistedRun.id,
    type: "run.status",
    created_at: "2026-08-08T00:00:00.000Z",
    payload: { status: "running" },
  },
  {
    id: 10.5,
    run_id: persistedRun.id,
    type: "run.step",
    created_at: "2026-08-08T00:00:00.100Z",
    payload: { step: { id: "agent", label: "Agent: Knowledge Agent", status: "completed" } },
  },
  {
    id: 11,
    run_id: persistedRun.id,
    type: "tool.completed",
    created_at: "2026-08-08T00:00:01.000Z",
    payload: { tool_call_id: "call_1", status: "completed", success: true },
  },
  {
    id: 12,
    run_id: persistedRun.id,
    type: "tool.completed",
    created_at: "2026-08-08T00:00:01.100Z",
    payload: { tool: "rag_search", status: "completed", success: true },
  },
  {
    id: 13,
    run_id: persistedRun.id,
    type: "source.added",
    created_at: "2026-08-08T00:00:01.200Z",
    payload: {
      source: "business_rules.md",
      citation: "[business_rules.md#gmv]",
    },
  },
  {
    id: 14,
    run_id: persistedRun.id,
    type: "artifact.created",
    created_at: "2026-08-08T00:00:01.500Z",
    payload: {
      artifact: {
        kind: "chart",
        name: "monthly_gmv.png",
        path: "data/charts/monthly_gmv.png",
      },
    },
  },
  {
    id: 15,
    run_id: persistedRun.id,
    type: "tool.started",
    created_at: "2026-08-08T00:00:01.600Z",
    payload: { tool: "python_exec", input: { code: "1 + 1" } },
  },
  {
    id: 16,
    run_id: persistedRun.id,
    type: "tool.completed",
    created_at: "2026-08-08T00:00:01.700Z",
    payload: { tool: "python_exec", output: "2", duration_ms: 12, success: true },
  },
  {
    id: 16.5,
    run_id: persistedRun.id,
    type: "message.completed",
    created_at: "2026-08-08T00:00:01.900Z",
    payload: {
      message: {
        content: "不应覆盖持久化回答",
        metadata: { skill: "doc_qa" },
      },
    },
  },
  {
    id: 17,
    run_id: persistedRun.id,
    type: "run.completed",
    created_at: "2026-08-08T00:00:02.000Z",
    payload: { status: "completed" },
  },
].map((event) => normalizeEvent(event));

vi.mock("../api/client", () => ({
  api: {
    getHealth: vi.fn(async () => ({ agentName: "Veyrin", model: "test", status: "ready", agentReady: true })),
    listThreads: vi.fn(async () => [thread]),
    listMessages: vi.fn(async () => [persistedMessage]),
    listRuns: vi.fn(async () => [persistedRun]),
    getRun: vi.fn(async () => persistedRun),
    listRunEvents: vi.fn(async () => historyEvents),
    runEvents: vi.fn(async function* () {}),
  },
}));

import { useAgentWorkspace } from "./useAgentWorkspace";

describe("useAgentWorkspace history replay", () => {
  it("replays flat tool/source payloads without duplicates and preserves persisted duration", async () => {
    const { result } = renderHook(() => useAgentWorkspace());

    await waitFor(() => expect(result.current.selectedRun?.toolCalls).toHaveLength(2));
    const run = result.current.selectedRun!;

    expect(run.toolCalls[0].name).toBe("rag_search");
    expect(run.toolCalls[0]).toMatchObject({
      id: "call_1",
      input: { query: "GMV" },
      output: "persisted result",
      durationMs: 84,
      startedAt: "2026-08-08T00:00:00.500Z",
      completedAt: "2026-08-08T00:00:01.000Z",
      policy: { riskLevel: "low", readOnly: true },
    });
    expect(run.toolCalls[1]).toMatchObject({
      id: "tool-event-15",
      name: "python_exec",
      status: "completed",
      input: { code: "1 + 1" },
      output: "2",
      durationMs: 12,
    });
    expect(run.sources).toHaveLength(1);
    expect(run.sources[0].id).toBe("source_1");
    expect(run.sources[0].title).toBe("business_rules.md");
    expect(run.artifacts).toHaveLength(1);
    expect(run.artifacts[0].id).toBe("art_1");
    expect(run.artifacts[0].type).toBe("chart");
    expect(run.completedAt).toBe("2026-08-08T00:00:02.000Z");
    expect(run.trace?.totalDurationMs).toBe(1_286);
    expect(run.skill).toBe("doc_qa");
    expect(run.steps.map((step) => step.label)).toEqual([
      "rag_search",
      "来源: business_rules.md",
      "生成产物: monthly_gmv.png",
      "python_exec",
      "使用 Skill: doc_qa",
      "回复消息",
      "运行完成",
    ]);
    expect(run.steps.some((step) => step.label.includes("Knowledge Agent"))).toBe(false);
    expect(result.current.messages.find((message) => message.id === persistedMessage.id)?.content).toBe("持久化回答");

    const durationMs = run.trace?.totalDurationMs ||
      (run.startedAt && run.completedAt
        ? new Date(run.completedAt).getTime() - new Date(run.startedAt).getTime()
        : undefined);
    expect(formatDuration(durationMs)).toBe("1.3 s");
  });
});
