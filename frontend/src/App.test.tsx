import { fireEvent, render, screen } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import App from "./App";

vi.mock("./components/Composer", () => ({ Composer: () => <div /> }));
vi.mock("./components/Conversation", () => ({ Conversation: () => <div /> }));
vi.mock("./components/Inspector", () => ({ Inspector: () => <div /> }));
vi.mock("./components/Sidebar", () => ({ Sidebar: () => <aside id="task-sidebar" /> }));
vi.mock("./components/TopBar", () => ({ TopBar: () => <header /> }));
vi.mock("./hooks/useAgentWorkspace", () => ({
  useAgentWorkspace: () => ({
    threads: [],
    activeThreadId: null,
    activeThread: null,
    messages: [],
    runs: [],
    activeRun: null,
    selectedRun: null,
    connection: "online",
    runtime: {
      agentName: "Veyrin",
      model: "test-model",
      status: "ready",
      agentReady: true,
    },
    booting: false,
    createThread: vi.fn(),
    selectThread: vi.fn(),
    selectRun: vi.fn(),
    renameThread: vi.fn(),
    deleteThread: vi.fn(),
    refreshRuntime: vi.fn(),
    reconnect: vi.fn(),
    sendMessage: vi.fn(),
    retryRun: vi.fn(),
    resolveApproval: vi.fn(),
    downloadArtifact: vi.fn(),
    cancelRun: vi.fn(),
  }),
}));

describe("desktop sidebar toggle", () => {
  beforeEach(() => {
    Object.defineProperty(window, "localStorage", {
      configurable: true,
      value: {
        getItem: vi.fn(() => null),
        setItem: vi.fn(),
      },
    });
    Object.defineProperty(window, "knowledgeAgentDesktop", {
      configurable: true,
      value: {},
    });
  });

  it("uses the same fixed control to close and reopen the sidebar", () => {
    const { container } = render(<App />);
    const toggle = screen.getByRole("button", { name: "收起侧栏" });

    expect(toggle).toHaveAttribute("aria-expanded", "true");
    expect(container.firstElementChild).not.toHaveClass("app-shell--sidebar-collapsed");

    fireEvent.click(toggle);

    const reopen = screen.getByRole("button", { name: "打开任务侧栏" });
    expect(reopen).toBe(toggle);
    expect(reopen).toHaveAttribute("aria-expanded", "false");
    expect(container.firstElementChild).toHaveClass("app-shell--sidebar-collapsed");

    fireEvent.click(reopen);

    expect(screen.getByRole("button", { name: "收起侧栏" })).toBe(toggle);
    expect(container.firstElementChild).not.toHaveClass("app-shell--sidebar-collapsed");
  });
});
