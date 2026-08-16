import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import type { Project } from "./types";
import App from "./App";

const project: Project = {
  id: "prj_1",
  displayName: "Olist",
  folderName: "olist",
  rootPath: "/data/olist",
  archived: false,
  activeRevisionId: "rev_1",
  scanStatus: "ready",
  fileCount: 9,
  tableCount: 8,
  rowCount: 100_000,
  warningCount: 0,
  createdAt: "2026-08-15T00:00:00Z",
  updatedAt: "2026-08-15T00:00:00Z",
};

const createThread = vi.fn(async () => undefined);

vi.mock("./components/Composer", () => ({ Composer: () => <div data-testid="composer" /> }));
vi.mock("./components/Conversation", () => ({ Conversation: () => <div data-testid="conversation" /> }));
vi.mock("./components/Inspector", () => ({ Inspector: () => <div /> }));
vi.mock("./components/PluginCenter", () => ({ PluginCenter: () => <div /> }));
vi.mock("./components/Sidebar", () => ({ Sidebar: () => <aside id="task-sidebar" /> }));
vi.mock("./components/TopBar", () => ({ TopBar: () => <header /> }));
vi.mock("./components/ProjectHome", () => ({
  ProjectHome: ({ onNewTask }: { onNewTask: () => void }) => (
    <section data-testid="project-home"><button type="button" onClick={onNewTask}>项目新建任务</button></section>
  ),
}));
vi.mock("./hooks/usePluginCatalog", () => ({
  usePluginCatalog: () => ({ plugins: [], marketplaces: [], loading: false }),
}));
vi.mock("./hooks/useAgentWorkspace", () => ({
  useAgentWorkspace: () => ({
    threads: [],
    projects: [project],
    activeThreadId: null,
    activeThread: null,
    activeProjectId: project.id,
    activeProject: project,
    activeProjectCatalog: null,
    projectCatalogLoading: false,
    projectAction: null,
    messages: [],
    runs: [],
    activeRun: null,
    selectedRun: null,
    connection: "online",
    runtime: { agentName: "Veyrin", model: "test", status: "ready", agentReady: true },
    booting: false,
    createThread,
    selectThread: vi.fn(),
    selectProject: vi.fn(),
    selectRun: vi.fn(),
    renameThread: vi.fn(),
    deleteThread: vi.fn(),
    renameProject: vi.fn(),
    archiveProject: vi.fn(),
    openProjectFolder: vi.fn(),
    rescanProject: vi.fn(),
    revealProject: vi.fn(),
    relocateProject: vi.fn(),
    refreshRuntime: vi.fn(),
    reconnect: vi.fn(),
    sendMessage: vi.fn(),
    retryRun: vi.fn(),
    resolveApproval: vi.fn(),
    reconcileToolIntent: vi.fn(),
    downloadArtifact: vi.fn(),
    cancelRun: vi.fn(),
  }),
}));

describe("Project view routing", () => {
  it("opens the initial Project home and stays in chat while its new Thread is being created", async () => {
    render(<App />);

    await waitFor(() => expect(screen.getByTestId("project-home")).toBeInTheDocument());
    fireEvent.click(screen.getByRole("button", { name: "项目新建任务" }));

    expect(createThread).toHaveBeenCalledWith("新任务", project.id);
    expect(screen.getByTestId("conversation")).toBeInTheDocument();
    expect(screen.getByTestId("composer")).toBeInTheDocument();
  });
});
