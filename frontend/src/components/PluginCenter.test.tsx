import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { PluginSummary } from "../types";
import { PluginCenter } from "./PluginCenter";

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

const plugin: PluginSummary = {
  id: "data-analyst@builtin",
  name: "data-analyst",
  displayName: "数据分析工具包",
  description: "查询、分析、可视化并输出可追溯的数据报告。",
  shortDescription: "标准数据分析能力",
  developer: "Veyrin",
  category: "Productivity",
  version: "0.1.0",
  origin: "bundled",
  installed: true,
  enabled: true,
  builtIn: true,
  uninstallable: false,
  skillCount: 4,
  skills: [
    {
      name: "query-data",
      displayName: "查询数据",
      description: "用只读 SQL 查询数据。",
      allowedTools: ["sql_query"],
    },
  ],
};

function renderCenter(overrides: Partial<React.ComponentProps<typeof PluginCenter>> = {}) {
  const props: React.ComponentProps<typeof PluginCenter> = {
    plugins: [plugin],
    marketplaces: [],
    selectedPlugin: null,
    loading: false,
    detailLoading: false,
    busyKey: null,
    error: null,
    onRefresh: vi.fn(async () => undefined),
    onSelect: vi.fn(async () => undefined),
    onCloseDetail: vi.fn(),
    onInstall: vi.fn(async () => undefined),
    onEnable: vi.fn(async () => undefined),
    onDisable: vi.fn(async () => undefined),
    onUninstall: vi.fn(async () => undefined),
    onClearError: vi.fn(),
    ...overrides,
  };
  return { ...render(<PluginCenter {...props} />), props };
}

describe("PluginCenter", () => {
  it("shows real installed Plugins without a separate Skill navigation page", () => {
    renderCenter();

    expect(screen.getByRole("heading", { name: "Plugins" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "查看插件 数据分析工具包" })).toBeInTheDocument();
    expect(screen.queryByRole("tab", { name: "Skills" })).toBeNull();
  });

  it("searches Plugin metadata and bundled Skill names", () => {
    renderCenter();
    const search = screen.getByRole("searchbox", { name: "搜索插件" });

    fireEvent.change(search, { target: { value: "query-data" } });
    expect(screen.getByRole("button", { name: "查看插件 数据分析工具包" })).toBeInTheDocument();

    fireEvent.change(search, { target: { value: "not-present" } });
    expect(screen.getByText("没有匹配的插件")).toBeInTheDocument();
  });

  it("renders an honest public Marketplace empty state", () => {
    renderCenter();
    fireEvent.click(screen.getByRole("tab", { name: "公开" }));

    expect(screen.getByText("还没有公开 Marketplace")).toBeInTheDocument();
    expect(screen.queryByText("Featured demo")).toBeNull();
  });

  it("shows Plugin Skills in detail and uses explicit enable or disable controls", async () => {
    const onDisable = vi.fn(async () => undefined);
    const { rerender, props } = renderCenter({ selectedPlugin: plugin, onDisable });

    expect(screen.getByRole("dialog", { name: "数据分析工具包" })).toBeInTheDocument();
    expect(screen.getByText("query-data")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "停用" }));
    await waitFor(() => expect(onDisable).toHaveBeenCalledWith(plugin));

    rerender(<PluginCenter {...props} selectedPlugin={{ ...plugin, enabled: false }} />);
    expect(screen.getByRole("button", { name: "启用" })).toBeInTheDocument();
  });

  it("accepts a GitHub URL from the Add dialog", async () => {
    const onInstall = vi.fn(async () => undefined);
    renderCenter({ onInstall });

    fireEvent.click(screen.getByRole("button", { name: "添加" }));
    const input = screen.getByPlaceholderText(/github.com\/owner\/plugin/);
    fireEvent.change(input, { target: { value: "https://github.com/example/plugin" } });
    fireEvent.click(screen.getByRole("button", { name: "导入" }));

    await waitFor(() => expect(onInstall).toHaveBeenCalledWith("https://github.com/example/plugin"));
  });
});
