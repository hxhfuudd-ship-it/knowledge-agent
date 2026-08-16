# Agent 架构说明

本项目使用一条生产 Agent 执行路径，并采用 Claude Code、Codex 等现代 Agent 产品公开使用的通用术语。这里的目标是让目录名直接表达职责，而不是猜测任何产品的私有内部实现。

## 1. 生产执行路径

```mermaid
flowchart LR
    UI["React / Electron"] --> API["FastAPI transport"]
    API --> Harness["AgentHarness"]
    Harness --> Runtime["ManagedRuntime"]
    Runtime --> SDK["OpenAI Agents SDK Runner"]
    SDK <--> Model["Model"]
    SDK --> ToolRuntime["ToolRuntime"]
    ToolRuntime <--> Tools["Host + revision-bound Tools"]
    Runtime --> Skills["Skill Registry"]
    Skills --> HostSkill["Host Skill: doc-qa"]
    Skills --> Plugins["Plugin Loader"]
    Plugins --> DataSkills["data-analyst Skills"]
    Harness <--> Sessions["SessionStore / Transcript"]
    Harness <--> Snapshot["ExecutionSnapshot"]
    Harness <--> Permissions["PermissionService"]
    API --> ProjectService["ProjectService"]
    ProjectService --> Revisions["Immutable DuckDB revisions"]
    ProjectService <--> Sessions
    Harness --> Events["Durable Runtime Events"]
    ToolRuntime <--> Sessions
    ToolRuntime --> Reconcile["Reconciliation"]
    Events --> UI
```

关键约束：

- `src/harness/service.py`（`AgentHarness`）是唯一生产 Run 生命周期拥有者；`RunService` 只是兼容 import alias。
- `src/agent/runtime.py` 是唯一生产模型—工具循环适配器。
- OpenAI Agents SDK 是 `src/agent/` 内部实现细节。
- FastAPI 只负责 REST、SSE、schema 和 HTTP 错误映射。
- Runtime 事件先持久化，再通过 SSE 发布；前端不伪造执行步骤。
- Electron 只复用通过 API version/runtime 握手的本地后端；默认端口被其他
  服务占用时使用新的 loopback 端口，并通过受限 IPC 把地址交给 renderer。
- `legacy/` 中的旧 ReAct 与 LLM adapter 不被生产代码导入。

## 2. 标准术语

| 名称 | 在本项目中的含义 |
|---|---|
| Agent | 一组 instructions、model 配置、Tools 和运行行为 |
| Runtime | 执行一次模型—工具循环的唯一入口 |
| Session | 可持久化、可重新打开并继续的会话 |
| Project | 一个用户选择的本地文件夹；拥有多个 Thread 和独立数据修订 |
| Project revision | 一次成功扫描生成的不可变 DuckDB + Catalog 快照 |
| Transcript | Session 中按顺序保存的对话上下文 |
| Run | 一条用户消息触发的一次执行尝试 |
| Tool | 模型可选择的原子能力 |
| Command | 用户显式选择的指令或工作流；不是模型自动选择的 Tool |
| Permission | 工具执行前的 `allow`、`ask` 或 `deny` 决策 |
| Sandbox | 对进程、文件系统或资源实际施加的执行边界 |
| Skill | 针对某类任务按需注入的 instructions 和允许工具范围 |
| Hook | 绑定真实生命周期事件的确定性扩展点 |
| Subagent | 具有隔离上下文、单独执行的 Agent 实例 |
| Plugin | 通过 manifest 发现、可独立分发的扩展包；可贡献 Skills 与资源，但不自动拥有主 Agent 或工具权限 |
| MCP | 外部 tools、resources 和 prompts 的协议边界 |
| Worktree | 与 Agent 任务关联的隔离源码工作区 |
| Telemetry | trace、span、usage、latency 和 error 观测 |
| Eval | 对结果、轨迹、检索或回答质量的可复现验证 |

本项目的 Harness 是项目拥有的 `src/harness/` 运行外壳；OpenAI Agents SDK 只是其中的 Runtime/Provider 适配实现。需要验证的具体行为使用 `evals` 表达。

## 3. 目录与职责

