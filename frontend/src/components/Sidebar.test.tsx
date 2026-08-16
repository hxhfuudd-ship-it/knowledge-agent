import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { AgentThread, Project, RuntimeStatus } from "../types";
import { Sidebar } from "./Sidebar";

afterEach(cleanup);

const runtime: RuntimeStatus = {
  agentName: "Veyrin",
  model: "test-model",
  provider: "test",
  status: "ready",
  agentReady: true,
};

const threads: AgentThread[] = [
  {
    id: "thread-1",
    title: "销售分析",
    preview: "分析最近一个季度",
    createdAt: "2026-08-09T00:00:00Z",
    updatedAt: "2026-08-09T00:00:00Z",
  },
];

const project: Project = {
  id: "project-1",
  displayName: "Olist 电商数据",
  folderName: "olist",
  rootPath: "/data/olist",
  archived: false,
  activeRevisionId: "revision-1",
  scanStatus: "ready",
  fileCount: 9,
  tableCount: 8,
  rowCount: 100_000,
  warningCount: 0,
  createdAt: "2026-08-15T00:00:00Z",
  updatedAt: "2026-08-15T00:00:00Z",
};

describe("Sidebar destructive actions", () => {
  it("renders the Veyrin mark and product tagline", () => {
    const { container } = render(
      <Sidebar
        threads={[]}
        projects={[]}
        activeThreadId={null}
        connection="online"
        runtime={runtime}
        mobileOpen={false}
        onCloseMobile={vi.fn()}
        onSelect={vi.fn()}
        onCreate={vi.fn()}
        onRename={vi.fn()}
        onDelete={vi.fn()}
      />,
    );

    expect(container.querySelector(".sidebar__brand strong")).toHaveTextContent("Veyrin");
    expect(screen.getByText("Clarity, with a trail.")).toBeInTheDocument();
    expect(container.querySelector(".sidebar__brand .brand-mark svg")).not.toBeNull();
  });

  it("groups Project Threads under their folder above unscoped Recent Threads", () => {
    const projectThread = { ...threads[0], id: "project-thread", projectId: project.id };
    render(
      <Sidebar
        threads={[projectThread, threads[0]]}
        projects={[project]}
        activeThreadId={null}
        activeProjectId={project.id}
        connection="online"
        runtime={runtime}
        mobileOpen={false}
        activeView="project"
        onCloseMobile={vi.fn()}
        onSelect={vi.fn()}
        onCreate={vi.fn()}
        onRename={vi.fn()}
        onDelete={vi.fn()}
      />,
    );

    const projectHeading = screen.getByRole("heading", { name: "项目" });
    const recentHeading = screen.getByRole("heading", { name: "最近" });
    expect(projectHeading.compareDocumentPosition(recentHeading) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(screen.getByRole("group", { name: "Olist 电商数据 的任务" })).toHaveTextContent("销售分析");
  });

  it("collapses and expands the Projects section without hiding Recent Threads", () => {
    render(
      <Sidebar
        threads={threads}
        projects={[project]}
        activeThreadId={null}
        connection="online"
        runtime={runtime}
        mobileOpen={false}
        onCloseMobile={vi.fn()}
        onSelect={vi.fn()}
        onCreate={vi.fn()}
        onRename={vi.fn()}
        onDelete={vi.fn()}
      />,
    );

    const collapseProjects = screen.getByRole("button", { name: "收起项目" });
    expect(collapseProjects).toHaveAttribute("aria-expanded", "true");
    expect(collapseProjects).toHaveAttribute("aria-controls", "sidebar-projects-content");

    fireEvent.click(collapseProjects);

    expect(screen.queryByTitle(/\/data\/olist/)).toBeNull();
    expect(screen.getByText("销售分析")).toBeInTheDocument();

    const expandProjects = screen.getByRole("button", { name: "展开项目" });
    expect(expandProjects).toHaveAttribute("aria-expanded", "false");
    fireEvent.click(expandProjects);
    expect(screen.getByTitle(/\/data\/olist/)).toBeInTheDocument();
  });

  it("collapses Recent independently from Projects", () => {
    render(
      <Sidebar
        threads={threads}
        projects={[project]}
        activeThreadId={null}
        connection="online"
        runtime={runtime}
        mobileOpen={false}
        onCloseMobile={vi.fn()}
        onSelect={vi.fn()}
        onCreate={vi.fn()}
        onRename={vi.fn()}
        onDelete={vi.fn()}
      />,
    );

    const collapseRecent = screen.getByRole("button", { name: "收起最近" });
    expect(collapseRecent).toHaveAttribute("aria-controls", "sidebar-recent-content");
    fireEvent.click(collapseRecent);

    expect(screen.queryByText("销售分析")).toBeNull();
    expect(screen.getByTitle(/\/data\/olist/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "展开最近" })).toHaveAttribute("aria-expanded", "false");
  });

  it("temporarily reveals matching collapsed sections while searching and restores their preferences", async () => {
    const projectThread = {
      ...threads[0],
      id: "project-thread",
      title: "项目销售分析",
      projectId: project.id,
    };
    const recentThread = { ...threads[0], title: "最近销售分析" };
    render(
      <Sidebar
        threads={[projectThread, recentThread]}
        projects={[project]}
        activeThreadId={null}
        connection="online"
        runtime={runtime}
        mobileOpen={false}
        onCloseMobile={vi.fn()}
        onSelect={vi.fn()}
        onCreate={vi.fn()}
        onRename={vi.fn()}
        onDelete={vi.fn()}
      />,
    );

    fireEvent.click(screen.getByRole("button", { name: "收起项目" }));
    fireEvent.click(screen.getByRole("button", { name: "收起最近" }));
    fireEvent.click(screen.getByRole("button", { name: "搜索任务" }));
    const search = screen.getByRole("searchbox", { name: "搜索任务" });
    await waitFor(() => expect(search).toHaveFocus());
    fireEvent.change(search, { target: { value: "销售分析" } });

    expect(screen.getByTitle(/\/data\/olist/)).toBeInTheDocument();
    expect(screen.getByText("项目销售分析")).toBeInTheDocument();
    expect(screen.getByText("最近销售分析")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "收起项目" })).toHaveAttribute("aria-expanded", "true");
    expect(screen.getByRole("button", { name: "收起最近" })).toHaveAttribute("aria-expanded", "true");

    fireEvent.change(search, { target: { value: "" } });

    expect(screen.queryByTitle(/\/data\/olist/)).toBeNull();
    expect(screen.queryByText("项目销售分析")).toBeNull();
    expect(screen.queryByText("最近销售分析")).toBeNull();
    expect(screen.getByRole("button", { name: "展开项目" })).toHaveAttribute("aria-expanded", "false");
    expect(screen.getByRole("button", { name: "展开最近" })).toHaveAttribute("aria-expanded", "false");
  });

  it("selects and expands a Project independently from its child Threads", () => {
    const onSelectProject = vi.fn();
    const projectThread = { ...threads[0], id: "project-thread", projectId: project.id };
    render(
      <Sidebar
        threads={[projectThread]}
        projects={[project]}
        activeThreadId={null}
        connection="online"
        runtime={runtime}
        mobileOpen={false}
        onCloseMobile={vi.fn()}
        onSelect={vi.fn()}
        onSelectProject={onSelectProject}
        onCreate={vi.fn()}
        onRename={vi.fn()}
        onDelete={vi.fn()}
      />,
    );

    const projectSelect = screen.getByTitle(/\/data\/olist/);
    fireEvent.click(projectSelect);
    expect(onSelectProject).toHaveBeenCalledWith(project.id);
    fireEvent.click(screen.getByRole("button", { name: "收起 Olist 电商数据" }));
    expect(screen.queryByRole("group", { name: "Olist 电商数据 的任务" })).toBeNull();
    fireEvent.keyDown(projectSelect, { key: "ArrowRight" });
    expect(screen.getByRole("group", { name: "Olist 电商数据 的任务" })).toBeInTheDocument();
  });

  it("keeps a matching child Thread visible under its Project while searching", async () => {
    const projectThread = { ...threads[0], id: "project-thread", projectId: project.id };
    render(
      <Sidebar
        threads={[projectThread]}
        projects={[project]}
        activeThreadId={null}
        connection="online"
        runtime={runtime}
        mobileOpen={false}
        onCloseMobile={vi.fn()}
        onSelect={vi.fn()}
        onCreate={vi.fn()}
        onRename={vi.fn()}
        onDelete={vi.fn()}
      />,
    );

    fireEvent.click(screen.getByRole("button", { name: "收起 Olist 电商数据" }));
    fireEvent.click(screen.getByRole("button", { name: "搜索任务" }));
    const search = screen.getByRole("searchbox", { name: "搜索任务" });
    await waitFor(() => expect(search).toHaveFocus());
    fireEvent.change(search, { target: { value: "最近一个季度" } });

    expect(screen.getByRole("group", { name: "Olist 电商数据 的任务" })).toHaveTextContent("销售分析");
  });

  it("opens a folder and exposes Project lifecycle actions", () => {
    const onOpenProject = vi.fn();
    const onRescanProject = vi.fn();
    const onRevealProject = vi.fn();
    render(
      <Sidebar
        threads={[]}
        projects={[project]}
        activeThreadId={null}
        connection="online"
        runtime={runtime}
        mobileOpen={false}
        onCloseMobile={vi.fn()}
        onSelect={vi.fn()}
        onCreate={vi.fn()}
        onRename={vi.fn()}
        onDelete={vi.fn()}
        onOpenProject={onOpenProject}
        onRescanProject={onRescanProject}
        onRevealProject={onRevealProject}
      />,
    );

    fireEvent.click(screen.getByRole("button", { name: "打开项目文件夹" }));
    expect(onOpenProject).toHaveBeenCalledOnce();
    fireEvent.click(screen.getByRole("button", { name: "管理项目 Olist 电商数据" }));
    fireEvent.click(screen.getByRole("menuitem", { name: "重新扫描数据" }));
    expect(onRescanProject).toHaveBeenCalledWith(project.id);
    fireEvent.click(screen.getByRole("button", { name: "管理项目 Olist 电商数据" }));
    fireEvent.click(screen.getByRole("menuitem", { name: "在 Finder 中显示" }));
    expect(onRevealProject).toHaveBeenCalledWith(project.id);
  });

  it("reserves a dedicated desktop titlebar above the sidebar content", () => {
    const { container } = render(
      <Sidebar
        threads={threads}
        activeThreadId="thread-1"
        connection="online"
        runtime={runtime}
        mobileOpen={false}
        onCloseMobile={vi.fn()}
        onSelect={vi.fn()}
        onCreate={vi.fn()}
        onRename={vi.fn()}
        onDelete={vi.fn()}
      />,
    );

    expect(container.querySelector(".sidebar__titlebar")).toHaveAttribute("aria-hidden", "true");
  });

  it("supports an expandable task search", async () => {
    render(
      <Sidebar
        threads={threads}
        activeThreadId="thread-1"
        connection="online"
        runtime={runtime}
        mobileOpen={false}
        onCloseMobile={vi.fn()}
        onSelect={vi.fn()}
        onCreate={vi.fn()}
        onRename={vi.fn()}
        onDelete={vi.fn()}
      />,
    );

    fireEvent.click(screen.getByRole("button", { name: "搜索任务" }));
    const search = screen.getByRole("searchbox", { name: "搜索任务" });
    await waitFor(() => expect(search).toHaveFocus());
    expect(search).toHaveAttribute("tabindex", "0");
  });

  it("opens the Plugin Center from the primary navigation", () => {
    const onOpenPlugins = vi.fn();
    render(
      <Sidebar
        threads={threads}
        activeThreadId="thread-1"
        connection="online"
        runtime={runtime}
        mobileOpen={false}
        activeView="chat"
        onCloseMobile={vi.fn()}
        onSelect={vi.fn()}
        onCreate={vi.fn()}
        onRename={vi.fn()}
        onDelete={vi.fn()}
        onOpenPlugins={onOpenPlugins}
      />,
    );

    fireEvent.click(screen.getByRole("button", { name: "插件" }));
    expect(onOpenPlugins).toHaveBeenCalledTimes(1);
  });

  it("requires confirmation before deleting a durable task", () => {
    const onDelete = vi.fn();
    render(
      <Sidebar
        threads={threads}
        activeThreadId="thread-1"
        connection="online"
        runtime={runtime}
        mobileOpen={false}
        onCloseMobile={vi.fn()}
        onSelect={vi.fn()}
        onCreate={vi.fn()}
        onRename={vi.fn()}
        onDelete={onDelete}
      />,
    );

    fireEvent.click(screen.getByRole("button", { name: "管理 销售分析" }));
    const menu = screen.getByRole("menu", { name: "管理 销售分析" });
    expect(menu.parentElement).toBe(document.body);
    fireEvent.click(screen.getByRole("menuitem", { name: "删除" }));

    expect(screen.getByRole("dialog")).toHaveTextContent("删除这个任务？");
    expect(onDelete).not.toHaveBeenCalled();

    fireEvent.click(screen.getByRole("button", { name: /永久删除/ }));
    expect(onDelete).toHaveBeenCalledWith("thread-1");
    expect(screen.queryByRole("dialog")).toBeNull();
  });

  it("closes a task menu before closing the mobile sidebar", () => {
    const onCloseMobile = vi.fn();
    render(
      <Sidebar
        threads={threads}
        activeThreadId="thread-1"
        connection="online"
        runtime={runtime}
        mobileOpen
        onCloseMobile={onCloseMobile}
        onSelect={vi.fn()}
        onCreate={vi.fn()}
        onRename={vi.fn()}
        onDelete={vi.fn()}
      />,
    );

    fireEvent.click(screen.getByRole("button", { name: "管理 销售分析" }));
    fireEvent.keyDown(document, { key: "Escape" });

    expect(screen.queryByRole("menu")).toBeNull();
    expect(onCloseMobile).not.toHaveBeenCalled();
  });

  it("restores focus to the task menu trigger after cancelling deletion", async () => {
    render(
      <Sidebar
        threads={threads}
        activeThreadId="thread-1"
        connection="online"
        runtime={runtime}
        mobileOpen={false}
        onCloseMobile={vi.fn()}
        onSelect={vi.fn()}
        onCreate={vi.fn()}
        onRename={vi.fn()}
        onDelete={vi.fn()}
      />,
    );

    const trigger = screen.getByRole("button", { name: "管理 销售分析" });
    fireEvent.click(trigger);
    fireEvent.click(screen.getByRole("menuitem", { name: "删除" }));
    fireEvent.click(screen.getByRole("button", { name: "取消" }));

    await waitFor(() => expect(trigger).toHaveFocus());
  });

  it("makes the runtime status card an actionable health check", () => {
    const onRefreshRuntime = vi.fn();
    render(
      <Sidebar
        threads={threads}
        activeThreadId="thread-1"
        connection="online"
        runtime={runtime}
        mobileOpen={false}
        onCloseMobile={vi.fn()}
        onSelect={vi.fn()}
        onCreate={vi.fn()}
        onRename={vi.fn()}
        onDelete={vi.fn()}
        onRefreshRuntime={onRefreshRuntime}
      />,
    );

    fireEvent.click(screen.getByRole("button", { name: "重新检测 Agent 服务" }));
    expect(onRefreshRuntime).toHaveBeenCalledTimes(1);
  });

  it("traps mobile focus and closes with Escape", async () => {
    const opener = document.createElement("button");
    opener.setAttribute("aria-label", "打开任务侧栏");
    document.body.appendChild(opener);
    opener.focus();
    const onCloseMobile = vi.fn();
    const { rerender } = render(
      <Sidebar
        threads={threads}
        activeThreadId="thread-1"
        connection="online"
        runtime={runtime}
        mobileOpen
        onCloseMobile={onCloseMobile}
        onSelect={vi.fn()}
        onCreate={vi.fn()}
        onRename={vi.fn()}
        onDelete={vi.fn()}
      />,
    );

    await waitFor(() => expect(screen.getByRole("button", { name: "关闭侧栏" })).toHaveFocus());
    fireEvent.keyDown(document, { key: "Escape" });
    expect(onCloseMobile).toHaveBeenCalledTimes(1);
    rerender(
      <Sidebar
        threads={threads}
        activeThreadId="thread-1"
        connection="online"
        runtime={runtime}
        mobileOpen={false}
        onCloseMobile={onCloseMobile}
        onSelect={vi.fn()}
        onCreate={vi.fn()}
        onRename={vi.fn()}
        onDelete={vi.fn()}
      />,
    );
    expect(opener).toHaveFocus();
    opener.remove();
  });
});
