import { act, renderHook, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { AgentEvent, AgentMessage, AgentRun, AgentThread, RuntimeStatus } from "../types";

const mocks = vi.hoisted(() => ({
  getHealth: vi.fn(),
  listThreads: vi.fn(),
  listMessages: vi.fn(),
  listRuns: vi.fn(),
  listRunEvents: vi.fn(),
  getRun: vi.fn(),
  runEvents: vi.fn(),
  cancelRun: vi.fn(),
  createMessage: vi.fn(),
  createRun: vi.fn(),
  startRun: vi.fn(),
  updateThread: vi.fn(),
  deleteThread: vi.fn(),
}));

vi.mock("../api/client", () => ({
  api: {
    getHealth: (...args: unknown[]) => mocks.getHealth(...args),
    listThreads: (...args: unknown[]) => mocks.listThreads(...args),
    listMessages: (...args: unknown[]) => mocks.listMessages(...args),
    listRuns: (...args: unknown[]) => mocks.listRuns(...args),
    listRunEvents: (...args: unknown[]) => mocks.listRunEvents(...args),
    getRun: (...args: unknown[]) => mocks.getRun(...args),
    runEvents: (...args: unknown[]) => mocks.runEvents(...args),
    cancelRun: (...args: unknown[]) => mocks.cancelRun(...args),
    createMessage: (...args: unknown[]) => mocks.createMessage(...args),
    createRun: (...args: unknown[]) => mocks.createRun(...args),
    startRun: (...args: unknown[]) => mocks.startRun(...args),
    updateThread: (...args: unknown[]) => mocks.updateThread(...args),
    deleteThread: (...args: unknown[]) => mocks.deleteThread(...args),
  },
}));

import { useAgentWorkspace } from "./useAgentWorkspace";

const readyRuntime: RuntimeStatus = {
  agentName: "Veyrin",
  model: "test-model",
  provider: "test",
  status: "ready",
  agentReady: true,
};

const primaryThread: AgentThread = {
  id: "thread_1",
  title: "可靠性测试",
  createdAt: "2026-08-09T00:00:00Z",
  updatedAt: "2026-08-09T00:00:01Z",
};

const secondaryThread: AgentThread = {
  id: "thread_2",
  title: "备用任务",
  createdAt: "2026-08-08T00:00:00Z",
  updatedAt: "2026-08-08T00:00:01Z",
};

function makeRun(status: AgentRun["status"], overrides: Partial<AgentRun> = {}): AgentRun {
  return {
    id: "run_1",
    threadId: primaryThread.id,
    status,
    createdAt: "2026-08-09T00:00:00Z",
    startedAt: "2026-08-09T00:00:00Z",
    completedAt: status === "completed" || status === "failed" || status === "cancelled"
      ? "2026-08-09T00:00:01Z"
      : undefined,
    steps: [],
    toolCalls: [],
    sources: [],
    artifacts: [],
    approvals: [],
    ...overrides,
  };
}

beforeEach(() => {
  vi.clearAllMocks();
  mocks.getHealth.mockResolvedValue(readyRuntime);
  mocks.listThreads.mockResolvedValue([primaryThread]);
  mocks.listMessages.mockResolvedValue([]);
  mocks.listRuns.mockResolvedValue([]);
  mocks.listRunEvents.mockResolvedValue([]);
  mocks.getRun.mockResolvedValue(makeRun("completed"));
  mocks.runEvents.mockImplementation(async function* (): AsyncGenerator<AgentEvent> {});
  mocks.cancelRun.mockResolvedValue(makeRun("cancelled"));
  mocks.createMessage.mockResolvedValue({
    id: "message_1",
    threadId: primaryThread.id,
    role: "user",
    content: "test",
    createdAt: "2026-08-09T00:00:00Z",
  } satisfies AgentMessage);
  mocks.createRun.mockResolvedValue(makeRun("queued"));
  mocks.startRun.mockResolvedValue({
    run: makeRun("queued"),
    message: {
      id: "message_1",
      threadId: primaryThread.id,
      role: "user",
      content: "test",
      createdAt: "2026-08-09T00:00:00Z",
    } satisfies AgentMessage,
  });
  mocks.updateThread.mockResolvedValue(primaryThread);
  mocks.deleteThread.mockResolvedValue(undefined);
});

afterEach(() => {
  vi.unstubAllEnvs();
});

describe("useAgentWorkspace reliability", () => {
  it("keeps a real backend outage visible instead of loading demo conversations", async () => {
    vi.stubEnv("VITE_ENABLE_DEMO_FALLBACK", "false");
    mocks.listThreads.mockRejectedValue(new Error("fetch failed"));

    const { result } = renderHook(() => useAgentWorkspace());

    await waitFor(() => expect(result.current.booting).toBe(false));
    expect(result.current.connection).toBe("offline");
    expect(result.current.runtime.status).toBe("degraded");
    expect(result.current.runtime.agentReady).toBe(false);
    expect(result.current.threads).toEqual([]);
    expect(result.current.messages).toEqual([]);
    expect(result.current.runs).toEqual([]);
    expect(result.current.error).toContain("fetch failed");
    expect(result.current.threads.some((thread) => thread.id.startsWith("demo-"))).toBe(false);
  });

  it("only loads demo conversations when the Vite development flag is enabled", async () => {
    vi.stubEnv("VITE_ENABLE_DEMO_FALLBACK", "true");
    mocks.listThreads.mockRejectedValue(new Error("development backend unavailable"));

    const { result } = renderHook(() => useAgentWorkspace());

    await waitFor(() => expect(result.current.booting).toBe(false));
    expect(result.current.connection).toBe("offline");
    expect(result.current.runtime.status).toBe("offline");
    expect(result.current.activeThreadId).toBe("demo-sales-analysis");
    expect(result.current.threads.some((thread) => thread.id.startsWith("demo-"))).toBe(true);
    expect(result.current.messages.length).toBeGreaterThan(0);
  });

  it("does not simulate an offline run when demo fallback is disabled", async () => {
    vi.stubEnv("VITE_ENABLE_DEMO_FALLBACK", "false");
    mocks.listThreads.mockRejectedValue(new Error("backend unavailable"));

    const { result } = renderHook(() => useAgentWorkspace());
    await waitFor(() => expect(result.current.connection).toBe("offline"));

    await act(async () => {
      await result.current.sendMessage({ content: "离线也不要编造结果", attachments: [] });
    });

    expect(result.current.runs).toEqual([]);
    expect(result.current.messages).toEqual([]);
    expect(result.current.error).toContain("重新连接");
  });

  it("reconnects the SSE stream from the last durable event id", async () => {
    let completed = false;
    mocks.listRuns.mockResolvedValue([makeRun("running")]);
    mocks.getRun.mockImplementation(async () => makeRun(completed ? "completed" : "running"));
    mocks.runEvents.mockImplementation(async function* (
      _runId: string,
      _signal: AbortSignal,
      after?: string | number,
    ): AsyncGenerator<AgentEvent> {
      if (after === undefined) {
        yield { id: "5", type: "run.status", data: { payload: { status: "running" } } };
        throw new Error("socket reset");
      }
      completed = true;
      yield { id: "6", type: "run.completed", data: { payload: { status: "completed" } } };
    });

    const { result } = renderHook(() => useAgentWorkspace());

    await waitFor(() => expect(mocks.runEvents).toHaveBeenCalledTimes(2));
    expect(mocks.runEvents.mock.calls[1][2]).toBe("5");
    await waitFor(() => expect(result.current.selectedRun?.status).toBe("completed"));
    expect(result.current.connection).toBe("online");
    expect(result.current.error).toBeNull();
  });

  it("starts the live subscription after the last replayed history event", async () => {
    let completed = false;
    mocks.listRuns.mockResolvedValue([makeRun("running")]);
    mocks.listRunEvents.mockResolvedValue([
      { id: "4", type: "run.status", data: { payload: { status: "running" } } },
    ]);
    mocks.getRun.mockImplementation(async () => makeRun(completed ? "completed" : "running"));
    mocks.runEvents.mockImplementation(async function* (
      _runId: string,
      _signal: AbortSignal,
      after?: string | number,
    ): AsyncGenerator<AgentEvent> {
      expect(after).toBe("4");
      completed = true;
      yield { id: "5", type: "run.completed", data: { payload: { status: "completed" } } };
    });

    const { result } = renderHook(() => useAgentWorkspace());

    await waitFor(() => expect(mocks.runEvents).toHaveBeenCalledWith("run_1", expect.any(AbortSignal), "4"));
    await waitFor(() => expect(result.current.selectedRun?.status).toBe("completed"));
  });

  it("rebuilds the streamed answer prefix from durable delta events after a reload", async () => {
    let completed = false;
    mocks.listRuns.mockResolvedValue([makeRun("running")]);
    mocks.listRunEvents.mockResolvedValue([
      { id: "1", type: "message.delta", data: { payload: { delta: "前半" } } },
      { id: "2", type: "message.delta", data: { payload: { delta: "段" } } },
    ]);
    mocks.getRun.mockImplementation(async () => makeRun(completed ? "completed" : "running"));
    mocks.runEvents.mockImplementation(async function* (
      _runId: string,
      _signal: AbortSignal,
      after?: string | number,
    ): AsyncGenerator<AgentEvent> {
      expect(after).toBe("2");
      completed = true;
      yield { id: "3", type: "run.completed", data: { payload: { status: "completed" } } };
    });

    const { result } = renderHook(() => useAgentWorkspace());

    await waitFor(() => expect(result.current.selectedRun?.status).toBe("completed"));
    expect(result.current.messages.find((message) => message.runId === "run_1")?.content).toBe("前半段");
  });

  it("projects only durable message and terminal events for a simple answer", async () => {
    mocks.getRun.mockResolvedValue(makeRun("completed"));
    mocks.runEvents.mockImplementation(async function* (): AsyncGenerator<AgentEvent> {
      yield { id: "1", type: "run.status", data: { status: "running" } };
      yield {
        id: "2",
        type: "run.step",
        data: { step: { id: "agent", label: "Agent: Knowledge Agent", status: "completed" } },
      };
      yield { id: "3", type: "message.delta", data: { delta: "你好" } };
      yield { id: "4", type: "message.completed", data: { message: { content: "你好" } } };
      yield { id: "5", type: "run.completed", data: { status: "completed" } };
    });

    const { result } = renderHook(() => useAgentWorkspace());
    await waitFor(() => expect(result.current.connection).toBe("online"));

    await act(async () => {
      await result.current.sendMessage({ content: "你是什么模型", attachments: [] });
    });

    await waitFor(() => expect(result.current.selectedRun?.status).toBe("completed"));
    expect(result.current.selectedRun?.steps.map((step) => step.label)).toEqual(["回复消息", "运行完成"]);
  });

  it("shows a real agent handoff instead of treating it as the default identity", async () => {
    mocks.getRun.mockResolvedValue(makeRun("completed"));
    mocks.runEvents.mockImplementation(async function* (): AsyncGenerator<AgentEvent> {
      yield { id: "1", type: "run.status", data: { status: "running" } };
      yield {
        id: "2",
        type: "run.step",
        data: { step: { id: "agent", label: "Agent: Research Agent", status: "completed" } },
      };
      yield { id: "3", type: "message.completed", data: { message: { content: "完成" } } };
      yield { id: "4", type: "run.completed", data: { status: "completed" } };
    });

    const { result } = renderHook(() => useAgentWorkspace());
    await waitFor(() => expect(result.current.connection).toBe("online"));

    await act(async () => {
      await result.current.sendMessage({ content: "交给研究 Agent", attachments: [] });
    });

    await waitFor(() => expect(result.current.selectedRun?.status).toBe("completed"));
    expect(result.current.selectedRun?.steps.map((step) => step.label)).toEqual([
      "切换 Agent: Research Agent",
      "回复消息",
      "运行完成",
    ]);
  });

  it("builds skill, tool and source steps from the events that actually occurred", async () => {
    mocks.getRun.mockResolvedValue(makeRun("completed"));
    mocks.runEvents.mockImplementation(async function* (): AsyncGenerator<AgentEvent> {
      yield { id: "1", type: "run.status", data: { status: "running" } };
      yield { id: "2", type: "skill.selected", data: { name: "doc_qa" } };
      yield { id: "3", type: "tool.started", data: { id: "call_1", name: "rag_search" } };
      yield { id: "4", type: "tool.completed", data: { id: "call_1", name: "rag_search", success: true } };
      yield { id: "5", type: "source.added", data: { id: "source_1", title: "handbook.md" } };
      yield { id: "6", type: "message.delta", data: { delta: "完成" } };
      yield { id: "7", type: "run.completed", data: { status: "completed" } };
    });

    const { result } = renderHook(() => useAgentWorkspace());
    await waitFor(() => expect(result.current.connection).toBe("online"));

    await act(async () => {
      await result.current.sendMessage({ content: "查一下员工手册", attachments: [] });
    });

    await waitFor(() => expect(result.current.selectedRun?.status).toBe("completed"));
    expect(result.current.selectedRun?.steps.map((step) => step.label)).toEqual([
      "使用 Skill: doc_qa",
      "rag_search",
      "来源: handbook.md",
      "回复消息",
      "运行完成",
    ]);
  });

  it("does not synthesize a Skill step from the completed Run snapshot", async () => {
    mocks.getRun.mockResolvedValue(makeRun("completed", { skill: "report_gen" }));
    mocks.runEvents.mockImplementation(async function* (): AsyncGenerator<AgentEvent> {
      yield { id: "1", type: "run.status", data: { status: "running" } };
      yield { id: "2", type: "message.delta", data: { delta: "报告" } };
      yield { id: "3", type: "run.completed", data: { status: "completed" } };
    });

    const { result } = renderHook(() => useAgentWorkspace());
    await waitFor(() => expect(result.current.connection).toBe("online"));

    await act(async () => {
      await result.current.sendMessage({ content: "生成报告", attachments: [] });
    });

    await waitFor(() => expect(result.current.selectedRun?.skill).toBe("report_gen"));
    expect(result.current.selectedRun?.steps.map((step) => step.label)).toEqual([
      "回复消息",
      "运行完成",
    ]);
  });

  it("fails only the active real step and does not add a response step", async () => {
    mocks.getRun.mockResolvedValue(makeRun("failed", { error: "工具崩溃" }));
    mocks.runEvents.mockImplementation(async function* (): AsyncGenerator<AgentEvent> {
      yield { id: "1", type: "run.status", data: { status: "running" } };
      yield { id: "2", type: "tool.started", data: { id: "call_1", name: "python_exec" } };
      yield { id: "3", type: "run.failed", data: { message: "工具崩溃" } };
    });

    const { result } = renderHook(() => useAgentWorkspace());
    await waitFor(() => expect(result.current.connection).toBe("online"));

    await act(async () => {
      await result.current.sendMessage({ content: "运行 Python", attachments: [] });
    });

    await waitFor(() => expect(result.current.selectedRun?.status).toBe("failed"));
    expect(result.current.selectedRun?.steps).toEqual([
      expect.objectContaining({ label: "python_exec", status: "failed" }),
      expect.objectContaining({ label: "运行失败", status: "failed" }),
    ]);
  });

  it("does not fabricate activity from a completed Run snapshot without events", async () => {
    mocks.listRuns.mockResolvedValue([makeRun("completed", {
      skill: "doc_qa",
      steps: [{ id: "snapshot-step", label: "快照步骤", status: "completed" }],
    })]);
    mocks.getRun.mockResolvedValue(makeRun("completed", {
      skill: "doc_qa",
      steps: [{ id: "snapshot-step", label: "快照步骤", status: "completed" }],
    }));
    mocks.listRunEvents.mockResolvedValue([]);

    const { result } = renderHook(() => useAgentWorkspace());

    await waitFor(() => expect(result.current.selectedRun?.status).toBe("completed"));
    expect(result.current.selectedRun?.steps).toEqual([]);
  });

  it.each([
    ["failed" as const, "数据库连接失败", "run.failed"],
    ["cancelled" as const, "本次运行已取消。", "run.cancelled"],
  ])("keeps a visible assistant entry for historical %s runs", async (status, expectedText, eventType) => {
    const run = makeRun(status, status === "failed" ? { error: expectedText } : {});
    mocks.listRuns.mockResolvedValue([run]);
    mocks.getRun.mockResolvedValue(run);
    mocks.listRunEvents.mockResolvedValue([
      {
        id: "9",
        type: eventType,
        data: { payload: status === "failed" ? { message: expectedText } : { status: "cancelled" } },
      },
    ]);

    const { result } = renderHook(() => useAgentWorkspace());

    await waitFor(() => expect(result.current.selectedRun?.status).toBe(status));
    const assistant = result.current.messages.find((message) => message.runId === run.id && message.role === "assistant");
    expect(assistant).toMatchObject({ content: expectedText, streaming: false });
  });

  it("keeps an older failed run visible when a newer run completed", async () => {
    const failedRun = makeRun("failed", { error: "旧任务失败" });
    const completedRun = makeRun("completed", {
      id: "run_2",
      createdAt: "2026-08-09T00:00:02Z",
      completedAt: "2026-08-09T00:00:03Z",
    });
    mocks.listRuns.mockResolvedValue([completedRun, failedRun]);
    mocks.getRun.mockResolvedValue(completedRun);
    mocks.listMessages.mockResolvedValue([
      {
        id: "message_completed",
        threadId: primaryThread.id,
        runId: completedRun.id,
        role: "assistant",
        content: "新任务完成",
        createdAt: completedRun.completedAt!,
      } satisfies AgentMessage,
    ]);

    const { result } = renderHook(() => useAgentWorkspace());

    await waitFor(() => expect(result.current.selectedRun?.id).toBe(completedRun.id));
    expect(result.current.messages.find((message) => message.runId === failedRun.id)).toMatchObject({
      content: "旧任务失败",
      streaming: false,
    });
  });

  it("does not turn the current runtime degraded when replaying an old failed run", async () => {
    const failedRun = makeRun("failed", {
      error: "litellm.InternalServerError: OpenAIException - Connection error.",
    });
    mocks.listRuns.mockResolvedValue([failedRun]);
    mocks.getRun.mockResolvedValue(failedRun);
    mocks.listRunEvents.mockResolvedValue([
      {
        id: "failure-1",
        type: "run.failed",
        data: {
          payload: {
            category: "connection",
            message: failedRun.error,
          },
        },
      },
    ]);

    const { result } = renderHook(() => useAgentWorkspace());

    await waitFor(() => expect(result.current.selectedRun?.status).toBe("failed"));
    expect(result.current.runtime.status).toBe("ready");
    expect(result.current.connection).toBe("online");
  });

  it("restores a cancelled run from a durable assistant message outside the run list limit", async () => {
    mocks.listRuns.mockResolvedValue([]);
    mocks.listMessages.mockResolvedValue([
      {
        id: "message_cancelled",
        threadId: primaryThread.id,
        runId: "run_old_cancelled",
        runStatus: "cancelled",
        role: "assistant",
        content: "本次运行已取消。",
        createdAt: "2026-08-01T00:00:00Z",
      } satisfies AgentMessage,
    ]);

    const { result } = renderHook(() => useAgentWorkspace());

    await waitFor(() => expect(result.current.selectedRun?.id).toBe("run_old_cancelled"));
    expect(result.current.selectedRun?.status).toBe("cancelled");
    expect(result.current.activeRun).toBeNull();
  });

  it("keeps the server terminal state when cancellation loses a completion race", async () => {
    let cancelRequested = false;
    let streamSignal: AbortSignal | undefined;
    mocks.listRuns.mockResolvedValue([makeRun("running")]);
    mocks.getRun.mockImplementation(async () => makeRun(cancelRequested ? "completed" : "running"));
    mocks.runEvents.mockImplementation(async function* (
      _runId: string,
      signal: AbortSignal,
    ): AsyncGenerator<AgentEvent> {
      streamSignal = signal;
      await new Promise<void>((resolve) => signal.addEventListener("abort", () => resolve(), { once: true }));
    });
    mocks.cancelRun.mockImplementation(async () => {
      cancelRequested = true;
      throw Object.assign(new Error("A finished run cannot be cancelled"), { status: 409 });
    });

    const { result } = renderHook(() => useAgentWorkspace());
    await waitFor(() => expect(result.current.activeRun?.status).toBe("running"));

    await act(async () => {
      await result.current.cancelRun("run_1");
    });

    await waitFor(() => expect(result.current.selectedRun?.status).toBe("completed"));
    expect(result.current.selectedRun?.status).not.toBe("cancelled");
    expect(streamSignal?.aborted).toBe(true);
    expect(result.current.error).toBeNull();
  });

  it("rejects pending approval cards when a run is cancelled", async () => {
    const approval = {
      id: "approval_1",
      runId: "run_1",
      toolName: "python_exec",
      reason: "需要确认",
      riskLevel: "high",
      status: "pending" as const,
    };
    const waitingRun = makeRun("waiting_approval", { approvals: [approval], approval });
    mocks.listRuns.mockResolvedValue([waitingRun]);
    mocks.getRun.mockResolvedValue(waitingRun);
    mocks.listRunEvents
      .mockResolvedValueOnce([{ id: "1", type: "approval.required", data: { approval } }])
      .mockResolvedValue([
        { id: "1", type: "approval.required", data: { approval } },
        { id: "2", type: "run.cancelled", data: { status: "cancelled" } },
      ]);
    mocks.cancelRun.mockResolvedValue(makeRun("cancelled", { approvals: [], approval: undefined }));

    const { result } = renderHook(() => useAgentWorkspace());
    await waitFor(() => expect(result.current.activeRun?.status).toBe("waiting_approval"));

    await act(async () => {
      await result.current.cancelRun("run_1");
    });

    expect(result.current.selectedRun?.status).toBe("cancelled");
    expect(result.current.selectedRun?.approvals).toEqual([
      expect.objectContaining({ id: approval.id, status: "rejected" }),
    ]);
    expect(result.current.selectedRun?.approval).toBeUndefined();
    expect(result.current.selectedRun?.steps).toContainEqual(
      expect.objectContaining({ label: "确认 python_exec", status: "cancelled", detail: "运行已取消" }),
    );
    expect(result.current.selectedRun?.steps).toContainEqual(
      expect.objectContaining({ label: "运行已取消", status: "cancelled" }),
    );
  });

  it("does not abort a new task when an older cancellation response arrives late", async () => {
    const runA = makeRun("running", { id: "run_a" });
    const runB = makeRun("running", { id: "run_b", threadId: secondaryThread.id });
    const signals = new Map<string, AbortSignal>();
    let resolveCancellation!: (run: AgentRun) => void;
    const cancellation = new Promise<AgentRun>((resolve) => {
      resolveCancellation = resolve;
    });
    mocks.listThreads.mockResolvedValue([primaryThread, secondaryThread]);
    mocks.listRuns.mockImplementation(async (threadId: string) =>
      threadId === primaryThread.id ? [runA] : [runB],
    );
    mocks.getRun.mockImplementation(async (runId: string) => runId === runA.id ? runA : runB);
    mocks.runEvents.mockImplementation(async function* (
      runId: string,
      signal: AbortSignal,
    ): AsyncGenerator<AgentEvent> {
      signals.set(runId, signal);
      await new Promise<void>((resolve) => signal.addEventListener("abort", () => resolve(), { once: true }));
    });
    mocks.cancelRun.mockReturnValue(cancellation);

    const { result } = renderHook(() => useAgentWorkspace());
    await waitFor(() => expect(signals.get(runA.id)).toBeDefined());

    let cancellationRequest!: Promise<void>;
    act(() => {
      cancellationRequest = result.current.cancelRun(runA.id);
    });
    await waitFor(() => expect(mocks.cancelRun).toHaveBeenCalledWith(runA.id));
    await act(async () => {
      await result.current.selectThread(secondaryThread.id);
    });
    await waitFor(() => expect(signals.get(runB.id)).toBeDefined());

    resolveCancellation({ ...runA, status: "cancelled", completedAt: "2026-08-09T00:00:02Z" });
    await act(async () => {
      await cancellationRequest;
    });

    expect(result.current.activeThreadId).toBe(secondaryThread.id);
    expect(result.current.selectedRun?.id).toBe(runB.id);
    expect(signals.get(runB.id)?.aborted).toBe(false);
  });

  it("blocks task submission while the model credential is unconfigured", async () => {
    mocks.getHealth.mockResolvedValue({
      ...readyRuntime,
      status: "degraded",
      agentReady: false,
      credentialEnv: "OPENAI_API_KEY",
      setupHint: "请配置 OPENAI_API_KEY",
    });

    const { result } = renderHook(() => useAgentWorkspace());
    await waitFor(() => expect(result.current.runtime.agentReady).toBe(false));

    await act(async () => {
      await result.current.sendMessage({ content: "运行任务", attachments: [] });
    });

    expect(mocks.createMessage).not.toHaveBeenCalled();
    expect(mocks.createRun).not.toHaveBeenCalled();
    expect(mocks.startRun).not.toHaveBeenCalled();
    expect(result.current.connection).toBe("online");
    expect(result.current.error).toBe("请配置 OPENAI_API_KEY");
  });

  it("keeps the service online when run creation reports missing configuration", async () => {
    mocks.startRun.mockRejectedValue(
      Object.assign(new Error("请配置 OPENAI_API_KEY"), { status: 503 }),
    );

    const { result } = renderHook(() => useAgentWorkspace());
    await waitFor(() => expect(result.current.connection).toBe("online"));

    await act(async () => {
      await result.current.sendMessage({ content: "运行任务", attachments: [] });
    });

    expect(result.current.connection).toBe("online");
    expect(result.current.runtime.agentReady).toBe(false);
    expect(result.current.error).toBe("请配置 OPENAI_API_KEY");
    expect(result.current.messages.at(-1)?.content).toContain("运行环境尚未配置");
  });

  it("aborts the active subscription and selects the next task after deletion", async () => {
    let streamSignal: AbortSignal | undefined;
    mocks.listThreads.mockResolvedValue([primaryThread, secondaryThread]);
    mocks.listRuns.mockImplementation(async (threadId: string) =>
      threadId === primaryThread.id ? [makeRun("running")] : [],
    );
    mocks.getRun.mockResolvedValue(makeRun("running"));
    mocks.runEvents.mockImplementation(async function* (
      _runId: string,
      signal: AbortSignal,
    ): AsyncGenerator<AgentEvent> {
      streamSignal = signal;
      await new Promise<void>((resolve) => signal.addEventListener("abort", () => resolve(), { once: true }));
    });

    const { result } = renderHook(() => useAgentWorkspace());
    await waitFor(() => expect(result.current.activeThreadId).toBe(primaryThread.id));
    await waitFor(() => expect(streamSignal).toBeDefined());

    await act(async () => {
      await result.current.deleteThread(primaryThread.id);
    });

    expect(mocks.deleteThread).toHaveBeenCalledWith(primaryThread.id);
    expect(streamSignal?.aborted).toBe(true);
    await waitFor(() => expect(result.current.activeThreadId).toBe(secondaryThread.id));
    expect(result.current.threads.map((thread) => thread.id)).toEqual([secondaryThread.id]);
  });

  it("keeps the active subscription alive when deletion fails", async () => {
    let streamSignal: AbortSignal | undefined;
    mocks.listRuns.mockResolvedValue([makeRun("running")]);
    mocks.getRun.mockResolvedValue(makeRun("running"));
    mocks.runEvents.mockImplementation(async function* (
      _runId: string,
      signal: AbortSignal,
    ): AsyncGenerator<AgentEvent> {
      streamSignal = signal;
      await new Promise<void>((resolve) => signal.addEventListener("abort", () => resolve(), { once: true }));
    });
    mocks.deleteThread.mockRejectedValue(new Error("删除失败"));

    const { result, unmount } = renderHook(() => useAgentWorkspace());
    await waitFor(() => expect(streamSignal).toBeDefined());

    await act(async () => {
      await result.current.deleteThread(primaryThread.id);
    });

    expect(streamSignal?.aborted).toBe(false);
    expect(result.current.activeThreadId).toBe(primaryThread.id);
    expect(result.current.threads).toHaveLength(1);
    expect(result.current.error).toBe("删除失败");
    unmount();
  });

  it("does not override a newer task selection when deletion completes late", async () => {
    const runA = makeRun("running", { id: "run_a" });
    const runB = makeRun("running", { id: "run_b", threadId: secondaryThread.id });
    const signals = new Map<string, AbortSignal>();
    let resolveDeletion!: () => void;
    const deletion = new Promise<void>((resolve) => {
      resolveDeletion = resolve;
    });
    mocks.listThreads.mockResolvedValue([primaryThread, secondaryThread]);
    mocks.listRuns.mockImplementation(async (threadId: string) =>
      threadId === primaryThread.id ? [runA] : [runB],
    );
    mocks.getRun.mockImplementation(async (runId: string) => runId === runA.id ? runA : runB);
    mocks.runEvents.mockImplementation(async function* (
      runId: string,
      signal: AbortSignal,
    ): AsyncGenerator<AgentEvent> {
      signals.set(runId, signal);
      await new Promise<void>((resolve) => signal.addEventListener("abort", () => resolve(), { once: true }));
    });
    mocks.deleteThread.mockReturnValue(deletion);

    const { result } = renderHook(() => useAgentWorkspace());
    await waitFor(() => expect(signals.get(runA.id)).toBeDefined());

    let deletionRequest!: Promise<void>;
    act(() => {
      deletionRequest = result.current.deleteThread(primaryThread.id);
    });
    await act(async () => {
      await result.current.selectThread(secondaryThread.id);
    });
    await waitFor(() => expect(signals.get(runB.id)).toBeDefined());

    resolveDeletion();
    await act(async () => {
      await deletionRequest;
    });

    expect(result.current.activeThreadId).toBe(secondaryThread.id);
    expect(result.current.threads.map((thread) => thread.id)).toEqual([secondaryThread.id]);
    expect(signals.get(runB.id)?.aborted).toBe(false);
  });
});
