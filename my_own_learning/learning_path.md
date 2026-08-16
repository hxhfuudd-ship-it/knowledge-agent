# Agent 学习路径

这份学习路径按“先理解概念，再读源码，再动手改”的顺序组织。建议不要一开始就看所有代码，而是每次只聚焦一个模块。

## 阶段 1：先建立整体认知

目标：知道一个标准 Agent 项目由哪些模块组成。

阅读：

- `README.md`
- `docs/agent_architecture.md`
- `CONTRIBUTING.md`
- `docs/development.md`

要能回答：

- Agent Core、Tools、RAG、Memory、MCP、Eval、Trace 分别负责什么？
- 这个项目为什么不是 LangChain 项目？
- 为什么学习阶段手写 Agent 有价值？

动手任务：

```bash
make doctor
make check
make run-desktop
```

## 阶段 2：理解 Agent Runtime / SDK 循环

源码入口：

- `src/agent/runtime.py`
- `src/agent/instructions.py`
- `src/agent/tool_adapter.py`
- `src/runs/service.py`

重点理解：

- 用户消息如何变成 Run。
- instructions、Transcript 和 Skill 如何组装。
- SDK Runner 如何流式返回 tool / message / handoff event。
- Runtime 如何规范化为项目自己的 durable event。
- 为什么要限制 `max_turns`。
- checkpoint 如何支持审批后恢复。

要能回答：

- `AgentRuntime` 和 OpenAI Agents SDK 的边界在哪里？
- 为什么项目只能保留一条生产模型—工具循环？
- 为什么 Agent 不是简单调用一次模型？

练习：

- 找到工具调用循环。
- 给 Agent 增加一个 fake LLM 测试用例。
- 故意让工具报错，观察 trace 如何记录。

## 阶段 3：理解 Tool Calling

源码入口：

- `src/tools/base.py`
- `src/tools/sql_tool.py`
- `src/tools/calculator_tool.py`
- `src/tools/file_tool.py`
- `src/tools/python_tool.py`
- `tests/test_tools.py`

重点理解：

- Tool 的 `name`、`description`、`parameters`、`execute`。
- JSON Schema 如何影响 LLM 选择和传参。
- 工具为什么必须自己做安全校验。
- ToolRegistry 如何统一注册工具。

要能回答：

- Tool 和普通函数有什么区别？
- 为什么 description 写不好会影响工具调用？
- 为什么不能只靠 prompt 防止危险输入？

练习：

- 新增一个 `text_summary` 或 `date_helper` 工具。
- 为它补测试。
- 运行 `make check`。

## 阶段 4：理解 RAG

源码入口：

- `src/rag/loader.py`
- `src/rag/chunker.py`
- `src/rag/embedder.py`
- `src/rag/vector_store.py`
- `src/rag/retriever.py`
- `src/rag/reranker.py`
- `src/rag/rag_tool.py`
- `tests/test_rag.py`

重点理解：

- 文档如何加载。
- chunk 为什么影响检索质量。
- `chunk_id`、`chunk_hash`、`section`、`citation` 为什么是标准 RAG 的关键 metadata。
- Embedding 为什么有真实模型和 hash fallback。
- 向量检索和 BM25 各自擅长什么。
- manifest 如何解决索引过期问题。
- 为什么 `rag_search` 查询路径要保持只读，`rag_reindex` / `make rag-index` 才负责写索引。
- RAG Tool 如何把带来源的检索片段暴露给 Agent。
- Source Hit@K、Source Recall@K、Context Precision@K、Keyword Coverage、MRR 分别衡量什么。
- response eval 为什么要和 retrieval eval 分开。
- citation hit、faithfulness、coverage 分别衡量什么。

要能回答：

- RAG 为什么不是“把文档塞进 prompt”？
- 什么情况下 BM25 比向量检索更有用？
- 为什么 RAG 回答需要 citation？
- Retrieval eval 和 response eval 有什么区别？
- 真实 Embedding 为什么不放进默认 CI？
- 为什么不能在用户每次提问时自动重建索引？

练习：

- 增加一篇知识库文档。
- 运行 `make rag-index` 重建索引。
- 用 UI 或测试验证新内容能被检索到。
- 跑 `make retrieval-eval`，观察 citation、context precision 和 MRR。
- 跑 `make response-eval`，观察 citation hit、faithfulness 和 coverage。

## 阶段 5：理解 Skills

源码入口：

- `src/skills/definition.py`
- `src/skills/loader.py`
- `src/skills/registry.py`
- `skills/*/SKILL.md`
- `tests/test_skill_files.py`
- `tests/test_api.py`

重点理解：

- Skill 和 Tool 的区别。
- 文件型 Skill 如何被确定性自动路由。
- Skill 如何注入 instructions 并缩小 Tool 可见范围。
- 标准 `SKILL.md` 如何描述适用场景、工具和工作流。

要能回答：

- 为什么需要 Skill，而不是只有 Tool？
- Skill 更像“能力策略”还是“执行函数”？
- 语义路由相比关键词路由有什么好处和风险？

练习：

- 新增一个“数据质量检查 Skill”。
- 写关键词和语义描述。
- 补路由测试。

## 阶段 5.5：理解 Tool Permissions

