import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { AgentRun } from "../types";
import { RunActivity } from "./RunActivity";

afterEach(cleanup);

function makeRun(): AgentRun {
  return {
    id: "run_1",
    threadId: "thread_1",
    status: "waiting_approval",
    createdAt: "2026-08-09T00:00:00.000Z",
    startedAt: "2026-08-09T00:00:00.000Z",
    completedAt: "2026-08-09T00:00:02.000Z",
    steps: [
      { id: "step_1", label: "已分析请求", detail: "完整步骤详情", status: "completed" },
      { id: "step_2", label: "正在执行受保护工具", status: "waiting" },
    ],
    toolCalls: [
      { id: "call_0", name: "csv_import", status: "completed", output: "历史工具输出" },
      { id: "call_1", name: "python_exec", status: "waiting_approval" },
    ],
    sources: [],
    artifacts: [],
    approvals: [
      {
        id: "approval_1",
        runId: "run_1",
        toolName: "python_exec",
        reason: "需要确认",
        riskLevel: "high",
        status: "pending",
      },
      {
        id: "approval_2",
        runId: "run_1",
        toolName: "csv_import",
        reason: "需要确认",
        riskLevel: "high",
        status: "pending",
      },
    ],
  };
}

function renderRun(run = makeRun(), overrides: Partial<React.ComponentProps<typeof RunActivity>> = {}) {
  const props = {
    run,
    onInspect: vi.fn(),
    onRetry: vi.fn(async () => undefined),
    onResolveApproval: vi.fn(async () => undefined),
    ...overrides,
  };
  return { ...render(<RunActivity {...props} />), props };
}

describe("RunActivity summary", () => {
  it("shows the pending approval count before tool and duration metadata", () => {
    const { container } = render(<RunActivity {...renderRunProps(makeRun())} />);

    expect(container.querySelector(".run-activity__title")).toHaveTextContent("等待确认");
    expect(container.querySelector(".run-activity__meta")).toHaveTextContent(
      "2 项待确认 · 2 个工具 · 2.0 s",
    );
  });

  it("keeps only the current action and approvals in the conversation card", () => {
    const onResolveApproval = vi.fn(async () => undefined);
    const { container } = renderRun(makeRun(), { onResolveApproval });
    const card = container.querySelector(".run-activity");
    expect(card).not.toBeNull();
    const activity = within(card as HTMLElement);

    expect(activity.getByLabelText("当前动作")).toHaveTextContent("等待确认python_exec");
    expect(activity.queryByText("已分析请求")).not.toBeInTheDocument();
    expect(activity.queryByText("完整步骤详情")).not.toBeInTheDocument();
    expect(activity.queryByText("历史工具输出")).not.toBeInTheDocument();
    expect(activity.getByRole("button", { name: "在 Inspector 中查看完整运行" })).toBeInTheDocument();

    fireEvent.click(activity.getAllByRole("button", { name: /仅允许这次/ })[0]);
    expect(onResolveApproval).toHaveBeenCalledWith(makeRun().approvals[0], "approve");
  });

  it("collapses a completed run by default and opens the Inspector from its summary", () => {
    const run = { ...makeRun(), status: "completed" as const, approvals: [] };
    const onInspect = vi.fn();
    renderRun(run, { onInspect });

    expect(screen.queryByRole("button", { name: "在 Inspector 中查看完整运行" })).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: /运行完成/ }));
    fireEvent.click(screen.getByRole("button", { name: "在 Inspector 中查看完整运行" }));
    expect(onInspect).toHaveBeenCalledOnce();
  });

  it("shows an error summary and retries failed runs", async () => {
    const run = { ...makeRun(), status: "failed" as const, approvals: [], error: "Connection error: api.internal.example" };
    const onRetry = vi.fn(async () => undefined);
    renderRun(run, { onRetry });

    expect(screen.getByText("模型连接失败，请检查网络、代理和模型服务地址后重试。")).toBeInTheDocument();
    expect(screen.queryByText("Connection error: api.internal.example")).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "重试" }));
    await waitFor(() => expect(onRetry).toHaveBeenCalledOnce());
  });

  it("shows an effect-unknown recovery card and prevents duplicate reconciliation", async () => {
    const onReconcileToolIntent = vi.fn(async () => undefined);
    const intent = {
      id: "intent_1",
      runId: "run_1",
      toolCallId: "call_1",
      toolName: "send_email",
      state: "effect_unknown",
      needsReconciliation: true,
      arguments: { to: "ops@example.com" },
    };
    renderRun({
      ...makeRun(),
      status: "failed",
      approvals: [],
      toolIntents: [intent],
    }, { onReconcileToolIntent });

    expect(screen.getByRole("region", { name: "待核对工具 send_email" })).toBeInTheDocument();
    const applied = screen.getByRole("button", { name: "已执行" });
    fireEvent.click(applied);
    fireEvent.click(applied);

    await waitFor(() => expect(onReconcileToolIntent).toHaveBeenCalledTimes(1));
    expect(onReconcileToolIntent).toHaveBeenCalledWith(intent, "applied");
  });

  it("automatically collapses when a running run completes", () => {
    const activeRun = { ...makeRun(), status: "running" as const, approvals: [] };
    const props = renderRunProps(activeRun);
    const { rerender } = render(<RunActivity {...props} />);

    expect(screen.getByRole("button", { name: "在 Inspector 中查看完整运行" })).toBeInTheDocument();
    rerender(<RunActivity {...props} run={{ ...activeRun, status: "completed" }} />);
    expect(screen.queryByRole("button", { name: "在 Inspector 中查看完整运行" })).not.toBeInTheDocument();
  });
});

function renderRunProps(run: AgentRun): React.ComponentProps<typeof RunActivity> {
  return {
    run,
    onInspect: vi.fn(),
    onRetry: vi.fn(async () => undefined),
    onResolveApproval: vi.fn(async () => undefined),
  };
}
