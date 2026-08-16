import { projectRunSteps } from "./runSteps";
import type { AgentEvent, AgentMessage, AgentRun, AgentThread, RuntimeStatus } from "./types";

const now = Date.now();
const iso = (offsetMinutes = 0) => new Date(now - offsetMinutes * 60_000).toISOString();

export const DEMO_THREAD_ID = "demo-sales-analysis";

export const demoThreads: AgentThread[] = [
  {
    id: DEMO_THREAD_ID,
    title: "月度 GMV 趋势分析",
    preview: "华东区域增长最快，建议重点核查 5 月渠道活动。",
    createdAt: iso(48),
    updatedAt: iso(8),
    messageCount: 2,
  },
  {
    id: "demo-repeat-rate",
    title: "复购率业务口径",
    preview: "复购率应按去重客户数计算。",
    createdAt: iso(1_480),
    updatedAt: iso(1_420),
    messageCount: 4,
  },
  {
    id: "demo-department-headcount",
    title: "部门人数与结构",
    preview: "研发部 42 人，占比 35%。",
    createdAt: iso(4_420),
    updatedAt: iso(4_380),
    messageCount: 3,
  },
];

const demoRunEvents: AgentEvent[] = [
  { id: "run-demo-001:event:1", type: "skill.selected", data: { name: "data-analysis" } },
  { id: "run-demo-001:event:2", type: "tool.completed", data: { id: "tool-rag", name: "rag_search" } },
  { id: "run-demo-001:event:3", type: "source.added", data: { id: "source-gmv-rule", title: "business_rules.md" } },
  { id: "run-demo-001:event:4", type: "source.added", data: { id: "source-data-dictionary", title: "data_dictionary.py" } },
  { id: "run-demo-001:event:5", type: "tool.completed", data: { id: "tool-sql", name: "sql_query" } },
  { id: "run-demo-001:event:6", type: "tool.completed", data: { id: "tool-chart", name: "create_chart" } },
  { id: "run-demo-001:event:7", type: "artifact.created", data: { id: "artifact-gmv-chart", title: "月度 GMV 趋势", type: "chart" } },
  { id: "run-demo-001:event:8", type: "message.completed", data: { message: { content: "演示回答" } } },
  { id: "run-demo-001:event:9", type: "run.completed", data: { status: "completed" } },
];

