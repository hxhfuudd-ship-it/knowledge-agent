# 开发指南

本指南描述当前生产架构。旧 ReAct、LLM adapter、多 Agent 和 Streamlit 已归档到 `legacy/`，不再作为开发入口。

## 1. 开发心智模型

```mermaid
flowchart LR
    UI["React / Electron"] --> API["src/api"]
    API --> Harness["src/harness AgentHarness"]
    Harness --> Runtime["src/agent AgentRuntime"]
    Runtime --> SDK["OpenAI Agents SDK"]
    Runtime --> Tools["src/tools"]
    Harness --> Sessions["src/sessions"]
    Harness --> Permissions["src/permissions"]
    Harness --> Events["SQLite durable events"]
    API --> Projects["src/projects ProjectService"]
    Projects --> Revisions["DuckDB revisions"]
    Projects <--> Sessions
    Events --> UI
```

开发时先判断改动属于哪一层：

- 模型循环、SDK bridge、RuntimeEvent：`src/agent/`
- Session、Transcript、数据库事务：`src/sessions/`
- 文件夹 Project、数据扫描、Catalog 和 DuckDB 查询：`src/projects/`
- Run 调度、取消、审批、恢复、事件映射：`src/runs/`
- REST / SSE / schema：`src/api/`
- 原子能力：`src/tools/`
- 权限决策：`src/permissions/`
- 自动任务指导：顶层 `skills/*/SKILL.md`
- 检索：`src/rag/`
- trajectory / retrieval / response 验证：`src/evals/`
- React 状态与交互：`frontend/src/`
- Electron 进程与窗口：`frontend/electron/`
- Project folder picker、侧栏分组、扫描状态、Catalog 表格和 Project-owned Thread：
  `frontend/electron/`、`frontend/src/components/ProjectHome.tsx` 和 workspace hook

不要在 FastAPI route、React component 或 Eval 中创建第二套模型—工具循环。

## 2. 环境

要求：

- Python 3.12（`>=3.12,<3.13`）
- uv
- Node.js 22.12+ 与 npm

安装：

```bash
make setup
cp .env.example .env
make init-db
make doctor
```

大部分测试和 dry-run eval 不需要真实 API Key。只有真实对话和 `*-live` 评估会调用模型服务。

## 3. 运行入口

| 命令 | 行为 | 调用真实模型 |
|---|---|---|
| `make run-desktop` | React + Electron，并由 Electron 管理本地 FastAPI | 对话时是 |
| `make run-api` | FastAPI at `127.0.0.1:8765` | 收到对话请求时是 |
| `make run-web` | React / Vite Web 开发服务器 | 否 |
| `make run-app` | 兼容旧命令名；现在启动 React Web | 否 |
| `make trajectory-eval` | ScriptedRuntime 轨迹评估 | 否 |
| `make trajectory-eval-live` | 生产 AgentRuntime 轨迹评估 | 是 |
| `make retrieval-eval` | 离线检索评估 | 否 |
| `make response-eval` | 离线 grounded response 评估 | 否 |
| `make benchmark` | 新 `src/evals/` benchmark 的兼容命令 | 否 |
| `make benchmark-live` | 生产 Runtime benchmark | 是 |

`make harness`、`make harness-live`、`make rag-eval` 和 `make rag-response-eval` 仍是兼容别名，但新文档和脚本应使用 `evals` 名称。

## 4. Runtime 与事件

`ManagedRuntime.execute(TurnRequest)` 是 AgentHarness 与模型运行时之间的稳定接口；
旧 `AgentRuntime.stream()` 只通过兼容 adapter 接入。实现必须输出项目自有
`RuntimeEvent`，不能让 Harness 依赖 SDK event 类型。

当前事件包括：

- Skill selection。
- Agent / Run step。
- Tool start、result、error。
- Permission requests。
- Source、artifact、handoff。
- Completed、failed、cancelled。

事件兼容原则：

1. 先写 SQLite，再由 SSE 发布。
2. 不修改既有 event name 和 payload 时，应保持历史客户端兼容。
3. 新增事件必须补 API 持久化测试和前端投影测试。
4. 前端 step ID 必须由 durable event ID 确定性生成。
5. 不允许根据 Run status 合成“分析任务”或“生成回答”等伪步骤。

## 5. 新增 Tool

1. 在 `src/tools/` 新增原子能力。
2. 定义稳定的 `name`、`description`、JSON schema 和 `ToolPolicy`。
   `ToolPolicy.timeout_seconds` 必须保持为正数；它是 Harness 统一执行超时的冻结能力配置。
3. 在 Tool 内完成输入校验和具体安全边界。
4. 在 `src/agent/tool_adapter.py` 的 host 集合或 `ProjectToolFactory` 中注册；数据 Tool
   必须由冻结的 revision context 构造，不能读取全局默认数据库。
5. 添加正常输入、非法输入、权限和业务错误测试。
6. 如 Tool 需要写文件或生成产物，确保 Runtime 能发出 artifact event。

Tool、Permission、Sandbox 的职责不同：Tool 描述调用方式；Permission 决定是否允许；Sandbox 执行强制边界。`LocalProcessSandbox` 是默认的开发 profile；需要更强隔离时可将 `KNOWLEDGE_AGENT_SANDBOX_BACKEND` 设为 `docker`，此时 Docker 不可用会明确失败而不会静默降级。不要把任一 profile 宣传成所有 Tool 自动拥有的通用 Manager。

## 6. 新增或修改 Skill

生产 Skill 有两个标准来源：

```text
skills/<skill-name>/SKILL.md                         # 宿主 Skill
plugins/<plugin>/skills/<skill-name>/SKILL.md        # Plugin 贡献的 Skill
```

