# 项目价值说明

## 一句话定位

Knowledge Agent 是一个面向业务指标问答和数据分析的学习型 Agent 项目：它从零实现 Agent Core、Tool Use、RAG、Memory、MCP、Trace、Harness 和 CI，用一个完整但轻量的工程展示标准 Agent 项目如何组织。

## 解决的问题

很多 Agent demo 只展示“模型回答问题”或“调用一个工具”。这个项目更关注工程价值：Agent 如何知道什么时候查知识库、什么时候查数据库、什么时候生成图表；开发者如何看到它每一步做了什么；后续改动如何通过测试和 harness 稳定验证。

## 核心场景

典型场景是“业务知识库 + 数据分析 Agent”：

1. 用户询问 GMV、复购率、客单价等业务问题。
2. Agent 先通过 `rag_search` 检索业务规则和数据字典。
3. Agent 根据规则选择 `sql_query` 查询 SQLite 数据。
4. 如需可视化，Agent 调用 `create_chart` 生成图表 artifact。
5. Agent 输出分析结论，并通过 trace 展示工具轨迹和耗时。
6. Harness 用固定 case 验证工具选择、调用顺序、结果关键词和 artifact。

## 真正价值

- **不是黑盒聊天**：可以看到 system prompt、tool call、observation、trace 和最终回答。
- **不是单点 demo**：覆盖 Agent Core、Tools、RAG、Memory、MCP、Eval、Harness、CI。
- **不是只靠 prompt**：工具层有输入校验、权限策略和高风险确认。
- **不是只看最终回答**：harness 验证工具轨迹，能判断 Agent 是否按正确路径完成任务。
- **适合学习和面试**：能解释标准 Agent 项目的核心模块、模块边界和工程取舍。

## 当前边界

- 数据库和知识库是模拟数据，适合演示业务分析链路，不代表真实企业数据规模。
- RAG 是轻量实现，已经具备切片、embedding、混合检索、citation 和评估，但不是生产级搜索平台。
- MCP 是协议学习骨架，展示 client/server 和工具标准化接入，还没有连接真实第三方业务系统。
- Memory 已拆分四层，但生产场景还需要补充确认、过期、删除、隐私和冲突治理。

## 后续最值得增强的方向

1. 增加更真实的业务文档和数据分析 demo。
2. 扩展 harness/eval case，覆盖更多失败路径和复杂任务。
3. 接入一个真实外部系统作为 MCP server 示例。
4. 为 memory 增加保存确认、过期、删除和隐私说明。
5. 增加 trace 报告导出，让每次 Agent run 更容易复盘。