```text
src/
├── agent/          # 唯一生产 Runtime、instructions、SDK Tool bridge
├── harness/        # AgentHarness 生命周期、事件归约、Snapshot 与恢复边界
├── sessions/       # Session 持久化与 Transcript 组装
├── projects/       # 文件夹 Project、扫描、Catalog、DuckDB 修订与查询边界
├── runs/           # Run 调度、事件、审批、取消、恢复
├── api/            # REST / SSE transport 与兼容导出
├── tools/          # 原子业务能力
├── permissions/    # allow / ask / deny 决策
├── sandbox/        # 共享 sandbox 边界（local 默认，Docker 可选）
├── skills/         # 宿主与 Plugin Skill 的定义、加载、Registry
├── hooks/          # 保留的生命周期扩展边界
├── commands/       # 保留的用户显式工作流边界
├── plugins/        # .codex-plugin manifest 发现与校验
├── subagents/      # 保留的隔离 Agent 执行边界
├── worktrees/      # 保留的隔离源码工作区边界
├── mcp/            # MCP client
├── memory/         # Memory 实现；摘要器必须显式注入
├── rag/            # 文档加载、索引、检索、确定性重排
├── telemetry/      # 保留的共享观测边界
└── evals/
    ├── trajectory/ # 任务轨迹与 benchmark
    ├── retrieval/  # RAG 检索质量
    └── response/   # grounded response 质量
```

顶层内容目录：

- `skills/doc-qa/`：宿主级文档问答 Skill。迁移期保留的旧数据 Skill 会在对应 Plugin Skill 存在时从生产 Registry 中移除。
- `plugins/data-analyst/`：已启用的 Plugin 内容包，通过 `.codex-plugin/plugin.json` 声明并贡献四个数据分析 Skills。
- `legacy/`：旧 ReAct、LLM adapter、多 Agent、Python Skill 类和 Streamlit 归档。

依赖方向始终是“主 Agent / Runtime 加载 Plugin 能力”。唯一主 Agent 位于 `src/agent/`；`plugins/data-analyst/skills/*/agents/` 中的 YAML 是界面与宿主运行元数据，不是可执行 Agent，也不会创建第二套模型—工具循环。

## 4. Agent Runtime

位置：`src/agent/`

- `runtime.py` 定义项目自己的 `AgentRuntime` Protocol 和生产 `OpenAIAgentsRuntime`。
- `instructions.py` 保存基础 Agent instructions。
- `tool_adapter.py` 将项目 Tool 转成 SDK FunctionTool，并规范化工具输出。

`AgentHarness` 只依赖项目拥有的 `ManagedRuntime.execute(TurnRequest)`；旧 Runtime 通过显式 `LegacyRuntimeAdapter` 兼容。测试和离线 system benchmark 使用相同边界的 `ScriptedRuntime`，因此不需要构造第二套 Agent 或 LLM 循环。

## 5. Sessions、Transcript 与 Runs

位置：`src/sessions/`、`src/runs/`

- `SessionStore` 保留当前 SQLite 表、列、索引和事务边界。
- `Transcript` 按稳定顺序组装历史消息、附件上下文和当前 prompt。
- `AgentHarness` 创建、派发、取消、重试并恢复 Run；`api.state.run_service` 仅保留为兼容别名。
- Runtime 事件必须先写入 Store，再被 SSE 读取和发布。
- 人工审批使用可序列化 RunState / checkpoint；客户端传入的工具名不能自行授权。

外部 API 仍沿用 `thread` 命名以保持兼容；内部概念统一称为 Session。

### 5.2 Canonical Thread / Turn / Attempt / Item / Event

Phase 2 的持久化模型把一次用户意图与一次执行尝试明确分开：

```text
Thread
└── Turn（一次用户意图）
    ├── user_message Item
    └── Run / Attempt 1..n
        ├── agent_message / tool_call / approval_request / source / artifact Items
        └── canonical Events（per-Run sequence）
```

重试只创建同一 Turn 下的新 Attempt；审批恢复只增加原 Run 的
`resume_count`，不增加 `attempt_ordinal`。SQLite schema v3 负责确定性回填旧
数据，`SessionStore.create_turn_with_message_and_run()` 保证 Message、Turn、首个
Run 和 user Item 在一个事务中创建。

新写入的 Event 使用 slash-delimited canonical 名称并带 `sequence`、`turn_id`、
`item_id`；旧 REST/SSE 看到的 dot 名称由唯一
`src/harness/event_projector.py` 投影得到，不会双写两份事件。Event.id 仍是
SSE 的全局重连游标，sequence 只负责 Run 内重放顺序。

