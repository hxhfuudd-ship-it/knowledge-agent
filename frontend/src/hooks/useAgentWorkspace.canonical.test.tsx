import { renderHook, waitFor } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import type {
  AgentMessage,
  AgentRun,
  AgentThread,
  CanonicalAttempt,
  CanonicalEvent,
  CanonicalItem,
  CanonicalTurn,
  RuntimeStatus,
} from "../types";

const thread: AgentThread = {
  id: "thread_canonical",
  title: "Canonical 回放",
  createdAt: "2026-08-14T00:00:00.000Z",
  updatedAt: "2026-08-14T00:00:02.000Z",
};

const turn: CanonicalTurn = {
  id: "turn_canonical",
  threadId: thread.id,
  triggerMessageId: "message_user",
  status: "completed",
  createdAt: "2026-08-14T00:00:00.000Z",
  updatedAt: "2026-08-14T00:00:02.000Z",
  completedAt: "2026-08-14T00:00:02.000Z",
};

const attempt: CanonicalAttempt = {
  id: "run_canonical",
  threadId: thread.id,
  turnId: turn.id,
  status: "completed",
  attemptOrdinal: 1,
  resumeCount: 0,
  createdAt: "2026-08-14T00:00:00.000Z",
  completedAt: "2026-08-14T00:00:02.000Z",
};

const items: CanonicalItem[] = [
  {
    id: "item_user",
    threadId: thread.id,
    turnId: turn.id,
    type: "user_message",
    externalId: "message_user",
    status: "completed",
    payload: { message: { id: "message_user", content: "分析 GMV" } },
    createdAt: "2026-08-14T00:00:00.000Z",
  },
  {
    id: "item_tool",
    threadId: thread.id,
    turnId: turn.id,
    runId: attempt.id,
    type: "tool_call",
    externalId: "call_1",
    status: "completed",
    payload: { name: "query_data", input: { sql: "select 1" }, output: "42", success: true },
    createdAt: "2026-08-14T00:00:01.000Z",
  },
  {
    id: "item_assistant",
    threadId: thread.id,
    turnId: turn.id,
    runId: attempt.id,
    type: "agent_message",
    externalId: "message_assistant",
    status: "completed",
    payload: { message: { id: "message_assistant", content: "GMV 是 42。" } },
    createdAt: "2026-08-14T00:00:02.000Z",
  },
];

const legacyRun: AgentRun = {
  id: attempt.id,
  threadId: thread.id,
  triggerMessageId: turn.triggerMessageId,
  status: "completed",
  createdAt: attempt.createdAt,
  completedAt: attempt.completedAt,
  steps: [],
  toolCalls: [],
  sources: [],
  artifacts: [],
  approvals: [],
};

const legacyMessages: AgentMessage[] = [
  {
    id: "message_user",
    threadId: thread.id,
    role: "user",
    content: "分析 GMV",
    createdAt: turn.createdAt,
  },
  {
    id: "message_assistant_legacy",
    threadId: thread.id,
    runId: attempt.id,
    role: "assistant",
    content: "旧版结果",
    createdAt: turn.completedAt!,
  },
];

const runtime: RuntimeStatus = {
  agentName: "Veyrin",
  model: "test-model",
  provider: "test",
  status: "ready",
  agentReady: true,
};

const canonicalEvents: CanonicalEvent[] = [
  {
    id: 11,
    sequence: 1,
    schemaVersion: 2,
    type: "trace/updated",
    turnId: turn.id,
    runId: attempt.id,
    createdAt: "2026-08-14T00:00:02.000Z",
    payload: {
      trace: {
        trace_id: "trace_1",
        summary: { total_duration_ms: 2, llm_calls: 1, tool_calls: 1, tool_errors: 0 },
      },
    },
  },
];

vi.mock("../api/client", () => ({
  api: {
    getHealth: vi.fn(async () => runtime),
    listThreads: vi.fn(async () => [thread]),
    listMessages: vi.fn(async () => legacyMessages),
    listRuns: vi.fn(async () => [legacyRun]),
    getRun: vi.fn(async () => legacyRun),
    listRunEvents: vi.fn(async () => []),
    runEvents: vi.fn(async function* () {}),
    listTurns: vi.fn(async () => [turn]),
    getTurn: vi.fn(async () => turn),
    listTurnRuns: vi.fn(async () => [attempt]),
    listTurnItems: vi.fn(async () => items),
    listCanonicalEvents: vi.fn(async () => canonicalEvents),
  },
}));

import { useAgentWorkspace } from "./useAgentWorkspace";

describe("useAgentWorkspace canonical projection", () => {
  it("hydrates durable Items into the existing Run and message view", async () => {
    const { result } = renderHook(() => useAgentWorkspace());

    await waitFor(() => expect(result.current.selectedRun?.turnId).toBe(turn.id));

    expect(result.current.selectedRun?.toolCalls).toMatchObject([
      { id: "call_1", name: "query_data", status: "completed", output: "42" },
    ]);
    expect(result.current.selectedRun?.trace?.traceId).toBe("trace_1");
    expect(result.current.messages.find((message) => message.runId === attempt.id)?.content).toBe("GMV 是 42。");
    expect(result.current.canonicalProjections[turn.id]?.latestAttempt?.id).toBe(attempt.id);
  });
});