const demoRun: AgentRun = {
  id: "run-demo-001",
  threadId: DEMO_THREAD_ID,
  status: "completed",
  input: "先查 GMV 的业务定义，再分析最近 6 个月销售趋势并画图。",
  createdAt: iso(9),
  startedAt: iso(9),
  completedAt: iso(8),
  skill: "data-analysis",
  model: "Veyrin",
  steps: projectRunSteps(demoRunEvents),
  toolCalls: [
    {
      id: "tool-rag",
      name: "rag_search",
      status: "completed",
      success: true,
      durationMs: 184,
      input: { query: "GMV 业务定义 退款口径" },
      output: "命中 business_rules.md：GMV 按已支付订单金额统计，退款金额需要扣除。",
      policy: { riskLevel: "low", readOnly: true, permissionAllowed: true },
    },
    {
      id: "tool-sql",
      name: "sql_query",
      status: "completed",
      success: true,
      durationMs: 96,
      input: { query: "SELECT month, SUM(amount-refund) AS gmv FROM orders GROUP BY month" },
      output: "month | gmv\n2026-02 | 824000\n2026-03 | 861000\n2026-04 | 903000\n2026-05 | 1012000\n2026-06 | 1088000\n2026-07 | 1143000",
      policy: { riskLevel: "low", readOnly: true, permissionAllowed: true },
    },
    {
      id: "tool-chart",
      name: "create_chart",
      status: "completed",
      success: true,
      durationMs: 412,
      input: { type: "line", x: "month", y: "gmv" },
      output: "图表已生成: data/charts/monthly_gmv.png",
      policy: { riskLevel: "medium", readOnly: false, permissionAllowed: true },
    },
  ],
  sources: [
    {
      id: "source-gmv-rule",
      title: "business_rules.md",
      citation: "[business_rules.md#GMV]",
      chunkId: "business-rules-12",
      score: 0.93,
      excerpt: "GMV 按已支付订单金额统计；发生退款时，应从对应统计周期中扣除退款金额。",
    },
    {
      id: "source-data-dictionary",
      title: "data_dictionary.py",
      citation: "[data_dictionary.py#orders]",
      chunkId: "data-dict-07",
      score: 0.86,
      excerpt: "orders.amount 为订单支付金额，refund_amount 为已确认退款金额。",
    },
  ],
  artifacts: [
    {
      id: "artifact-gmv-chart",
      title: "月度 GMV 趋势",
      type: "chart",
      path: "data/charts/monthly_gmv.png",
      mimeType: "image/png",
      createdAt: iso(8),
      preview: "最近 6 个月 GMV 持续增长，5 月后斜率明显提升。",
      metadata: { chartType: "line", series: 1 },
    },
  ],
  approvals: [],
  trace: {
    traceId: "d1945d8eb8b44c3a9f1b5ea47251f407",
    totalDurationMs: 3_842,
    llmCalls: 3,
    toolCalls: 3,
    toolErrors: 0,
    tokens: { input: 2_816, output: 734, total: 3_550 },
    spans: [
      { id: "root", parentId: null, type: "run", name: "agent.run", status: "completed", durationMs: 3_842 },
      { id: "llm-1", parentId: "root", type: "llm", name: "route-and-plan", status: "completed", durationMs: 1_102 },
      { id: "rag", parentId: "root", type: "tool", name: "rag_search", status: "completed", durationMs: 184 },
      { id: "sql", parentId: "root", type: "tool", name: "sql_query", status: "completed", durationMs: 96 },
      { id: "chart", parentId: "root", type: "tool", name: "create_chart", status: "completed", durationMs: 412 },
      { id: "llm-2", parentId: "root", type: "llm", name: "final-response", status: "completed", durationMs: 1_726 },
    ],
  },
};

export const demoRuns: Record<string, AgentRun> = { [demoRun.id]: demoRun };

export const demoMessages: Record<string, AgentMessage[]> = {
  [DEMO_THREAD_ID]: [
    {
      id: "message-demo-user",
      threadId: DEMO_THREAD_ID,
      role: "user",
      content: "先查 GMV 的业务定义，再分析最近 6 个月销售趋势并画图。",
      createdAt: iso(9),
    },
    {
      id: "message-demo-assistant",
      threadId: DEMO_THREAD_ID,
      runId: demoRun.id,
      role: "assistant",
      createdAt: iso(8),
      skill: "data-analysis",
      toolCalls: demoRun.toolCalls,
      sources: demoRun.sources,
      artifacts: demoRun.artifacts,
      trace: demoRun.trace,
      content:
        "我先按知识库里的业务口径核对了 GMV，再查询订单数据。**最近 6 个月 GMV 从 82.4 万增长到 114.3 万，累计增长 38.7%**。\n\n" +
        "| 月份 | GMV | 环比 |\n| --- | ---: | ---: |\n| 4 月 | 90.3 万 | +4.9% |\n| 5 月 | 101.2 万 | +12.1% |\n| 6 月 | 108.8 万 | +7.5% |\n| 7 月 | 114.3 万 | +5.1% |\n\n" +
        "关键判断：\n\n- **趋势健康**：连续 6 个月增长，没有明显回撤。\n- **5 月是拐点**：环比增速显著抬升，建议结合渠道活动复盘增量来源。\n- **增速开始收敛**：6–7 月仍在增长，但斜率放缓，可以继续拆分区域和品类确认瓶颈。\n\n" +
        "口径说明：GMV 使用已支付订单金额，并扣除了已确认退款。",
    },
  ],
  "demo-repeat-rate": [],
  "demo-department-headcount": [],
};

export const demoRuntime: RuntimeStatus = {
  agentName: "Veyrin",
  model: "Local Agent Runtime",
  provider: "offline demo",
  status: "offline",
  tools: 11,
  skills: 4,
  agentReady: false,
  setupHint: "启动本地 Agent 服务后即可继续运行任务。",
};
