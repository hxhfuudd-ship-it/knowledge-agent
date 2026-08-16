# Agent 项目参考来源与借鉴边界

这个项目的定位是学习型 Agent 工程骨架：参考主流 Agent 框架的架构思想，但不直接复制大段源码。这样既能保持开源合规，也能更清楚地展示自己对 Agent 底层机制的理解。

## 参考来源

| 来源 | 链接 | 主要学习点 |
|---|---|---|
| Claude Code public repository | https://github.com/anthropics/claude-code | commands、agents、skills、hooks、MCP、plugins、worktrees 等公开术语与扩展目录；本次结构复核固定在 commit `54cc51a08a5d3900e5abd02ad75a2ce46f3f008c` |
| OpenAI Agents SDK | https://github.com/openai/openai-agents-python | Agent、Tool、Guardrail、Handoff、Runner、Trace 的运行时抽象 |
| OpenAI Agents 文档 | https://openai.github.io/openai-agents-python/ | tracing、tool use、guardrails、handoffs、sessions、streaming |
| Model Context Protocol | https://modelcontextprotocol.io/docs/getting-started/intro | tools、resources、prompts、client/server、JSON-RPC 通信 |
| Anthropic MCP 发布说明 | https://www.anthropic.com/news/model-context-protocol | MCP 为什么适合连接外部系统和数据源 |
| Google Agent Development Kit | https://adk.dev/ | agent、tool、session、memory、eval、deployment 的工程分层 |
| Microsoft Agent Framework | https://learn.microsoft.com/en-us/agent-framework/overview/ | workflow、agent、middleware、telemetry、observability |
| AWS Bedrock Agents | https://docs.aws.amazon.com/bedrock/latest/userguide/agents-how.html | action group、knowledge base、guardrail、trace 的托管 Agent 结构 |
| LangGraph | https://docs.langchain.com/oss/python/langgraph/overview | 状态图、持久执行、人类确认、长期任务和可恢复 workflow |
| ByteDance DeerFlow | https://github.com/bytedance/deer-flow | 长任务 Agent、skills、sandbox、memory、file workspace、多 Agent 编排 |

## 借鉴原则

- 借鉴架构模式，不复制实现细节。
- 保留轻量实现，优先让学习者能看懂 Agent 的每个关键模块。
- 用项目自有接口隔离第三方 Runtime，并明确哪些能力已经实现、哪些只是保留边界。
- 对外展示时不夸大为生产级平台，强调“教学型、可验证、可扩展”。
- 不猜测 Claude Code、Codex 或其他产品未公开的私有内部类名。

## 本项目对应关系

| 主流能力 | 本项目位置 | 说明 |
|---|---|---|
| Agent Runtime | `src/agent/` | 唯一生产 `AgentRuntime`，OpenAI Agents SDK 只作为内部实现 |
| Session / Transcript / Run | `src/sessions/`、`src/runs/` | 持久会话、上下文组装、执行调度、checkpoint、durable events |
| Tool Use | `src/tools/` | 工具 schema、执行、输入校验和工具自身安全边界 |
| Permissions / Approval | `src/permissions/`、`src/runs/permission_requests.py` | `allow` / `ask` / `deny`、审批持久化与恢复 |
| Skills | `skills/*/SKILL.md`、`src/skills/` | 文件型 Skill 定义、自动匹配、instructions 与 Tool 可见范围 |
| RAG / Knowledge Base | `src/rag/`、`data/documents/` | 文档加载、切片、embedding、混合检索、citation、索引维护 |
| Memory | `src/memory/` | 短期、长期、情景、工作记忆；模型摘要器必须显式注入 |
| MCP Integration | `src/mcp/`、`mcp_servers/` | client/server、JSON-RPC stdio、tools/resources/prompts |
| Runtime events / Telemetry | `src/runs/events.py`、`src/telemetry/` | durable event 是当前 source of truth；共享 telemetry 包仍是保留边界 |
| Evals | `src/evals/` | trajectory、benchmark、retrieval、response 的 live/dry-run 验证 |
| Extensions | `src/hooks/`、`src/commands/`、`src/plugins/`、`src/subagents/`、`src/worktrees/` | 使用公开标准名称，但在有真实集成前不提供假 Manager |
| Legacy archive | `legacy/` | 旧 ReAct、LLM adapter、多 Agent、Python Skill 和 Streamlit，不进入生产路径 |
| Quality Gate | `Makefile`、`.github/workflows/ci.yml` | `make check`、pytest、ruff、GitHub Actions |

## 与成熟框架的区别

成熟框架通常提供更完整的状态持久化、分布式执行、权限系统、部署集成和监控平台。本项目故意保持较轻：每个模块都能直接打开源码学习，适合作为理解 Agent 工程基本构造的“透明版本”。
