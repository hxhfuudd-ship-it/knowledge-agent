import { act, renderHook, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import type { AgentThread, Project, ProjectCatalog } from "../types";

const mocks = vi.hoisted(() => ({
  createThread: vi.fn(),
  openProject: vi.fn(),
  selectProjectFolder: vi.fn(),
}));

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

const catalog: ProjectCatalog = {
  project,
  revision: {
    id: "rev_1",
    projectId: project.id,
    status: "ready",
    engine: "duckdb",
    fileCount: 9,
    tableCount: 8,
    rowCount: 100_000,
    warningCount: 0,
  },
  tables: [],
  files: [],
  relationships: [],
  warnings: [],
};

vi.mock("../api/client", () => ({
  api: {
    getHealth: vi.fn(async () => ({ agentName: "Veyrin", model: "test", status: "ready", agentReady: true })),
    listSkills: vi.fn(async () => []),
    listThreads: vi.fn(async () => []),
    listProjects: vi.fn(async () => [project]),
    getProject: vi.fn(async () => project),
    getProjectCatalog: vi.fn(async () => catalog),
    openProject: mocks.openProject,
    createThread: mocks.createThread,
    listMessages: vi.fn(async () => []),
    listRuns: vi.fn(async () => []),
    listRunEvents: vi.fn(async () => []),
    runEvents: vi.fn(async function* () {}),
  },
}));

import { useAgentWorkspace } from "./useAgentWorkspace";

describe("useAgentWorkspace Projects", () => {
  beforeEach(() => {
    mocks.createThread.mockReset().mockImplementation(async (title: string, projectId?: string | null) => {
      const createdAt = "2026-08-15T00:02:00Z";
      return {
        id: "thr_project",
        title,
        projectId: projectId || undefined,
        createdAt,
        updatedAt: createdAt,
      } satisfies AgentThread;
    });
    mocks.openProject.mockReset().mockResolvedValue(project);
    mocks.selectProjectFolder.mockReset().mockResolvedValue("/data/olist");
    Object.defineProperty(window, "knowledgeAgentDesktop", {
      configurable: true,
      value: {
        getBackendBaseUrl: vi.fn(async () => "http://127.0.0.1:8765"),
        selectProjectFolder: mocks.selectProjectFolder,
        revealProjectFolder: vi.fn(async () => true),
      },
    });
  });

  it("opens the first Project home and loads its catalog without creating a Thread", async () => {
    const { result } = renderHook(() => useAgentWorkspace());

    await waitFor(() => expect(result.current.activeProject?.id).toBe(project.id));
    await waitFor(() => expect(result.current.activeProjectCatalog?.revision?.id).toBe("rev_1"));
    expect(result.current.activeThread).toBeNull();
    expect(mocks.createThread).not.toHaveBeenCalled();
  });

  it("creates a new Thread with the selected Project id", async () => {
    const { result } = renderHook(() => useAgentWorkspace());
    await waitFor(() => expect(result.current.activeProject?.id).toBe(project.id));

    await act(async () => {
      await result.current.createThread("分析销售趋势");
    });

    expect(mocks.createThread).toHaveBeenCalledWith("分析销售趋势", project.id);
    expect(result.current.activeThread).toMatchObject({ id: "thr_project", projectId: project.id });
  });

  it("does not mutate the API when the native folder picker is cancelled", async () => {
    mocks.selectProjectFolder.mockResolvedValueOnce(null);
    const { result } = renderHook(() => useAgentWorkspace());
    await waitFor(() => expect(result.current.booting).toBe(false));

    await act(async () => {
      await result.current.openProjectFolder();
    });

    expect(mocks.openProject).not.toHaveBeenCalled();
  });
});
