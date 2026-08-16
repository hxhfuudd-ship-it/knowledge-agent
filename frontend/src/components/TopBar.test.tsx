import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { Project, RuntimeStatus } from "../types";
import { TopBar } from "./TopBar";

afterEach(cleanup);

const runtime: RuntimeStatus = {
  agentName: "Veyrin",
  model: "test-model",
  status: "ready",
  agentReady: true,
};

const project: Project = {
  id: "prj_1",
  displayName: "Olist",
  folderName: "olist",
  rootPath: "/data/olist",
  archived: false,
  activeRevisionId: "rev_1234567890",
  scanStatus: "ready",
  fileCount: 9,
  tableCount: 8,
  rowCount: 100_000,
  warningCount: 0,
  createdAt: "2026-08-15T00:00:00Z",
  updatedAt: "2026-08-15T00:00:00Z",
};

describe("TopBar Project context", () => {
  it("shows the owning Project, revision status, and table count for a Project Thread", () => {
    render(
      <TopBar
        thread={{
          id: "thr_1",
          title: "销售趋势",
          projectId: project.id,
          createdAt: "2026-08-15T00:00:00Z",
          updatedAt: "2026-08-15T00:00:00Z",
        }}
        project={project}
        connection="online"
        runtime={runtime}
        inspectorOpen={false}
        onOpenSidebar={vi.fn()}
        onToggleInspector={vi.fn()}
      />,
    );

    expect(screen.getByText("销售趋势")).toBeInTheDocument();
    expect(screen.getByText("Olist")).toBeInTheDocument();
    expect(screen.getByText("已就绪 · 8 张表")).toBeInTheDocument();
    expect(screen.getByText("rev_123456")).toBeInTheDocument();
  });
});
