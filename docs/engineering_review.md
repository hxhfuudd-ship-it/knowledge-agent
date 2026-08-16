# Agent 工程 Review

这份 review 从“学习项目是否标准清晰”和“真实操作是否容易出问题”两个角度评估 Knowledge Agent，并对照主流 Agent 工程实践给出优化方向。

## 参考标准

| 来源 | 关注点 |
|---|---|
| OpenAI Agents SDK: https://openai.github.io/openai-agents-python/ | Agent、tools、guardrails、handoffs、sessions、tracing |
| Model Context Protocol: https://modelcontextprotocol.io/docs/getting-started/intro | MCP client/server、tools、resources、prompts、外部系统标准化 |
| LangGraph: https://docs.langchain.com/oss/python/langgraph/overview | 长任务、状态图、持久执行、人类确认、可恢复 workflow |
| Google ADK: https://google.github.io/adk-docs/ | agents、tools、sessions、memory、evaluation、deployment |
| AWS Bedrock Agents: https://docs.aws.amazon.com/bedrock/latest/userguide/agents-how.html | action groups、knowledge bases、guardrails、trace |

## 当前做得好的地方

- **生产 Runtime 清晰**：`src/agent/runtime.py` 是唯一模型—工具循环，system instructions、Tool bridge、流式事件和 `max_turns` 都有明确边界。
- **工具层有边界**：每个 tool 有 schema 和 `ToolPolicy`，高风险工具可要求确认。
- **RAG 路径分离**：`rag_search` 只读，`rag_reindex` 负责维护索引，避免问答过程隐式写索引。
- **Trace 和 Harness 已具备**：能看到工具轨迹、耗时、token、artifact，并能用 dry/live case 做回归。
- **学习材料完整**：`my_own_learning/`、`docs/agent_architecture.md`、`docs/references.md` 能支撑面试讲解。

## 与大厂/成熟框架的主要差距

| 方向 | 当前状态 | 大厂/成熟框架通常会补充 |
|---|---|---|
| 状态持久化 | 主要是本地 JSON / 内存状态 | durable execution、run resume、checkpoint、任务恢复 |
| 权限系统 | 本地 `ToolPolicy` + UI 确认 | 用户/租户级权限、审计日志、审批流、策略引擎 |
| Guardrails | 工具输入校验为主 | 输入/输出 guardrail、PII 检测、prompt injection 检测、策略拒答 |
| RAG | 本地轻量向量库 + BM25 + citation | 文档权限、增量索引、召回评估集、rerank 服务、query rewrite、metadata filter |
| Memory | 四层 memory 骨架 | 保存确认、过期、删除、冲突处理、隐私治理 |
| MCP | 协议学习骨架 | 真实外部系统接入、OAuth、权限隔离、资源订阅 |
| Observability | trace/span 本地展示 | OpenTelemetry/LangSmith 类平台、成本统计、错误聚合、线上告警 |
| Eval | harness / benchmark 已有 | 大规模 eval set、trajectory grading、human review、线上 A/B |
| 部署 | 本地 Streamlit | Docker、密钥管理、异步任务队列、并发隔离、限流 |

## 真实操作中可能出现的问题

1. **模型参数和工具 schema 不完全一致**：不同 provider 对 tool schema 支持不同，真实模型可能传 `query` 而不是 `sql`。
2. **SQL 查询风险**：只靠 prompt 要求 SELECT 不够，工具层必须强制只读、拒绝多语句、限制结果行数。
3. **图表文件覆盖**：同一个标题重复生成图表时，如果文件名固定，会覆盖旧 artifact。
4. **换机器/CI 数据库缺失**：如果 `data/databases/default.db` 不存在，测试和 demo 会失败。
5. **长循环没有最终回答**：模型连续 tool call 到达 `max_iterations` 时，需要明确 fallback 和 trace 错误。
6. **RAG/Memory 规模扩大后性能下降**：当前 JSON 向量库适合学习，不适合大规模生产检索。
7. **Web search 结果注入**：外部搜索结果可能包含恶意提示，不能直接信任为系统指令。

## 本次已优化

- SQL 工具兼容 `sql` / `query` 参数，降低真实模型 tool call 参数漂移带来的失败概率。
- SQL 工具拒绝多语句，并使用 SQLite 只读连接和 `PRAGMA query_only`。
- SQL 工具改为最多拉取 51 行，避免大查询一次性加载全部结果。
- 图表工具输出唯一文件名，避免重复标题覆盖旧图表。
- 测试脚本在数据库缺失时自动初始化，提升 CI / 新机器稳定性。
- 配置环境变量支持 bool、int、float、list 解析，便于真实部署覆盖。
- Agent 达到 `max_iterations` 且没有最终回答时，返回明确 fallback 并写入 trace error。
- 增加针对 SQL、chart、config 的回归测试。

## 下一步建议

优先级从高到低：

1. **补 memory governance**：保存确认、删除、过期、隐私说明。
2. **补 RAG eval cases**：增加业务指标定义、数据字典、错误召回、citation 检查。
3. **补真实 MCP 示例**：接入一个真实外部系统，例如本地文件资源、GitHub issue 或 Notion 风格 mock service。
4. **补 trace report 导出**：把每次 run 导出为 Markdown，方便面试展示“Agent 做了什么”。
5. **补 Docker / deployment 文档**：让项目从本地 demo 更接近可部署工程。

## 面试表达建议

可以这样讲：

> 这个项目不是直接套 LangChain，而是参考 OpenAI Agents、MCP、LangGraph、Google ADK 等主流 Agent 工程思想，手写了一个透明的轻量 Agent runtime。它重点展示 Agent Core、Tool Use、RAG、Memory、MCP、Trace、Harness 和 CI 的边界，并通过业务知识库数据分析场景验证 Agent 是否按正确工具轨迹完成任务。
