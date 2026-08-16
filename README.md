<div align="center">

# Knowledge Agent

**本地优先的业务知识库数据 Agent — 标准 Runtime、持久化执行与桌面 Workbench**

[![Python](https://img.shields.io/badge/Python-3.12-3776ab?logo=python&logoColor=white)](https://python.org)
[![OpenAI Agents SDK](https://img.shields.io/badge/OpenAI_Agents_SDK-Runtime-111111)](https://openai.github.io/openai-agents-python/)
[![FastAPI](https://img.shields.io/badge/FastAPI-REST_%2B_SSE-009688?logo=fastapi&logoColor=white)](https://fastapi.tiangolo.com/)
[![React + Electron](https://img.shields.io/badge/React_%2B_Electron-Desktop-47848f?logo=electron&logoColor=white)](https://www.electronjs.org/)
[![License: MIT](https://img.shields.io/badge/License-MIT-green.svg)](./LICENSE)

[中文](#功能特性) · [English](#features)

</div>

---

## 功能特性

Knowledge Agent 是一个面向学习、工程实践和面试展示的本地业务知识与数据分析 Agent。正式架构使用 **OpenAI Agents SDK** 作为 Agent Runtime，通过 **FastAPI + SQLite + SSE** 提供持久化 thread/run 服务，并由 **React + TypeScript + Electron** 构成桌面 Workbench。

项目保留了透明的工具、RAG、Memory、MCP、Trace、Harness 和 Eval 实现，因此既采用标准 Agent Runtime，也能直接查看业务能力如何接入、工具为什么被调用、审批如何暂停和恢复运行，以及最终结果如何被验证。

核心执行路径：

```text
用户任务
  → React / Electron Workbench
  → FastAPI thread / message / run API
  → OpenAI Agents SDK Runner + RunState
  → RAG / SQL / Python / Chart 等工具
  → SQLite 持久化事件、审批、Trace 与产物
  → SSE 实时推送执行过程和最终回答
```

适合展示的问题示例：

- “复购率是怎么计算的？”
- “帮我查询各部门人数并画柱状图。”
- “先查 GMV 的业务定义，再分析月度销售趋势。”

| 模块 | 说明 |
|------|------|
| **OpenAI Agents SDK Runtime** | 使用 Agent、Runner、FunctionTool 和可序列化 RunState 执行任务，支持流式输出与人工审批后的恢复运行 |
| **持久化 Agent API** | FastAPI 提供 thread、message、run、event、approval 和 artifact 接口；SQLite 保存执行状态，页面刷新后仍可恢复 |
| **桌面 Workbench** | React + TypeScript 提供会话侧栏、流式对话、工具状态、审批卡片、来源、产物和 Trace Inspector |
| **Electron 桌面壳** | 安全 preload、context isolation、本地 Python 后端托管、健康检查和进程生命周期管理 |
| **11 个工具** | SQL、计算、文件、Python、网络搜索、图表、CSV、RAG 检索 / 统计 / 重建 |
| **1 个宿主 Skill + 4 个 Plugin Skills** | 宿主提供 `doc-qa`；`data-analyst` Plugin 提供 `query-data`、`analyze-data`、`visualize-data` 和 `write-analysis-report`，由主 Agent 按任务自动激活 |
| **RAG 检索增强** | 文档加载 → 切片 → 向量化 → 混合检索；查询路径与索引维护路径分离 |
| **4 层记忆系统** | 短期（滑动窗口）+ 长期（向量持久化）+ 情景（交互摘要）+ 工作（任务状态） |
| **Plugin、MCP 与扩展边界** | 已启用 `.codex-plugin/plugin.json` 与 Plugin Skill 发现；MCP 客户端 / 服务端可扩展外部能力；Hooks、Commands、Subagents、Worktrees 等明确标注当前状态 |
| **Runtime Events / Evals** | 持久化执行事件、工具轨迹评估、检索评估与回答质量评估 |
| **高风险确认** | Python、CSV 导入、RAG 重建等工具可中断运行，请求用户批准或拒绝后继续 |

## 技术栈

| 层级 | 技术 |
|------|------|
| Agent Runtime | OpenAI Agents SDK 0.19.x（Agent / Runner / FunctionTool / RunState） |
| 模型接入 | OpenAI 或通过 LiteLLM 使用 Anthropic / OpenAI-compatible provider |
| 服务端 | Python 3.12、FastAPI、Uvicorn、REST、Server-Sent Events |
| 状态存储 | SQLite（threads、messages、runs、events、approvals、artifacts） |
| 桌面端 | Electron，安全 preload、context isolation、Python 子进程与健康检查 |
| 前端 | React 18、TypeScript、Vite、Vitest |
| RAG | BM25；可选 sentence-transformers 本地向量模型 |
| 数据与图表 | SQLite、pandas、matplotlib、Plotly |
| MCP | Python MCP 客户端与服务端 |
| Legacy archive | 旧 ReAct、LLM adapter、多 Agent 和 Streamlit 代码仅保存在 `legacy/`，不属于产品入口 |

## 项目价值

- **学习价值**：每个核心模块都是透明实现，适合理解 Agent 与普通 Chatbot 的区别。
- **工程价值**：包含工具权限、持久化 run、SSE、trace、trajectory eval 和 CI，不只停留在 prompt demo。
- **业务价值**：以“知识库 + 数据库 + 图表分析”为主线，能演示真实数据分析 Agent 的执行闭环。
- **面试价值**：可以围绕 Agent Runtime、Tool、RAG、Memory、MCP、Eval、Trace 和人机审批清楚讲模块边界与工程取舍。

详细说明见：

- [docs/agent_architecture.md](docs/agent_architecture.md)：标准 Agent 项目模块拆解。
- [docs/value_proposition.md](docs/value_proposition.md)：项目价值、核心场景和边界。
- [docs/references.md](docs/references.md)：参考的大厂 / 主流 Agent 框架与借鉴边界。
- [docs/engineering_review.md](docs/engineering_review.md)：工程 review、真实操作风险和后续优化优先级。
- [my_own_learning/](my_own_learning/)：学习路径、面试讲法、demo 场景。

## 快速开始

### 环境要求

- Python **3.12**（项目限定 `>=3.12,<3.13`）
- [uv](https://docs.astral.sh/uv/)
- Node.js **22.12+** 与 npm（Electron 43 的运行要求）

### 安装与配置

```bash
# 自动安装/补齐 Python 3.12，创建虚拟环境并安装后端、开发和前端依赖
make setup

# 配置模型凭据
cp .env.example .env
# 默认配置使用 Anthropic；编辑 .env 填入 ANTHROPIC_API_KEY
# 如切换到 OpenAI provider，请同时设置 AGENT_LLM_PROVIDER、AGENT_LLM_MODEL 和 OPENAI_API_KEY

# 初始化示例业务数据库并检查环境
make init-db
make doctor
```

### 启动桌面应用（推荐）

```bash
make run-desktop
```

该命令启动 Vite 开发服务器和 Electron。Electron 会使用 `.venv/bin/python -m src.api.server` 启动本地 FastAPI 服务，默认监听 `127.0.0.1:8765`，并在 API version/runtime 握手通过后打开桌面窗口。若默认端口已被不兼容服务占用，桌面端会自动选择新的 loopback 端口；显式设置 `KNOWLEDGE_AGENT_API_PORT` 时则会给出清晰冲突错误。

### 启动 Web 开发模式

分别打开两个终端：

```bash
# Terminal 1：FastAPI，http://127.0.0.1:8765
make run-api

# Terminal 2：React / Vite
make run-web
```

### 构建并运行桌面版

```bash
make build-desktop
cd frontend && npm run start:desktop
```

也可以在 `frontend/` 中运行 `npm start`，先构建 renderer，再启动 Electron。

### 可选组件

```bash
# 安装 sentence-transformers，启用高质量本地向量模型
make setup-rag

```

旧 Streamlit、ReAct Agent 和自定义 LLM adapter 已归档到 `legacy/`，没有默认命令会执行它们。`make run-app` 为兼容旧命令名保留，但现在会启动 React Web 界面。

### 开发与测试

```bash
make test            # Python 编译检查 + pytest
make test-frontend   # Vitest + Electron Node tests
make lint            # Ruff
make check           # lint + Python tests + frontend tests
```

## 核心架构

### Runtime 与持久化执行

一次用户任务不是单次无状态 HTTP 调用，而是一个可观察、可暂停、可恢复的 run：

```text
Thread → User Message → Run → Runtime Events → Assistant Message
                         ├── Tool Calls
                         ├── Approval / Resume State
                         ├── Sources / Artifacts
                         └── Trace
```

- **OpenAI Agents SDK Runtime** 负责模型循环、工具调用、流式事件与 RunState。
- **AgentHarness** 拥有 Run 生命周期，把 Runtime 事件标准化并写入 SQLite；`RunService` 仅是兼容别名。
- **ToolRuntime** 把每个工具调用拆成 `intent → effect → settlement`：先保存参数、快照
  hash、幂等键和 replay policy，再执行外部效果，最后保存输出 hash / receipt 与最终
  Item。崩溃或取消竞争造成未知效果时，Run 会进入 `interrupted` 并等待 reconciliation，
  不会自动重放非幂等工具。
- **ExecutionSnapshot** 在创建 Run 的同一事务中冻结 Prompt、Plugin/Skill、Tool、Provider、策略和限制；恢复时不读取新的 live 能力。
- **FastAPI** 暴露 REST 资源和 SSE event stream。
- **React Workbench** 根据持久化事件渲染 token、工具进度、审批和 Inspector。
- **Electron** 负责本地应用窗口和 Python API 生命周期，不把 Node 权限暴露给 renderer。

### 工具与技能

- **工具** — 原子操作（查 SQL、读文件、执行 Python、生成图表）。
- **技能** — 面向任务的策略与推荐工具组合（数据分析 = 查询 + 处理 + 可视化 + 结论）。
- **权限策略** — 决定工具是否只读、是否访问外部系统、是否需要确认；不能只依赖 prompt 保证安全。

可通过 `GET /api/runs/{run_id}/tool-intents` 查看工具 intent，通过
`POST /api/tool-intents/{intent_id}/reconcile` 记录已应用、未应用、失败或取消的外部
效果证据。这个边界是 Harness 的可靠性职责，不由 Plugin 或 Skill 自己实现第二套循环。

当前生产目录中，`skills/doc-qa` 是宿主级 Skill；`plugins/data-analyst` 是可独立发现的能力包，贡献精确查询、探索分析、可视化和分析报告四个 Skills。唯一主 Agent 始终位于 `src/agent/`；Plugin 不拥有主 Agent，也不创建第二套模型循环。前端卡片只提交自然语言任务，不承担手动 Skill 模式选择。

### RAG 流程

```text
文档加载 → 切片 → 向量化 / BM25 → 混合检索 → 重排序 → 来源注入与 citation
```

### 记忆系统

| 类型 | 说明 |
|------|------|
| 短期 | 对话滑动窗口 |
| 长期 | 向量持久化，支持命名空间隔离 |
| 情景 | 历史交互摘要 |
| 工作 | 当前任务状态 |

## 向量化模型

核心安装可以使用内置轻量检索；运行 `make setup-rag` 后可启用以下 sentence-transformers 模型：

| 配置值 | 模型 | 维度 | 适用场景 |
|---|---|---|---|
| chinese | text2vec-base-chinese | 768 | 中文（默认配置） |
| multilingual | paraphrase-multilingual-MiniLM-L12-v2 | 384 | 多语言 |
| english | all-MiniLM-L6-v2 | 384 | 英文 |

## 常用命令

| 命令 | 说明 |
|---|---|
| `make setup` | 通过 `uv` 安装/补齐 Python 3.12，创建 `.venv` 并安装 Python 与前端依赖 |
| `make setup-rag` | 安装可选 sentence-transformers RAG 运行时 |
| `make setup-legacy` | 仅为阅读 / 验证 `legacy/` 归档代码安装可选依赖 |
| `make init-db` | 初始化示例业务数据库 |
| `make doctor` | 检查 Python、配置、数据库和运行环境 |
| `make run-desktop` | 启动 React + Electron 开发应用和本地 FastAPI |
| `make run-web` | 启动 React / Vite Web 开发服务器 |
| `make run-api` | 在 `127.0.0.1:8765` 启动 FastAPI |
| `make build-desktop` | 类型检查并构建 React renderer |
| `make run-app` | 兼容命令；启动 React / Vite Web 界面 |
| `make test` | 运行 Python 编译检查与 pytest |
| `make test-frontend` | 运行 Vitest 和 Electron Node tests |
| `make check` | Ruff + Python tests + frontend tests |
| `make trajectory-eval` / `make trajectory-eval-live` | 使用脚本 Runtime / 生产 Runtime 验证 Agent 任务轨迹 |
| `make retrieval-eval` | RAG 检索评估 |
| `make response-eval` | RAG 回答质量评估 |
| `make benchmark` / `make benchmark-live` | 兼容命令；运行新 `src/evals/` 基准测试 |
| `make harness` / `make harness-live` | 兼容别名；转发到 trajectory eval |
| `make rag-index` | 重建本地 RAG 索引 |
| `make rag-eval` | RAG 检索评估 |
| `make rag-response-eval` | RAG 回答质量评估 |

## 项目结构

```text
knowledge-agent/
├── config/settings.yaml          # 模型、Agent、数据库、RAG 与 Memory 配置
├── src/
│   ├── agent/                    # 唯一生产 Agent Runtime、instructions、tool adapter
│   ├── harness/                  # Run 生命周期、ToolRuntime、事件归约和恢复
│   ├── sessions/                 # Session store 与 Transcript 组装
│   ├── projects/                 # 文件夹 Project、CSV/Parquet 扫描、DuckDB 修订与查询
│   ├── runs/                     # Run 调度、事件、审批、取消和恢复
│   ├── api/                      # FastAPI REST / SSE transport 与兼容导出
│   ├── permissions/              # allow / ask / deny 权限决策
│   ├── tools/                    # Project SQL、文件、Python、图表、RAG 等原子工具
│   ├── skills/                   # 合并宿主与 Plugin Skills 的定义、加载和注册
│   ├── plugins/                  # .codex-plugin manifest 发现与校验
│   ├── rag/                      # 文档加载、索引、检索和重排序
│   ├── memory/                   # 短期、长期、情景与工作记忆
│   ├── mcp/                      # MCP 客户端
│   ├── evals/                    # trajectory、retrieval、response 评估
│   └── {hooks,commands,subagents,worktrees,sandbox,telemetry}/
│                                  # 已记录状态的标准扩展边界
├── frontend/
│   ├── src/                      # React + TypeScript Workbench
│   │   ├── api/                  # REST / SSE 客户端与 payload normalizer
│   │   ├── components/           # Sidebar、Conversation、Composer、Inspector
│   │   └── hooks/                # thread / run / event 状态管理
│   └── electron/                 # 安全 main/preload 与 Python 后端进程管理
├── mcp_servers/                  # MCP 服务端进程
├── data/
│   ├── agent_app.db              # 桌面端 thread / run 状态库（运行后生成）
│   ├── projects/                 # app 管理的不可变 Project DuckDB 修订（运行后生成）
│   ├── databases/default.db      # 仅供 legacy / 单元测试使用的示例 SQLite
│   ├── documents/                # 知识库文档
│   └── uploads/                  # 会话附件（运行后生成）
├── skills/                       # 宿主 Skill 内容；当前保留 doc-qa 能力
├── plugins/                      # 已发现的 Plugin 内容；当前包含 data-analyst 的 4 个 Skills
├── legacy/                       # 归档 ReAct、LLM、多 Agent、Streamlit
├── tests/                        # Python 单元、API、Runtime、架构与 eval 测试
├── requirements.txt             # 正式后端依赖
├── requirements-rag.txt         # 可选本地 embedding 依赖
└── requirements-legacy.txt      # 可选 Streamlit 依赖
```

## 规划中

- [x] 打开本地数据文件夹为 Project，并在多个 Thread 中复用不可变数据修订
- [ ] 扩展 trajectory / retrieval / response eval case，覆盖更多复杂工具轨迹
- [ ] 接入一个真实外部系统作为 MCP server 示例
- [ ] 为 memory 增加保存确认、过期、删除和隐私治理
- [ ] 增加 trace 报告导出，便于复盘 Agent 执行过程

## 参与贡献

详见 [CONTRIBUTING.md](CONTRIBUTING.md)。欢迎提 Issue 和 PR。

---

## Features

Knowledge Agent is a local-first business knowledge and data analysis agent for learning, engineering practice, and technical demonstrations. Its primary architecture uses the **OpenAI Agents SDK** as the runtime, a durable **FastAPI + SQLite + SSE** service, and a **React + TypeScript + Electron** desktop workbench.

The project keeps its tools, RAG, memory, MCP, tracing, harness, and evaluation layers transparent. You can inspect how business capabilities are bridged into a standard Agent runtime, why a tool was called, how a run pauses and resumes for human approval, and how its trajectory is verified.

```text
User task
  → React / Electron Workbench
  → FastAPI thread / message / run API
  → OpenAI Agents SDK Runner + RunState
  → RAG / SQL / Python / Chart tools
  → SQLite events, approvals, traces, and artifacts
  → SSE streaming back to the workbench
```

| Module | Details |
|--------|---------|
| **OpenAI Agents SDK Runtime** | Agent, Runner, FunctionTool, streaming, and serializable RunState for durable human-in-the-loop continuation |
| **Durable Agent API** | FastAPI resources for threads, messages, runs, events, approvals, and artifacts, persisted in SQLite |
| **Desktop Workbench** | React + TypeScript UI with session history, streaming chat, tool progress, approval cards, sources, artifacts, and trace inspection |
| **Electron Shell** | Secure preload, context isolation, local Python backend management, health checks, and clean shutdown |
| **11 Tools** | SQL, calculator, files, Python, web search, charts, CSV, and RAG query / stats / rebuild |
| **1 host Skill + 4 Plugin Skills** | The host provides `doc-qa`; the `data-analyst` Plugin contributes `query-data`, `analyze-data`, `visualize-data`, and `write-analysis-report`, activated automatically by the primary Agent |
| **RAG Pipeline** | Document loading, chunking, embeddings/BM25, hybrid retrieval, reranking, and citations |
| **4-Layer Memory** | Short-term, long-term, episodic, and working memory |
| **Plugin, MCP, and extension boundaries** | Active `.codex-plugin/plugin.json` and Plugin Skill discovery, Python MCP examples, and clearly documented Hooks, Commands, Subagents, Worktrees, and related boundaries |
| **Runtime Events / Evals** | Durable execution events, trajectory evaluation, retrieval evaluation, and response evaluation |
| **Risk Approval** | High-risk tools can pause a run and continue from serialized state after approval or rejection |

## Tech Stack

| Layer | Technology |
|-------|------------|
| Agent runtime | OpenAI Agents SDK 0.19.x |
| Model providers | OpenAI, or Anthropic / OpenAI-compatible providers through LiteLLM |
| Backend | Python 3.12, FastAPI, Uvicorn, REST, Server-Sent Events |
| Persistence | SQLite for threads, messages, runs, events, approvals, and artifacts |
| Desktop | Electron with a secure preload and managed Python process |
| Frontend | React 18, TypeScript, Vite, Vitest |
| RAG | BM25 with optional sentence-transformers embeddings |
| Data and charts | SQLite, pandas, matplotlib, Plotly |
| Legacy archive | Earlier ReAct, LLM adapter, multi-agent, and Streamlit code is preserved under `legacy/` and is not a product entry point |

## Project Value

- **Learning** — The core layers remain transparent, making the difference between an Agent and a conventional chatbot concrete.
- **Engineering** — Durable runs, approvals, SSE, traces, trajectory evaluation, and CI go beyond a prompt-only demo.
- **Business** — The knowledge-base + database + visualization workflow demonstrates a complete data-analysis loop.
- **Interview demos** — The project supports clear discussions of runtime boundaries, tools, RAG, memory, MCP, evaluation, tracing, and human approval.

See also:

- [docs/agent_architecture.md](docs/agent_architecture.md)
- [docs/value_proposition.md](docs/value_proposition.md)
- [docs/references.md](docs/references.md)
- [docs/engineering_review.md](docs/engineering_review.md)
- [my_own_learning/](my_own_learning/)

## Getting Started

### Prerequisites

- Python **3.12** (`>=3.12,<3.13`)
- [uv](https://docs.astral.sh/uv/)
- Node.js **22.12+** and npm (required by Electron 43)

### Install and Configure

```bash
# Ensure Python 3.12 is installed, create the virtualenv, and install backend/dev/frontend dependencies
make setup

# Configure the model provider
cp .env.example .env
# The default configuration uses Anthropic; add ANTHROPIC_API_KEY to .env
# For OpenAI, configure AGENT_LLM_PROVIDER, AGENT_LLM_MODEL, and OPENAI_API_KEY

make init-db
make doctor
```

### Run the Desktop App (Recommended)

```bash
make run-desktop
```

This starts Vite and Electron. Electron launches `.venv/bin/python -m src.api.server` on `127.0.0.1:8765` and opens the workbench only after the API version/runtime handshake succeeds. If the default port is occupied by an incompatible service, the desktop app chooses another loopback port; an explicitly configured `KNOWLEDGE_AGENT_API_PORT` instead produces a clear conflict error.

### Run in Web Development Mode

Use two terminals:

```bash
# Terminal 1: FastAPI at http://127.0.0.1:8765
make run-api

# Terminal 2: React / Vite
make run-web
```

### Build and Run the Desktop Renderer

```bash
make build-desktop
cd frontend && npm run start:desktop
```

Alternatively, run `npm start` inside `frontend/` to build the renderer and launch Electron.

### Optional Components

```bash
# Install sentence-transformers for higher-quality local embeddings
make setup-rag

```

The old Streamlit UI, ReAct Agent, and custom LLM adapters are archived under `legacy/`; no default command executes them. `make run-app` remains as a compatibility command and now starts the React web interface.

### Development and Tests

```bash
make test            # Python compile checks + pytest
make test-frontend   # Vitest + Electron Node tests
make lint            # Ruff
make check           # lint + Python tests + frontend tests
```

## Architecture

### Durable Runs

```text
Thread → User Message → Run → Runtime Events → Assistant Message
                         ├── Tool Calls
                         ├── Approval / Resume State
                         ├── Sources / Artifacts
                         └── Trace
```

- The **OpenAI Agents SDK runtime** owns the model loop, tools, streaming, and RunState.
- **AgentHarness** owns the Run lifecycle, normalizes runtime events, and persists them to SQLite; `RunService` remains only as a compatibility alias.
- **ExecutionSnapshot** freezes the Prompt, Plugin/Skill, Tool, Provider, policy, and limits atomically with each Run; recovery does not read live capabilities.
- **FastAPI** exposes REST resources and an SSE event stream.
- The **React workbench** renders tokens, tool progress, approvals, artifacts, and traces from durable state.
- **Electron** manages the local window and Python API lifecycle without exposing Node.js privileges to the renderer.

### Tools vs Skills

- **Tool** — An atomic operation such as SQL, file access, Python, or chart generation.
- **Skill** — A task strategy and recommended tool set, such as data analysis or document QA.
- **Tool policy** — Defines risk, access, and confirmation requirements independently of prompting.

In the production catalog, `skills/doc-qa` is host-owned while `plugins/data-analyst` contributes four independently discoverable Skills for querying, analysis, visualization, and reporting. The only primary Agent remains in `src/agent/`; a Plugin neither owns that Agent nor creates a second model loop. Capability cards submit natural-language tasks and do not act as manual Skill selectors.

### RAG Pipeline

```text
Load → Chunk → Embed / BM25 → Hybrid Retrieve → Rerank → Context and Citations
```

### Memory System

| Type | Description |
|------|-------------|
| Short-term | Sliding conversation window |
| Long-term | Vector persistence with namespace isolation |
| Episodic | Interaction summaries |
| Working | Current task state |

## Embedding Models

The core installation can use lightweight retrieval. Run `make setup-rag` to enable the following sentence-transformers models:

| Value | Model | Dims | Use Case |
|---|---|---|---|
| chinese | text2vec-base-chinese | 768 | Chinese (default configuration) |
| multilingual | paraphrase-multilingual-MiniLM-L12-v2 | 384 | Multilingual |
| english | all-MiniLM-L6-v2 | 384 | English |

## Commands

| Command | Description |
|---|---|
| `make setup` | Ensure Python 3.12 is installed with `uv`, create `.venv`, and install Python/frontend dependencies |
| `make setup-rag` | Install optional sentence-transformers dependencies |
| `make setup-legacy` | Install optional dependencies only for inspecting or validating archived `legacy/` code |
| `make init-db` | Initialize the sample business database |
| `make doctor` | Check Python, configuration, database, and runtime dependencies |
| `make run-desktop` | Start React + Electron and the managed FastAPI backend |
| `make run-web` | Start the React / Vite web development server |
| `make run-api` | Start FastAPI at `127.0.0.1:8765` |
| `make build-desktop` | Type-check and build the React renderer |
| `make run-app` | Compatibility command that starts the React / Vite web interface |
| `make test` | Run Python compile checks and pytest |
| `make test-frontend` | Run Vitest and Electron Node tests |
| `make check` | Run Ruff, Python tests, and frontend tests |
| `make trajectory-eval` / `make trajectory-eval-live` | Validate Agent trajectories with the scripted / production Runtime |
| `make retrieval-eval` | Run RAG retrieval evaluation |
| `make response-eval` | Run grounded response evaluation |
| `make benchmark` / `make benchmark-live` | Compatibility commands using the new `src/evals/` benchmark |
| `make harness` / `make harness-live` | Compatibility aliases for trajectory evaluation |
| `make rag-index` | Rebuild the local RAG index |
| `make rag-eval` | Run RAG retrieval evaluation |
| `make rag-response-eval` | Run RAG response evaluation |

## Project Structure

```text
knowledge-agent/
├── config/settings.yaml          # Model, Agent, database, RAG, and memory settings
├── src/
│   ├── agent/                    # Single production Runtime, instructions, tool adapter
│   ├── harness/                  # Run lifecycle, ToolRuntime, event reduction, and recovery
│   ├── sessions/                 # Session store and Transcript assembly
│   ├── projects/                 # Folder Projects, CSV/Parquet scans, DuckDB revisions, queries
│   ├── runs/                     # Run scheduling, events, approvals, cancellation, resume
│   ├── api/                      # FastAPI REST / SSE transport and compatibility exports
│   ├── permissions/              # allow / ask / deny decisions
│   ├── tools/                    # Project SQL, file, Python, chart, and RAG tools
│   ├── skills/                   # Definitions, loading, and registration for host and Plugin Skills
│   ├── plugins/                  # .codex-plugin manifest discovery and validation
│   ├── rag/                      # Loading, indexing, retrieval, and reranking
│   ├── memory/                   # Short-term, long-term, episodic, and working memory
│   ├── mcp/                      # MCP client
│   ├── evals/                    # Trajectory, retrieval, and response evaluation
│   └── {hooks,commands,subagents,worktrees,sandbox,telemetry}/
│                                  # Documented standard extension boundaries
├── frontend/
│   ├── src/                      # React + TypeScript workbench
│   │   ├── api/                  # REST / SSE client and payload normalization
│   │   ├── components/           # Sidebar, conversation, composer, inspector
│   │   └── hooks/                # Thread / run / event state management
│   └── electron/                 # Secure main/preload and Python process management
├── mcp_servers/                  # MCP server processes
├── data/
│   ├── agent_app.db              # Durable desktop state (created at runtime)
│   ├── projects/                 # App-managed immutable Project DuckDB revisions
│   ├── databases/default.db      # Sample SQLite used only by legacy/tests
│   ├── documents/                # Knowledge-base documents
│   └── uploads/                  # Thread attachments (created at runtime)
├── skills/                       # Host Skill content; currently retains the doc-qa capability
├── plugins/                      # Discovered Plugin content; currently data-analyst with 4 Skills
├── legacy/                       # Archived ReAct, LLM, multi-agent, and Streamlit code
├── tests/                        # Python unit, API, runtime, architecture, and eval tests
├── requirements.txt             # Primary backend dependencies
├── requirements-rag.txt         # Optional local embedding dependencies
└── requirements-legacy.txt      # Optional Streamlit dependency
```

## Roadmap

- [x] Open a local data folder as a Project and reuse immutable revisions across Threads
- [ ] Expand trajectory, retrieval, and response eval cases for complex tool trajectories
- [ ] Connect a real external system through MCP
- [ ] Add memory retention, expiry, deletion, and privacy controls
- [ ] Export trace reports for run reviews

## Contributing

See [CONTRIBUTING.md](CONTRIBUTING.md). Issues and pull requests are welcome.

---

## License

[MIT](./LICENSE)

---

<div align="center">
<sub>通过构建学习 Agent 核心技术：Runtime / Tool Use / RAG / Skills / MCP / Memory / Trace</sub>
<br>
<sub>Learn Agent engineering by building: Runtime / Tool Use / RAG / Skills / MCP / Memory / Trace</sub>
</div>