源码入口：

- `src/tools/base.py`
- `src/permissions/`
- `src/agent/tool_adapter.py`
- `src/runs/permission_requests.py`
- `tests/test_tools.py`
- `tests/test_permissions.py`

重点理解：

- Tool schema 是给模型看的，ToolPolicy 是给 Agent runtime 用的。
- 为什么 `python_exec`、`csv_import` 这类工具属于高风险工具。
- 为什么 prompt 约束不能替代工具层校验。
- `enforce_tool_permissions=false` 和 `true` 的区别。
- trace 中如何记录 risk、approval、scope 和 permission result。
- UI 里如何做会话级 `approved_tools` 确认。

要能回答：

- Tool permission 和 Tool schema 有什么区别？
- 什么情况下需要 human-in-the-loop？
- 为什么 MCP annotations 只是 hint，不是安全边界？

练习：

- 给一个新工具补 `ToolPolicy`。
- 开启 `agent.enforce_tool_permissions=true`，验证高风险工具未审批会被拒绝。
- 把工具加入 `approved_tools`，验证同一个调用可以执行。

## 阶段 6：理解 Memory

源码入口：

- `src/memory/short_term.py`
- `src/memory/long_term.py`
- `src/memory/episodic.py`
- `src/memory/working.py`
- `tests/test_memory.py`

重点理解：

- 短期记忆：当前对话窗口。
- 长期记忆：跨会话保存重要信息。
- 情景记忆：一次交互的摘要。
- 工作记忆：当前任务步骤和状态。
- 为什么对话太长需要压缩。
- 为什么长期记忆需要 namespace、category、tags 和 importance。
- 为什么只召回相关记忆，而不是把所有历史注入 prompt。

要能回答：

- Memory 和 RAG 的区别是什么？
- 为什么不能把所有历史消息都塞进上下文？
- 长期记忆应该保存什么，不应该保存什么？
- 项目切换时为什么 memory namespace 也要切换？

练习：

- 让 Agent 记住一个偏好。
- 在后续对话中验证是否能召回。
- 创建两个不同项目，验证长期记忆不会串到另一个项目。

## 阶段 7：理解 MCP

源码入口：

- `src/mcp/client.py`
- `mcp_servers/sqlite_server.py`
- `mcp_servers/knowledge_server.py`

重点理解：

- MCP 为什么是 client/server 模式。
- JSON-RPC stdio 如何通信。
- 外部系统如何标准化成工具。
- MCP Server 为什么必须限制权限。

要能回答：

- MCP 和普通 Tool 有什么关系？
- 为什么 MCP 适合连接外部系统？
- MCP Server 的安全边界在哪里？

练习：

- 新增一个简单 MCP Server 工具，例如返回知识库统计信息。

## 阶段 8：理解 Evaluation / Observability / CI

源码入口：

- `src/evals/trajectory/`
- `src/evals/retrieval/evaluator.py`
- `src/evals/response/evaluator.py`
- `src/evals/metrics.py`
- `data/trajectory_eval_cases.yaml`
- `data/rag_eval_cases.yaml`
- `src/runs/events.py`
- `src/doctor.py`
- `Makefile`
- `.github/workflows/ci.yml`

重点理解：

- Agent 为什么需要 benchmark。
- Trajectory eval 如何用目标、成功标准、执行边界和工具轨迹验证 Agent 是否真的完成任务。
- dry-run 和 live benchmark 的区别。
- trace/span 如何帮助定位工具调用、成本和延迟问题。
- CI 为什么默认不跑真实模型。

要能回答：

- 为什么 Agent 不能只靠人工试用验证？
- trace、log、metric 有什么区别？
- Trajectory、Retrieval、Response Eval 和 Tests 的边界是什么？
- `make check` 为什么是项目质量门禁？

练习：

- 新增一个 benchmark case。
- 新增一个 trajectory case，写清楚 `goal`、`success_criteria`、`limits`、`expect.ordered_tools` 和 `expect.forbidden_tools`。
- 跑 `make trajectory-eval`。
- 跑 `make retrieval-eval`。
- 跑 `make benchmark`。
- 在 UI 里观察一次完整 trace/span。

## 阶段 9：形成自己的理解

最终你应该能画出这张图，并能讲清每条边代表什么：

```mermaid
flowchart TD
    User[User] --> UI[Streamlit / CLI]
    UI --> Agent[Agent Core]
    Agent --> LLM[LLM Adapter]
    Agent --> Tools[Tool Registry]
    Tools --> SQL[SQL Tool]
    Tools --> RAG[RAG Tool]
    Tools --> Python[Python Tool]
    Agent --> Skills[Skill Registry]
    Agent --> Memory[Memory]
    Agent --> Trace[Trace]
    RAG --> Docs[Documents]
    RAG --> Vector[Vector Store]
    Agent --> Harness[Harness]
    Agent --> Eval[Benchmark / Tests]
```

学习完成标准：

- 能独立讲清 Agent 的执行流程。
- 能新增一个工具并补测试。
- 能解释 RAG 检索链路。
- 能解释为什么测试要 mock embedding。
- 能对比这个项目和 LangChain / LangGraph。
- 能用一个 demo 展示 Agent 的工具调用链路。