### 5.3 Run lifecycle 与并发写入

`src/harness/state_machine.py` 是唯一的状态迁移定义：

```text
queued → in_progress → waiting_for_approval → in_progress
                    ├→ completed / failed
                    ├→ cancelling → cancelled / interrupted
                    └→ interrupted
```

SQLite 仍保留 v1 的 `status` 列，因此 `cancelling` 由
`running + cancel_requested` 投影，`interrupted` 由 `failed` 加
`effect_unknown / needs_reconciliation` 结构化结果投影。终态不可重新打开。
`SessionStore` 的生命周期更新使用 compare-and-set；`EventReducer` 输出的一组
Action 通过 `apply_reducer_actions()` 在同一事务中写入 Event、Item、Approval 和
Run，避免半写入。

### 5.1 ExecutionSnapshot

每个新 Run 在创建事务中冻结一份不可变的 `ExecutionSnapshot`，保存本次执行实际使用的基础 instructions、启用的 Plugin/Skill 声明、Tool schema/policy/实现指纹、Provider/model 配置（仅保留 credential reference）、policy/sandbox profile 和循环限制。

- queued、running、审批暂停和 retry Run 不重新读取 live Plugin Registry。
- retry 默认复制来源 Run 的 Snapshot；需要最新能力时必须显式创建新的执行尝试。
- SDK checkpoint 与 Snapshot hash 绑定；hash、Tool schema、policy 或实现指纹不一致时返回结构化 `capability_mismatch`，不静默替换能力。
- Snapshot 正文只供 Harness 恢复和审计，v1 REST/SSE 不直接暴露。
- Project Run 的 schema v2 Snapshot 额外冻结 `project_id`、root/revision/catalog hash、
  DuckDB engine 和表名集合；Runtime 只能用这些身份由宿主解析对应修订。

### 5.4 Folder-backed Project

`ProjectService` 是本地文件夹数据生命周期的唯一应用服务：Electron 只通过受限
directory-picker IPC 返回用户选择的路径；服务端规范化路径、异步扫描 CSV/Parquet，
在 app-data 下建立不可变 DuckDB revision，并将成功修订原子设为 active。源文件夹
保持只读，扫描失败不会替换上一份可用修订。

Project Thread 在创建时永久绑定 `project_id`。新 Run 把当时的 active revision 写入
Run 与 ExecutionSnapshot；retry 继续使用来源 Run 的 revision。共享
`ProjectToolFactory` 同时用于 Snapshot 构建和 Runtime 执行，只在 Project context
存在时提供 `list_tables`、`describe_table`、`sql_query`。Recent Thread 不会获得
`default.db` 或 `csv_import` 的隐式数据上下文。

## 6. Tools、Permissions 与 Sandbox

这三个概念不能混在一起：

- Tool schema 说明“如何调用”。
- Permission 决定“当前是否允许调用”。
- Sandbox 限制“即使允许调用，实际最多能影响什么”。

`src/permissions/` 是权限决策的唯一来源。当前真实行为包括低风险允许、高风险请求确认，以及持久化的批准 / 拒绝。`src/sandbox/` 为 PythonTool 提供显式的本地进程 profile，并支持通过 `KNOWLEDGE_AGENT_SANDBOX_BACKEND=docker` 切换到 Docker profile；其他 Tool 仍使用各自的资源范围校验，不能把这套边界描述成所有 Tool 都默认拥有的通用隔离。

### 6.1 Tool intent / effect / settlement

工具调用不是一次不可观察的函数调用，而是 Harness 管理的三阶段协议：

1. `intent`：在 Tool 真正执行前写入工具名、规范化参数及 hash、执行快照 hash、预留的 Tool Item、幂等键和 `replay_policy`。
2. `effect`：ToolRuntime 通过具体 Tool / Sandbox 执行外部效果；这一阶段不会直接修改 Run 的终态。
3. `settlement`：原子写入成功/失败、输出 hash、receipt/reference 和最终 Item 状态。

当前实现位于 `src/harness/tool_runtime.py` 与 `SessionStore.tool_intents`。ToolPolicy 的
`timeout_seconds` 会被冻结在 Tool capability snapshot 中，并由 SDK bridge 统一施加；Run
取消在 Effect 开始前会阻止新的 Tool 执行。canonical Event
依次使用 `tool/intent`、`tool/effect`、`tool/settled`；旧 v1 客户端仍可看到
兼容的 Tool Event。`safe`、`downstream_idempotent`、`verify_before_retry` 和 `never`
是唯一允许的重放策略。

