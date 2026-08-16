import { act, renderHook, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import type { AgentEvent, AgentRun, AgentThread } from "../types";

const mocks = vi.hoisted(() => ({
  rejected: false,
  streamCompleted: false,
  reject: vi.fn(),
  runEvents: vi.fn(),
}));

const thread: AgentThread = {
  id: "thread_1",
  title: "审批恢复测试",
  createdAt: "2026-08-09T00:00:00Z",
  updatedAt: "2026-08-09T00:00:00Z",
};

function makeRun(status: AgentRun["status"]): AgentRun {
  return {
    id: "run_1",
    threadId: thread.id,
    status,
    createdAt: "2026-08-09T00:00:00Z",
    steps: [],
    toolCalls: [],
    sources: [],
    artifacts: [],
    approvals: [
      {
        id: "approval_1",
        runId: "run_1",
        toolName: "python_exec",
        reason: "需要确认",
        riskLevel: "high",
        status: mocks.rejected ? "rejected" : "pending",
      },
    ],
  };
}

vi.mock("../api/client", () => ({
  api: {
    getHealth: vi.fn(async () => ({ agentName: "Veyrin", model: "test", status: "ready", agentReady: true })),
    listThreads: vi.fn(async () => [thread]),
    listMessages: vi.fn(async () => []),
    listRuns: vi.fn(async () => [makeRun("waiting_approval")]),
    listRunEvents: vi.fn(async () => []),
    getRun: vi.fn(async () => {
      if (!mocks.rejected) return makeRun("waiting_approval");
      return makeRun(mocks.streamCompleted ? "completed" : "running");
    }),
    reject: mocks.reject,
    approve: vi.fn(),
    runEvents: mocks.runEvents,
  },
}));

import { useAgentWorkspace } from "./useAgentWorkspace";

describe("useAgentWorkspace approvals", () => {
  beforeEach(() => {
    mocks.rejected = false;
    mocks.streamCompleted = false;
    mocks.reject.mockReset().mockImplementation(async () => {
      mocks.rejected = true;
      return makeRun("running");
    });
    mocks.runEvents.mockReset().mockImplementation(async function* (): AsyncGenerator<AgentEvent> {
      yield { id: "1", type: "approval.resolved", data: { approval_id: "approval_1", tool_name: "python_exec", status: "rejected" } };
      yield { id: "2", type: "run.status", data: { status: "running" } };
      mocks.streamCompleted = true;
      yield { id: "3", type: "run.completed", data: { status: "completed" } };
    });
  });

  it("keeps following the run after a rejection instead of cancelling it locally", async () => {
    const { result } = renderHook(() => useAgentWorkspace());

    await waitFor(() => expect(result.current.activeRun?.status).toBe("waiting_approval"));
    const approval = result.current.activeRun!.approvals[0];

    await act(async () => {
      await result.current.resolveApproval(approval, "reject");
    });

    await waitFor(() => expect(mocks.runEvents).toHaveBeenCalledWith("run_1", expect.any(AbortSignal)));
    await waitFor(() => expect(result.current.selectedRun?.status).toBe("completed"));
    expect(result.current.selectedRun?.status).not.toBe("cancelled");
    expect(result.current.selectedRun?.steps.map((step) => step.label)).toEqual([
      "确认 python_exec",
      "运行完成",
    ]);
  });
});
