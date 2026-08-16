import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeAll, describe, expect, it, vi } from "vitest";
import type { SkillCapability } from "../types";
import { Conversation, starterPrompt } from "./Conversation";

beforeAll(() => {
  Object.defineProperty(HTMLElement.prototype, "scrollTo", {
    configurable: true,
    value: vi.fn(),
  });
});

afterEach(cleanup);

const capabilities: SkillCapability[] = [
  {
    name: "write-analysis-report",
    displayName: "分析报告",
    shortDescription: "生成可追溯的分析报告",
    defaultPrompt: "使用 $write-analysis-report 将现有分析整理为管理层报告。",
    plugin: "data-analyst",
  },
  {
    name: "visualize-data",
    displayName: "数据可视化",
    shortDescription: "创建可核对的数据图表",
    defaultPrompt: "使用 $visualize-data 为这些结果创建图表。",
    plugin: "data-analyst",
  },
  {
    name: "analyze-data",
    displayName: "数据分析",
    shortDescription: "分析趋势和异常",
    defaultPrompt: "使用 $analyze-data 分析数据。",
    plugin: "data-analyst",
  },
  {
    name: "doc-qa",
    displayName: "知识库问答",
    shortDescription: "基于可信文档回答",
    defaultPrompt: "使用 $doc-qa 检索业务规则并标注来源。",
    plugin: null,
  },
  {
    name: "query-data",
    displayName: "查询数据",
    shortDescription: "使用只读 SQL 回答",
    defaultPrompt: "使用 $query-data 查询各部门员工人数。",
    plugin: "data-analyst",
  },
];

function renderEmptyConversation(skills: SkillCapability[], onPrompt = vi.fn()) {
  render(
    <Conversation
      messages={[]}
      runs={[]}
      booting={false}
      skills={skills}
      onPrompt={onPrompt}
      onInspectRun={vi.fn()}
      onRetryRun={vi.fn()}
      onResolveApproval={vi.fn(async () => undefined)}
    />,
  );
  return onPrompt;
}

describe("Conversation starter capabilities", () => {
  it("uses the stable homepage order and does not expose analyze-data as a fifth card", () => {
    renderEmptyConversation(capabilities);

    const cards = screen.getAllByText("点击开始运行").map((label) => label.closest("button")!);
    expect(cards).toHaveLength(4);
    expect(cards.map((card) => card.querySelector(".suggestion-card__eyebrow")?.textContent)).toEqual([
      "知识库问答",
      "查询数据",
      "数据可视化",
      "分析报告",
    ]);
    expect(screen.queryByText("数据分析")).toBeNull();
  });

  it("submits natural language without an explicit Skill invocation", () => {
    const onPrompt = renderEmptyConversation(capabilities);
    const queryCard = screen
      .getAllByText("点击开始运行")
      .map((label) => label.closest("button")!)
      .find((card) => card.querySelector(".suggestion-card__eyebrow")?.textContent === "查询数据");

    fireEvent.click(queryCard!);

    expect(onPrompt).toHaveBeenCalledWith("查询各部门员工人数。");
  });

  it("falls back to local starter cards unless the complete catalog is available", () => {
    renderEmptyConversation(capabilities.filter((skill) => skill.name !== "visualize-data"));

    expect(screen.getByText("复购率是怎么计算的？")).toBeInTheDocument();
    expect(screen.getByText("各部门有多少员工？")).toBeInTheDocument();
  });

  it("removes any explicit standard Skill token from a starter prompt", () => {
    expect(starterPrompt({
      ...capabilities[0],
      defaultPrompt: "请先用 $query-data 查询，再用 $write-analysis-report 输出报告。",
    })).toBe("请先查询，再输出报告。");
  });
});

describe("Conversation Markdown tables", () => {
  it("wraps a semantic table in a content-sized horizontal scroller", () => {
    const { container } = render(
      <Conversation
        messages={[{
          id: "message-table",
          threadId: "thread-table",
          role: "assistant",
          content: "| 部门 | 员工人数 |\n| --- | ---: |\n| 技术部 | 9 |",
          createdAt: "2026-08-15T00:00:00.000Z",
        }]}
        runs={[]}
        booting={false}
        skills={[]}
        onPrompt={vi.fn()}
        onInspectRun={vi.fn()}
        onRetryRun={vi.fn()}
        onResolveApproval={vi.fn(async () => undefined)}
      />,
    );

    const scroller = container.querySelector(".message-table-scroll");
    const table = scroller?.querySelector("table");
    expect(scroller).toBeInTheDocument();
    expect(table).toBeInTheDocument();
    expect(table?.querySelectorAll("th")).toHaveLength(2);
    expect(table?.textContent).toContain("技术部");
  });
});
