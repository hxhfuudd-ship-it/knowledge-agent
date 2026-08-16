import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { AgentRun } from "../types";
import { Inspector } from "./Inspector";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

const run: AgentRun = {
  id: "run_1",
  threadId: "thread_1",
  status: "failed",
  createdAt: "2026-08-10T00:00:00.000Z",
  error: "Connection error: api.internal.example",
  steps: [{ id: "step_1", label: "检索知识", detail: "找到 1 条记录", status: "failed" }],
  toolCalls: [
    {
      id: "tool_1",
      name: "python_exec",
      status: "waiting_approval",
      input: { code: "print('ok')" },
      policy: { riskLevel: "high", readOnly: false, permissionAllowed: true },
    },
  ],
  sources: [{ id: "source_1", title: "业务规则", excerpt: "复购规则说明" }],
  artifacts: [{ id: "artifact_1", title: "销售趋势", type: "chart", preview: "趋势图预览" }],
  approvals: [],
};

function renderInspector(onClose = vi.fn(), overrides: Partial<React.ComponentProps<typeof Inspector>> = {}) {
  render(
    <Inspector
      open
      run={run}
      runs={[run]}
      selectedRunId={run.id}
      onSelectRun={vi.fn()}
      onDownloadArtifact={vi.fn(async () => undefined)}
      onClose={onClose}
      {...overrides}
    />,
  );
  return onClose;
}

describe("Inspector interaction", () => {
  it("closes with Escape", () => {
    const onClose = renderInspector();
    fireEvent.keyDown(document, { key: "Escape" });
    expect(onClose).toHaveBeenCalledTimes(1);
  });

  it("closes the desktop panel with Escape while focus stays outside", () => {
    vi.stubGlobal("matchMedia", vi.fn(() => ({
      matches: false,
      addEventListener: vi.fn(),
      removeEventListener: vi.fn(),
    })));
    const opener = document.createElement("button");
    document.body.appendChild(opener);
    opener.focus();
    const onClose = renderInspector();

    fireEvent.keyDown(document, { key: "Escape" });

    expect(onClose).toHaveBeenCalledTimes(1);
    opener.remove();
  });

  it("keeps the desktop panel open when a higher-priority menu owns Escape", () => {
    vi.stubGlobal("matchMedia", vi.fn(() => ({
      matches: false,
      addEventListener: vi.fn(),
      removeEventListener: vi.fn(),
    })));
    const menu = document.createElement("div");
    menu.setAttribute("role", "menu");
    document.body.appendChild(menu);
    const onClose = renderInspector();

    fireEvent.keyDown(document, { key: "Escape" });

    expect(onClose).not.toHaveBeenCalled();
    menu.remove();
  });

  it("implements keyboard-accessible tabs", () => {
    renderInspector();
    const timeline = screen.getByRole("tab", { name: "运行" });
    const sources = screen.getByRole("tab", { name: /^来源/ });

    expect(timeline).toHaveAttribute("aria-selected", "true");
    fireEvent.keyDown(timeline, { key: "ArrowRight" });

    expect(sources).toHaveAttribute("aria-selected", "true");
    expect(screen.getByRole("tabpanel")).toHaveAttribute("aria-labelledby", "inspector-tab-sources");
  });

  it("keeps the full run details in the Inspector", () => {
    renderInspector();

    expect(screen.getByLabelText("运行错误详情")).toHaveTextContent("Connection error: api.internal.example");
    expect(screen.getByText("检索知识")).toBeInTheDocument();
    expect(screen.getByText("python_exec")).toBeInTheDocument();
    expect(screen.getByText("等待确认")).toBeInTheDocument();
    fireEvent.click(screen.getByText("python_exec"));
    expect(screen.getByText(/print\('ok'\)/)).toBeInTheDocument();
    expect(screen.getByText("high")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("tab", { name: /来源/ }));
    expect(screen.getByText("业务规则")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("tab", { name: /产物/ }));
    expect(screen.getByText("销售趋势")).toBeInTheDocument();
  });

  it("shows recovery controls for an effect-unknown Tool intent", async () => {
    const onReconcileToolIntent = vi.fn(async () => undefined);
    const recoveryRun: AgentRun = {
      ...run,
      toolIntents: [{
        id: "intent_1",
        runId: run.id,
        toolCallId: "tool_1",
        toolName: "send_email",
        state: "effect_unknown",
        needsReconciliation: true,
        arguments: { to: "ops@example.com" },
      }],
    };
    renderInspector(vi.fn(), {
      run: recoveryRun,
      runs: [recoveryRun],
      onReconcileToolIntent,
    });

    expect(screen.getByText("待核对的工具效果")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "未执行" }));
    await waitFor(() => expect(onReconcileToolIntent).toHaveBeenCalledWith(
      recoveryRun.toolIntents![0],
      "not_applied",
    ));
  });
});
