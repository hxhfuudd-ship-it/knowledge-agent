# 标准 Agent 项目架构说明

这个项目的目标是用一个完整但轻量的代码库展示标准 Agent 项目通常包含哪些模块，以及各模块之间如何协作。

## 1. 总体分层

```mermaid
flowchart TD
    UI[Streamlit UI / CLI] --> Agent[Agent Core]
    Agent --> LLM[LLM Adapter]
    Agent --> Tools[Tools]
    Agent --> Skills[Skills]
    Agent --> Memory[Memory]
    Agent --> RAG[RAG]
    Tools --> Data[(SQLite / Files / Web)]
    RAG --> Vector[(Vector Store)]
    RAG --> Docs[(Documents)]
    Agent --> Eval[Eval / Tests]
    Agent --> MCP[MCP Client / Servers]
    Agent --> Trace[Observability / Trace]
    Agent --> Harness[Harness / Standard Runner]
```

## 2. Agent Core

位置：`src/agent/core.py`

职责：

- 维护对话上下文。
- 构建 system prompt。
- 调用 LLM。
- 识别 tool call。
- 执行工具并把 observation 回填给 LLM。
- 限制最大循环次数，避免无限调用。

标准 Agent 一般都会有类似的控制循环：

1. 用户输入。
2. 组装上下文。
3. LLM 思考并决定是否调用工具。
4. Agent 执行工具。
5. LLM 根据工具结果生成最终回答。

## 3. LLM Adapter

位置：`src/llm/`

职责：

- 屏蔽不同模型供应商的 API 差异。
- 把工具 schema 转换成不同 provider 需要的格式。
- 把 provider 原始响应标准化成统一的 `LLMResponse` 和 `ToolCall`。

标准项目不应该把 Anthropic/OpenAI 的 SDK 调用散落在业务代码里，而应该集中在 adapter 层。

## 4. Tools

位置：`src/tools/`

职责：

- 封装原子能力，比如 SQL 查询、文件读取、计算、搜索、图表生成、Python 执行。
- 每个 Tool 提供统一的 name、description、parameters、execute 接口。
- 工具层必须做输入校验和安全边界控制，不只依赖 prompt 约束。

本项目已经包含：

- `sql_query`：只允许 SELECT。
- `read_file` / `list_files`：限制在知识库目录下。
- `python_exec`：子进程沙箱、超时、模块白名单。
- `calculator`：AST 数学表达式求值。
- `csv_import`：路径和表名校验。

### Tool Permissions

标准 Agent 不能只把工具暴露给模型，还要在 runtime 层判断工具是否安全可执行。OpenAI Agents SDK 的 guardrails / human-in-the-loop、Anthropic Claude Code 的权限架构，以及 MCP 的 tool annotations 都体现了同一个原则：工具 schema 只是“怎么调用”，权限策略才是“能不能调用”。

本项目在 `src/tools/base.py` 增加了 `ToolPolicy`：

- `risk_level`：`low` / `medium` / `high`。
- `requires_confirmation`：高风险工具是否需要用户确认。
- `read_only` / `destructive` / `idempotent` / `external_access`：描述工具行为。
- `allowed_scopes`：声明工具允许访问的资源边界。

Agent 执行工具前会进行权限检查：

- 默认 `agent.enforce_tool_permissions=false`：只审计，不阻断，适合学习和 demo。
- 开启 `agent.enforce_tool_permissions=true`：需要确认的工具必须出现在 `approved_tools` 中。
- 每次工具调用都会在 `tool_calls` 和 `trace` 中记录 policy、风险等级、审批状态和权限检查结果。

示例：

```yaml
agent:
  enforce_tool_permissions: true
  approved_tools: ["python_exec"]
```

当前风险分级：

| 工具 | 风险 | 原因 |
|---|---|---|
| `calculator` / `list_files` / `rag_search` / `rag_index_stats` | low | 只读或纯计算 |
| `sql_query` / `read_file` / `web_search` / `create_chart` | medium | 涉及数据库、文件、外网或 artifact |
| `python_exec` / `csv_import` / `rag_reindex` | high | 代码执行、写数据库或写索引，需要显式确认 |

## 5. Skills

位置：`src/skills/`、`skills/*/SKILL.md`

职责：

- 表达比工具更高层的能力，例如数据分析、报告生成、文档问答。
- 包含专用 system prompt、关键词/语义路由信息、推荐工具集。
- 用 `SKILL.md` 文件沉淀每个 Skill 的适用场景、工作流、工具规范和示例问题。

Tool 是“能做什么”，Skill 是“如何组织一组工具完成某类任务”。

本项目把 Skill 分成两层：

- `src/skills/`：运行时代码层，Agent 用它做路由和 prompt 注入。
- `skills/`：文件系统说明层，面向学习、复用和后续标准 Agent Skills 演进。

## 6. RAG

位置：`src/rag/`

职责：

- 文档加载。
- 文本切片。
- Embedding。
- 向量存储。
- 向量检索 + BM25 混合检索。
- 重排序。
- 为 chunk 生成稳定 `chunk_id`、`chunk_hash`、`section` 和 `citation`。
- 检索结果带 source、score、chunk_id、citation，便于 Agent 基于证据回答。
- 作为工具暴露给 Agent。