`AgentHarness.retry()` 会先运行 `assess_replay()`：普通失败 Run 也会检查已经结算的
Tool，避免“模型失败但副作用已应用”时再次执行。`verify_before_retry` 只能通过宿主注册的
Tool-specific verifier 放行；对 `effect_unknown` 的 verifier 结果会先写入一次
reconciliation，再重新评估重试资格。这一步是重试资格校验，不是第二套模型循环，也不会
自动调用 Tool 的 `execute()` 作为 verifier。`downstream_idempotent` 只有在 settlement
中记录了与原 intent 匹配的 `idempotency_key_enforced=true` 证据时才会放行。
这里的 retry 是在同一 Turn 下创建新的 Attempt 并重新运行模型，不是逐 Tool 的确定性
replay。每个 intent 同时保留兼容的 per-Attempt `idempotency_key`，以及基于 Turn、Tool、
规范化参数和调用序号生成的 `logical_idempotency_key`；当重试能够匹配源 Attempt 的同一
Tool 调用时，Harness 会复用后者，供下游 API 做跨 Attempt 去重。若模型在重试中产生了
全新的 Tool 调用，则会分配新的逻辑键，不能把语义不同的操作误合并。

超时发生在 Effect 已开始之后时，底层线程不能被 Python 强制终止，Tool 会以
`effect_unknown` 结算并要求 reconciliation；因此 Harness 不会把超时误报成可安全重放的
普通失败。

如果进程在可能产生外部效果后崩溃、取消或无法完成 settlement，Run 会投影为
`interrupted`（v1 仍显示 `failed`），并带 `needs_reconciliation=true`。只有已经进入
`effect` 的 intent 才会进入这个未知边界；仍停留在 `intent` 的调用会被明确结算为
`not_applied`。未知效果默认不会自动重放；宿主可以注册 Tool-specific verifier，或操作员
先通过 `/api/runs/{run_id}/tool-intents` 查看 intent，再用
`POST /api/tool-intents/{intent_id}/reconcile` 记录 `applied`、`not_applied`、
`failed` 或 `cancelled` 的证据。只有核对完成且 replay gate 放行时，Harness 才允许创建
新的 retry Attempt；历史 Run 本身永远不会被重新打开。

## 7. Skills 与 Plugins

位置：`skills/`、`plugins/`、`src/skills/`、`src/plugins/`

- 宿主级 `doc-qa` 由 `skills/doc-qa/SKILL.md` 提供，负责知识库文档、业务规则和指标定义等来源约束问题。
- `data-analyst` Plugin 提供 `query-data`、`analyze-data`、`visualize-data` 和 `write-analysis-report`，分别负责精确查询、探索分析、图表和正式分析报告。
- Plugin Skill 的 `SKILL.md` 使用标准发现字段 `name`、`description`；详细流程保留在正文，references、scripts、assets 和 evaluations 作为同一 Skill 的受限资源被校验和索引。
- `agents/openai.yaml` 仅承载展示名称、简介和默认示例等 UI 元数据；`agents/knowledge-agent.yaml` 承载本宿主的工具范围、兼容 alias 和路由样例。两者都不代表运行时 Agent。
- Plugin loader 发现 `plugins/*/.codex-plugin/plugin.json`，验证名称、版本、Skill 路径、重复标识和目录边界，再将不可变定义交给 Skill Registry。
- Registry 合并宿主与启用的 Plugin Skills；Plugin 替代能力存在时，不再把迁移期旧版 `data-analysis`、`sql-expert` 和 `report-generation` 注册为重复能力。
- Runtime 根据用户任务自动激活相关 Skill 并注入其 instructions；前端能力卡片只发送自然语言 prompt，不提供手动 Skill 模式切换。
- Skill 只会缩小或建议 Tool 范围。Permission 仍是 `allow`、`ask`、`deny` 的唯一决策来源，Plugin manifest 和 Skill instructions 都不能授权工具。

当前 Plugin loader 只发现和验证声明式内容，不执行 Plugin 任意代码、不安装依赖，也不创建额外模型循环。Skill scripts 只是受作用域约束的资源，必须通过明确的宿主包装器和现有权限 / sandbox 边界才能执行。