frontmatter 至少包含：

```yaml
---
name: example-skill
description: 何时使用这个 Skill
allowed-tools: [rag_search]
metadata:
  version: "1.0"
  keywords: [示例, 关键词]
---
```

要求：

- name 使用 kebab-case，并与目录名一致。
- keyword 和 alias 必须确定性、无冲突。
- `allowed-tools` 只能缩小工具可见范围，不能批准高风险工具。
- instructions 写在 Markdown body。
- 添加 loader、routing 和 Runtime instructions 注入测试。
- 用户不需要在界面手动选择 Skill。

不要再新增 Python Skill 类；旧实现只保存在 `legacy/skills/`。

## 7. Sessions、Runs 与审批

SQLite schema 和 API payload 是兼容边界。修改相关代码时重点保护：

- message + Run 原子创建。
- 同一 Session 活跃 Run 唯一性。
- 终态 assistant message。
- Runtime event 与 Run status 的事务一致性。
- 多个 approval 全部决策后的恢复。
- SSE cursor、断线续传和去重。
- 取消、删除和 Session 切换的竞态。

客户端的 `approved_tools` 只能作为兼容元数据；实际授权必须来自服务端 PermissionService 和持久化决策。

## 8. RAG

RAG 分为两条路径：

- Query：`rag_search`，只读检索，不修改索引。
- Maintenance：`rag_reindex` / `make rag-index`，显式写索引并需要确认。

活跃查询路径使用 `SimpleReranker`，不会在检索过程中偷偷调用第二个 LLM。旧 LLM reranker 保存在 `legacy/rag/`。

RAG 改动后运行：

```bash
make retrieval-eval
make response-eval
```

检查 source hit、recall、context precision、keyword coverage、MRR 和回答 groundedness。

## 9. Memory

`ShortTermMemory` 默认使用确定性截断。需要模型摘要时，调用方必须显式注入 `Callable[[str], str]` summarizer；活跃 Memory 代码不得懒加载 `legacy.llm`。

新增长期记忆行为时，需要明确：

- 谁写入。
- 谁批准保存。
- namespace 如何隔离。
- 如何过期、删除和导出。

## 10. Evals

```text
src/evals/
├── trajectory/
│   ├── runner.py       # ScriptedRuntime 与 live Runtime adapter
│   ├── validators.py   # required / forbidden / order / limits
│   ├── cli.py
│   └── benchmark.py
├── retrieval/evaluator.py
├── response/evaluator.py
└── metrics.py
```

新增 trajectory case 时写清：

- goal 和 success criteria。
- required / forbidden / ordered tools。
- max tool calls、max iterations、duration。
- 预期 Skill、source、artifact 和回答关键词。
- live 模式与 dry 模式的差异。

dry eval 的 `ScriptedRuntime` 和 live eval 必须实现同一个 `AgentRuntime.stream()` 接口。禁止使用 `Agent.__new__`、ScriptedLLM 或旧 Tool loop。

## 11. Frontend

前端状态核心在 `frontend/src/hooks/useAgentWorkspace.ts`，但 Run activity 的语义转换集中在 `frontend/src/runSteps.ts`。

前端改动必须覆盖：

- 相同事件日志重复回放得到相同 step 和 ID。
- 历史 Session 由完整事件日志重建。
- 无事件日志时不显示伪步骤。
- SSE CRLF 跨 chunk、cursor resume 和 event dedupe。
- 取消、删除、切换任务和晚到响应竞态。
- approval resume / reject。
- failed / cancelled assistant message。
- Project 与 Recent 的分组、打开/取消文件夹选择、扫描轮询、表详情和
  `project_id` 继承。

验证：

```bash
cd frontend
npm test
npm run build
```

## 12. MCP 与保留扩展包

`src/mcp/` 和 `mcp_servers/` 是现有协议示例。新增 MCP server 时应提供 tools/resources/prompts schema、错误返回、安全范围和测试。

以下包定义边界；其中 Hooks、Commands、Subagents 已提供声明式契约，但仍由宿主
明确接入执行器：

- `hooks`
- `commands`
- `plugins`
- `subagents`
- `worktrees`
- `sandbox`
- `telemetry`

只有在能力接入真实生产流程并有测试后，才能把执行器接入默认流程；声明式
Definition/Registry 本身不拥有模型循环、权限或 Sandbox。

## 13. Legacy 规则

- `src/` 不得导入 `legacy/`。
- 默认 Make、API、React 和 Electron 命令不得执行 legacy。
- 旧代码修复仅用于保存其可读性，不应重新成为产品依赖。
- 新生产功能不得为了复用旧代码而增加 compatibility shim。

## 14. 质量门禁

完整验证：

```bash
make compile
make lint
make test
cd frontend && npm test
cd frontend && npm run build
git diff --check
```

新增行为至少需要一个能在改动前失败、改动后通过的测试。默认测试不得调用真实网络、真实 LLM 或下载模型。

## 15. 排查顺序

| 问题 | 优先检查 |
|---|---|
| 桌面无法启动 | Electron backend log、`make doctor`、API health |
| 对话失败 | durable failed event、provider/model/base URL/credential env |
| SSE 重复或断流 | event ID、cursor、CRLF chunk、dedupe |
| 审批无法恢复 | approvals 表、RunState checkpoint、全部 decision 是否完成 |
| Skill 不匹配 | SKILL.md frontmatter、keywords、alias 冲突 |
| Tool 被错误执行 | ToolPolicy、PermissionService、remembered decision |
| RAG 无结果 | documents、manifest、vector store、BM25、retrieval eval |
| UI 活动步骤异常 | 完整 event log 与 `runSteps.ts` 投影，不看 snapshot 合成状态 |
