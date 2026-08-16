import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { Project, ProjectCatalog } from "../types";
import { ProjectHome } from "./ProjectHome";

afterEach(cleanup);

const project: Project = {
  id: "prj_1",
  displayName: "Olist 电商数据",
  folderName: "olist",
  rootPath: "/data/olist",
  archived: false,
  activeRevisionId: "rev_20260815",
  scanStatus: "ready_with_warnings",
  fileCount: 9,
  tableCount: 1,
  rowCount: 10,
  warningCount: 1,
  createdAt: "2026-08-15T00:00:00Z",
  updatedAt: "2026-08-15T00:00:00Z",
};

const catalog: ProjectCatalog = {
  project,
  revision: {
    id: "rev_20260815",
    projectId: project.id,
    status: "ready_with_warnings",
    engine: "duckdb",
    fileCount: 9,
    tableCount: 1,
    rowCount: 10,
    warningCount: 1,
  },
  tables: [{
    name: "orders",
    sourceFile: "orders.csv",
    rowCount: 10,
    columnCount: 2,
    profile: {},
    primaryKeyCandidates: ["order_id"],
    columns: [
      { name: "order_id", sourceName: "order_id", sqlName: "order_id", type: "VARCHAR", nullRate: 0, approximateDistinctCount: 10 },
      { name: "customer_id", sourceName: "customer_id", sqlName: "customer_id", type: "VARCHAR", nullRate: 0.1, approximateDistinctCount: 8 },
    ],
    preview: { columns: ["order_id", "customer_id"], rows: [["o1", "c1"]] },
  }],
  files: [{ relativePath: "broken.csv", format: "csv", importStatus: "failed", error: "CSV 解析失败" }],
  relationships: [{
    leftTable: "orders",
    leftColumn: "customer_id",
    rightTable: "customers",
    rightColumn: "customer_id",
    confidence: 0.92,
    inferred: true,
  }],
  warnings: [],
};

describe("ProjectHome", () => {
  it("shows the revision catalog and expands a bounded table detail", () => {
    render(
      <ProjectHome
        project={project}
        catalog={catalog}
        onNewTask={vi.fn()}
        onRescan={vi.fn()}
        onReveal={vi.fn()}
        onRelocate={vi.fn()}
      />,
    );

    expect(screen.getByRole("heading", { name: "Olist 电商数据" })).toBeInTheDocument();
    expect(screen.getByText("已就绪，有警告")).toBeInTheDocument();
    expect(screen.getByText("orders.csv")).toBeInTheDocument();
    expect(screen.getByText("可能的表关系")).toBeInTheDocument();
    expect(screen.getByText("broken.csv")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: /orders/ }));
    expect(screen.getByRole("table", { name: "orders 字段" })).toHaveTextContent("customer_id");
    expect(screen.getByRole("table", { name: "orders 字段" })).toHaveTextContent("10.0%");
    expect(screen.getByText("o1")).toBeInTheDocument();
  });

  it("keeps Project actions wired without turning the folder into an attachment", () => {
    const onNewTask = vi.fn();
    const onRescan = vi.fn();
    const onReveal = vi.fn();
    render(
      <ProjectHome
        project={project}
        catalog={catalog}
        onNewTask={onNewTask}
        onRescan={onRescan}
        onReveal={onReveal}
        onRelocate={vi.fn()}
      />,
    );

    fireEvent.click(screen.getByRole("button", { name: "新建任务" }));
    fireEvent.click(screen.getByRole("button", { name: "重新扫描" }));
    fireEvent.click(screen.getAllByRole("button", { name: "在 Finder 中显示" })[0]);
    expect(onNewTask).toHaveBeenCalledOnce();
    expect(onRescan).toHaveBeenCalledOnce();
    expect(onReveal).toHaveBeenCalledOnce();
  });

  it("shows progressive scanning state before the first catalog exists", () => {
    render(
      <ProjectHome
        project={{ ...project, scanStatus: "scanning", activeRevisionId: undefined, tableCount: 0, rowCount: 0 }}
        catalog={null}
        loading
        onNewTask={vi.fn()}
        onRescan={vi.fn()}
        onReveal={vi.fn()}
        onRelocate={vi.fn()}
      />,
    );

    expect(screen.getByText("正在建立数据目录")).toBeInTheDocument();
    expect(screen.getByText("你可以离开这个页面，扫描会在后台继续。")).toBeInTheDocument();
  });
});