## 8. Durable Events 与前端

React Workbench 以 canonical Items/Events 作为最终重放事实（迁移期保留 v1
normalizer），根据后端持久化事件显示执行过程，包括：

- Skill 选择。
- Runtime step。
- Tool start / result / error。
- Permission request / decision。
- Source、artifact 和 handoff。
- Run completed / failed / cancelled。

前端重放规则：按 Attempt ordinal 分组、按 Run sequence 排序、按 Event.id 去重；
最终 Item 覆盖流式 delta，retry 保留在同一 Turn 下，且不伪造 reasoning/plan Item。
前端 `useAgentWorkspace` 先保留 v1 Run/SSE 兼容视图，再按准确的 `turn_id` 或
`trigger_message_id` hydrate canonical Turn；durable Items 会投影 Tool、Approval、
Source、Artifact 和最终 Agent Message。canonical 查询失败不会把健康的 v1 连接
错误标记为离线。

重新打开 Session 时，同一组事件必须生成相同顺序和相同 ID 的活动步骤。没有事件日志时，不根据 Run 状态虚构“分析任务”或“生成回答”步骤。

## 9. Evals

位置：`src/evals/`

- `trajectory` 校验 required / forbidden / ordered tools、调用次数、Skill、source、artifact、耗时和 iteration 限制。
- `retrieval` 评估命中、召回、上下文精度、关键词覆盖和 MRR。
- `response` 评估回答是否被检索上下文支撑。
- `system` 通过真实 `AgentHarness`、SQLite、审批和恢复路径评估完成、失败、取消、重启恢复及 Snapshot mismatch。
- dry-run 使用实现 `ManagedRuntime.execute()` 的 `ScriptedRuntime`。
- live eval 实例化或注入生产 `OpenAIAgentsRuntime`；不会调用 legacy Agent。

常用命令：

```bash
make trajectory-eval
make retrieval-eval
make response-eval
make system-benchmark
```

带 `-live` 的命令会调用真实模型，只应在明确配置凭据并接受成本时运行。

## 10. 扩展边界状态

| 包 | 当前状态 |
|---|---|
| `hooks` | Contract；支持标准生命周期名称和确定性匹配，执行器仍由宿主接入 |
| `commands` | Contract；显式 Slash Command 可解析并展开为 Harness prompt，未绕过主 Runtime |
| `plugins` | Active；发现并校验 `.codex-plugin/plugin.json`，当前加载 `data-analyst` 的四个 Skills；不执行任意 Plugin 代码 |
| `subagents` | Contract；可创建隔离、可追踪 Subagent request，Runner 仍由宿主显式接入 |
| `worktrees` | Reserved；没有执行 Git 操作 |
| `sandbox` | Partial；local 默认提供进程边界，Docker 可选提供 network/filesystem/resource boundary；其他 Tool 仍需各自接入 |
| `telemetry` | Reserved；当前 durable Run events 仍是 source of truth |

`hooks`、`commands`、`subagents` 现在提供不可变的宿主契约和确定性 Registry，但并不创建第二套 Agent loop：Hook 必须经宿主执行器与 Sandbox，Command 只展开为普通 Harness prompt，Subagent 只生成显式隔离请求。`plugins` 的实现范围仍为 manifest / Skill 发现和校验；主 Agent、Run 生命周期、权限、Session 与工具仍由宿主拥有。

## 11. Legacy 边界

`legacy/` 保存旧实现以便学习和对照，但遵守两条硬规则：

1. `src/` 不得导入 `legacy/`。
2. 默认 Make、API、Web 和 Electron 命令不得执行 legacy ReAct 或 Streamlit。

`make run-app` 仅作为旧命令名兼容入口，现在启动 React Web 界面。

## 12. 架构验收

```bash
make compile
make lint
make test
cd frontend && npm test
cd frontend && npm run build
git diff --check
```

`tests/test_architecture.py` 另外保证：

- SDK import 只出现在 `src/agent/`。
- 生产源码不导入 `legacy/` 或旧包名。
- `src/agent/runtime.py` 是唯一生产 model-tool loop。
- Plugin loader 只能发现和校验受支持的 manifest / Skill 内容，Reserved 扩展包没有伪造实现。
- Streamlit 不会重新成为产品入口。