标准 RAG 项目需要关注索引生命周期、引用来源和评估：文档变更后要能重建或增量更新；chunk schema、chunk 配置或 embedding 模型变化后也要避免复用旧索引；回答要能追溯到检索片段；评估要同时看命中率、召回率、上下文精度和关键词覆盖。本项目使用 manifest 记录 schema version、chunk 配置、embedding 模型和文档签名，避免旧索引长期失效。

当前项目把 RAG 分成两条清晰路径：

- `rag_search`：只读查询路径，只负责检索和重排，不在问答过程中重建索引。
- `rag_reindex` / `make rag-index`：维护路径，负责写入索引和 manifest，属于需要确认的高风险操作。
- `rag_index_stats`：只读查看索引状态，便于排查和教学。

这种拆分更接近标准工程做法：问答路径尽量稳定、可缓存、可审计；索引变更则走显式维护命令，避免“用户提个问题就顺手改索引”。

## 7. Memory

位置：`src/memory/`

职责：

- 短期记忆：当前对话窗口。
- 长期记忆：跨会话持久化信息。
- 情景记忆：历史交互摘要。
- 工作记忆：当前任务执行步骤。

标准 Agent 项目通常不会只保存原始 messages，还会把长期偏好、历史发现和任务状态分开管理。本项目按四层 memory 组织：

- `ShortTermMemory`：保存当前对话窗口，超长时压缩早期内容。
- `LongTermMemory`：保存跨会话偏好、事实和洞察，支持向量召回、category、tags、importance、namespace。
- `EpisodicMemory`：保存历史交互摘要，按 namespace 隔离项目。
- `WorkingMemory`：保存当前任务步骤和中间结果，不做长期持久化。

Agent 构建 prompt 时只注入与当前问题相关的长期记忆和最近情景记忆，避免把所有历史无差别塞进上下文。

## 8. MCP

位置：`src/mcp/`、`mcp_servers/`

职责：

- 用标准协议把外部数据源或能力暴露给 Agent。
- Client 负责连接、发现工具、调用工具。
- Server 负责封装数据库、知识库等资源。

MCP 的价值是让 Agent 可以接入更多外部系统，同时保持工具发现和调用方式一致。

当前项目的 MCP 已补齐一版“标准学习骨架”：

- `initialize` / `notifications/initialized`
- `tools/list` / `tools/call`
- `resources/list` / `resources/read`
- `prompts/list` / `prompts/get`
- `outputSchema` 与 `structuredContent`
- `annotations`：声明 `readOnlyHint`、`destructiveHint`、`idempotentHint`、`openWorldHint`
- JSON-RPC 标准错误返回

这使得它不只是“能跑”，而是更接近标准 MCP 项目该有的结构。

## 9. Observability

位置：`src/observability.py`、`src/agent/core.py`

职责：

- 记录每次 Agent run 的 LLM 调用次数、耗时和 token usage。
- 记录工具调用次数、耗时、成功状态和输出预览。
- 在 API/UI 返回 trace，便于解释 Agent 为什么慢、调用了什么、成本大概是多少。

生产级 Agent 一般需要 trace / latency / token / tool audit，这些信息是调试、优化成本和排查幻觉的重要基础。

本项目当前的 trace 已从“平铺事件”升级成“trace + spans”：

- 每次 run 一个 `trace_id`。
- 根 span 表示整个运行，类型为 `run`。
- LLM、tool、error 都作为 child span，带 `span_id` 和 `parent_id`。
- `events` 仍保留为兼容字段，但学习和 UI 展示优先看 `spans`。

这更接近主流 tracing 体系，也更适合做轨迹分析和面试讲解。

## 10. Evaluation & Tests

位置：`src/eval/`、`tests/`

职责：

- 单元测试：验证工具、RAG、Memory、Agent 主循环。
- 基准测试：验证工具选择、关键词、响应质量等。
- CI 质量门禁：一条命令稳定运行默认测试。

本项目默认测试 mock 真实 embedding，避免 CI 依赖模型下载；真实 embedding 测试通过 `make test-embedding` 显式开启。

## 11. Harness

位置：`src/harness/`、`data/harness_cases.yaml`

职责：

- 把任务目标、成功标准、执行边界、Agent 输入、最终输出、工具轨迹、artifact、skill、trace、耗时统一收集。
- 支持 dry-run 脚本化 LLM，保证不依赖真实模型也能验证 Agent loop。
- 支持 live 模式，用真实 Agent / LLM 跑端到端场景。
- 校验必须工具、禁止工具、工具顺序、工具次数、关键词、来源、skill、artifact 和耗时边界，作为 demo、回归和评估的共同入口。

标准 Agent 项目通常需要这样的 harness：否则只能靠人工试问，无法稳定复现“Agent 是否按正确路径把任务完成”。OpenAI Agents SDK、LangSmith/AgentEvals、Google ADK 等体系都会强调 run/trace、trajectory 和最终结果校验；本项目用轻量自研方式保留这些核心思想。

## 12. Production Checklist

一个更接近生产标准的 Agent 项目通常还需要：

- 更严格的权限模型和用户确认机制。
- 工具调用审计日志。
- Prompt 注入防护与上下文来源标注。
- RAG 检索质量评估集。
- LLM 调用重试、超时、成本统计。
- 可观测性：trace、latency、token usage。
- 部署配置：容器、环境变量、密钥管理。
- CI：测试、lint、类型检查、安全扫描。
