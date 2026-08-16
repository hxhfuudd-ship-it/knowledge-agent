"""Streamlit 主界面 - 展示所有模块"""
from html import escape
import json
import re
import sqlite3
from pathlib import Path
from urllib.parse import unquote, urlparse

import streamlit as st

from legacy.agent.core import Agent
from src import config
from src.path_utils import normalize_project_name, resolve_under, table_name_from_filename

st.set_page_config(page_title="知识库数据 Agent", page_icon="🤖", layout="wide")
st.markdown(
    """
    <style>
    :root {
        --agent-bg: #f8fafc;
        --agent-card: #ffffff;
        --agent-card-soft: #f8fafc;
        --agent-border: #e5e7eb;
        --agent-border-strong: #d1d5db;
        --agent-text: #111827;
        --agent-muted: #6b7280;
        --agent-subtle: #9ca3af;
        --agent-primary: #2563eb;
        --agent-primary-soft: #eff6ff;
        --agent-green: #059669;
        --agent-orange: #d97706;
        --agent-red: #dc2626;
        --agent-shadow: 0 1px 2px rgba(15, 23, 42, 0.06);
    }
    .stApp {
        background: var(--agent-bg);
    }
    header[data-testid="stHeader"] {
        height: 0;
        min-height: 0;
        background: transparent;
    }
    [data-testid="stToolbar"],
    [data-testid="stDecoration"],
    #MainMenu,
    footer {
        display: none !important;
    }
    .topbar {
        border: 1px solid var(--agent-border);
        border-radius: 16px;
        padding: 10px 14px;
        background: rgba(255, 255, 255, 0.94);
        box-shadow: var(--agent-shadow);
        display: flex;
        align-items: center;
        justify-content: space-between;
        gap: 12px;
        margin-bottom: 12px;
    }
    .brand {
        display: flex;
        align-items: center;
        gap: 10px;
    }
    .brand-mark {
        width: 28px;
        height: 28px;
        border-radius: 9px;
        background: linear-gradient(135deg, #111827, #2563eb);
        color: #ffffff;
        display: inline-flex;
        align-items: center;
        justify-content: center;
        font-size: 14px;
        font-weight: 800;
    }
    .brand-title {
        color: var(--agent-text);
        font-size: 14px;
        font-weight: 780;
        line-height: 1.1;
    }
    .brand-subtitle {
        color: var(--agent-muted);
        font-size: 12px;
        margin-top: 2px;
    }
    .topbar-actions {
        display: flex;
        flex-wrap: wrap;
        justify-content: flex-end;
        gap: 7px;
    }
    .status-pill {
        display: inline-flex;
        align-items: center;
        gap: 6px;
        padding: 5px 9px;
        border-radius: 999px;
        border: 1px solid var(--agent-border);
        background: #ffffff;
        color: #374151;
        font-size: 12px;
        font-weight: 650;
    }
    .status-dot {
        width: 7px;
        height: 7px;
        border-radius: 999px;
        background: var(--agent-green);
        box-shadow: 0 0 0 3px rgba(5, 150, 105, 0.12);
    }
    .workbench-card {
        border: 1px solid var(--agent-border);
        border-radius: 16px;
        background: #ffffff;
        box-shadow: var(--agent-shadow);
        padding: 14px;
        margin-bottom: 12px;
    }
    .inspector-card {
        border: 1px solid var(--agent-border);
        border-radius: 16px;
        background: #ffffff;
        box-shadow: var(--agent-shadow);
        padding: 14px;
        margin-bottom: 12px;
    }
    .inspector-title {
        color: var(--agent-text);
        font-size: 14px;
        font-weight: 760;
        margin-bottom: 6px;
    }
    .inspector-caption {
        color: var(--agent-muted);
        font-size: 12px;
        line-height: 1.55;
        margin-bottom: 12px;
    }
    .kv-row {
        display: flex;
        justify-content: space-between;
        gap: 12px;
        border-top: 1px solid #f3f4f6;
        padding: 8px 0;
        color: var(--agent-muted);
        font-size: 12px;
    }
    .kv-row strong {
        color: var(--agent-text);
        font-weight: 700;
        text-align: right;
    }
    .flow-wrap {
        display: flex;
        flex-wrap: wrap;
        align-items: center;
        gap: 6px;
        margin: 8px 0 4px 0;
    }
    .flow-node {
        border: 1px solid var(--agent-border);
        border-radius: 999px;
        padding: 6px 9px;
        background: #ffffff;
        color: #374151;
        font-size: 12px;
        font-weight: 680;
    }
    .flow-node.ok {
        border-color: #bfdbfe;
        background: #eff6ff;
        color: #1d4ed8;
    }
    .flow-node.err {
        border-color: #fecaca;
        background: #fef2f2;
        color: #b91c1c;
    }
    .flow-arrow {
        color: var(--agent-subtle);
        font-size: 12px;
    }
    .source-card {
        border: 1px solid var(--agent-border);
        border-radius: 12px;
        padding: 10px;
        background: #ffffff;
        margin-bottom: 8px;
    }
    .source-meta {
        color: var(--agent-muted);
        font-size: 11px;
        margin-bottom: 5px;
    }
    .source-body {
        color: #374151;
        font-size: 12px;
        line-height: 1.55;
    }
    .artifact-card {
        border: 1px solid var(--agent-border);
        border-radius: 12px;
        padding: 10px;
        background: #ffffff;
        margin-bottom: 8px;
    }
    .learning-step {
        border-left: 3px solid #bfdbfe;
        padding: 6px 0 6px 10px;
        margin-bottom: 8px;
        color: #374151;
        font-size: 12px;
        line-height: 1.55;
    }
    .module-card-lite {
        min-height: 168px;
        border: 1px solid var(--agent-border);
        border-radius: 14px;
        background: #ffffff;
        box-shadow: var(--agent-shadow);
        padding: 16px;
        display: flex;
        flex-direction: column;
        justify-content: flex-start;
        margin-bottom: 12px;
    }
    .module-title-lite {
        color: var(--agent-text);
        font-size: 22px;
        line-height: 1.2;
        font-weight: 760;
        letter-spacing: -0.03em;
        margin-bottom: 12px;
    }
    .module-desc-lite {
        color: var(--agent-muted);
        font-size: 13px;
        line-height: 1.55;
    }
    [data-testid="stAppViewContainer"] .main .block-container,
    [data-testid="stMainBlockContainer"] {
        max-width: 1240px;
        padding-top: 0.8rem !important;
        padding-bottom: 5rem !important;
    }
    [data-testid="stSidebar"] {
        background: #ffffff;
        border-right: 1px solid var(--agent-border);
    }
    [data-testid="stSidebarHeader"] {
        height: 1rem;
        min-height: 1rem;
    }
    [data-testid="stSidebar"] [data-testid="stSidebarUserContent"] {
        padding-top: 0.6rem !important;
    }
    .stButton > button {
        border-radius: 10px;
        border: 1px solid var(--agent-border);
        background: #ffffff;
        color: #374151;
        font-weight: 650;
        box-shadow: var(--agent-shadow);
    }
    .stButton > button:hover {
        border-color: #bfdbfe;
        color: #1d4ed8;
        background: #f8fbff;
    }
    [data-testid="stExpander"] {
        border: 1px solid var(--agent-border);
        border-radius: 14px;
        background: #ffffff;
        box-shadow: var(--agent-shadow);
    }
    [data-testid="stDataFrame"] {
        border: 1px solid var(--agent-border);
        border-radius: 12px;
        overflow: hidden;
    }
    .hero-card {
        border: 1px solid var(--agent-border);
        border-radius: 18px;
        padding: 22px 24px;
        background: #ffffff;
        box-shadow: var(--agent-shadow);
        color: var(--agent-text);
        margin-bottom: 14px;
    }
    .hero-eyebrow {
        display: inline-flex;
        align-items: center;
        gap: 8px;
        padding: 4px 9px;
        border-radius: 999px;
        background: var(--agent-primary-soft);
        color: #1d4ed8;
        border: 1px solid #dbeafe;
        font-size: 12px;
        font-weight: 700;
        letter-spacing: 0.01em;
        margin-bottom: 12px;
    }
    .hero-title {
        font-size: 32px;
        line-height: 1.1;
        font-weight: 760;
        letter-spacing: -0.03em;
        margin: 0 0 8px 0;
    }
    .hero-subtitle {
        max-width: 820px;
        color: var(--agent-muted);
        font-size: 14px;
        line-height: 1.75;
        margin-bottom: 14px;
    }
    .hero-pills {
        display: flex;
        flex-wrap: wrap;
        gap: 8px;
    }
    .hero-pill {
        padding: 5px 9px;
        border-radius: 999px;
        background: #f9fafb;
        border: 1px solid var(--agent-border);
        color: #374151;
        font-size: 12px;
        font-weight: 650;
    }
    .metric-grid {
        display: grid;
        grid-template-columns: repeat(4, minmax(0, 1fr));
        gap: 10px;
        margin: 10px 0 16px 0;
    }
    .metric-card {
        border: 1px solid var(--agent-border);
        border-radius: 14px;
        padding: 14px 15px;
        background: var(--agent-card);
        box-shadow: var(--agent-shadow);
    }
    .metric-label {
        color: var(--agent-muted);
        font-size: 12px;
        margin-bottom: 5px;
        font-weight: 650;
    }
    .metric-value {
        color: var(--agent-text);
        font-size: 24px;
        font-weight: 760;
        line-height: 1.05;
        letter-spacing: -0.02em;
    }
    .metric-help {
        color: var(--agent-muted);
        font-size: 12px;
        margin-top: 7px;
    }
    .run-panel {
        border: 1px solid var(--agent-border);
        border-radius: 16px;
        padding: 14px 15px;
        background: #ffffff;
        box-shadow: var(--agent-shadow);
        margin: 10px 0 16px 0;
    }
    .run-title {
        color: var(--agent-text);
        font-size: 14px;
        font-weight: 760;
        margin-bottom: 8px;
    }
    .run-steps {
        display: grid;
        grid-template-columns: repeat(5, minmax(0, 1fr));
        gap: 8px;
    }
    .run-step {
        border: 1px solid var(--agent-border);
        border-radius: 12px;
        background: #f9fafb;
        padding: 9px 9px;
        color: var(--agent-muted);
        font-size: 12px;
        font-weight: 650;
        text-align: center;
    }
    .run-step strong {
        display: block;
        color: var(--agent-text);
        font-size: 12px;
        margin-bottom: 2px;
    }
    .section-title {
        display: flex;
        align-items: center;
        gap: 9px;
        color: var(--agent-text);
        font-size: 18px;
        font-weight: 760;
        letter-spacing: -0.02em;
        margin: 12px 0 8px 0;
    }
    .section-caption {
        color: var(--agent-muted);
        margin: -2px 0 14px 0;
    }
    .tool-chip {
        display: inline-flex;
        align-items: center;
        gap: 6px;
        padding: 5px 10px;
        border-radius: 999px;
        background: var(--agent-card-soft);
        border: 1px solid var(--agent-border);
        color: #374151;
        font-size: 12px;
        font-weight: 650;
        margin: 0 6px 6px 0;
    }
    .trace-chip {
        display: inline-flex;
        align-items: center;
        gap: 6px;
        padding: 4px 9px;
        border-radius: 999px;
        background: #ffffff;
        border: 1px solid var(--agent-border);
        color: var(--agent-muted);
        font-size: 12px;
        margin: 0 5px 5px 0;
    }
    .risk-low { background: #ecfdf5; color: #047857; border-color: #d1fae5; }
    .risk-medium { background: #fffbeb; color: #b45309; border-color: #fde68a; }
    .risk-high { background: #fef2f2; color: #b91c1c; border-color: #fecaca; }
    .sidebar-title {
        font-size: 20px;
        font-weight: 780;
        color: var(--agent-text);
        margin-bottom: 4px;
    }
    .sidebar-caption {
        color: var(--agent-muted);
        font-size: 13px;
        margin-bottom: 14px;
    }
    div[data-testid="stChatMessage"] {
        border-radius: 16px;
        border: 1px solid var(--agent-border);
        background: #ffffff;
        box-shadow: var(--agent-shadow);
        padding: 0.6rem 0.8rem;
    }
    div[data-testid="stStatusWidget"] {
        visibility: hidden;
        height: 0;
        position: fixed;
    }
    @media (max-width: 900px) {
        .metric-grid {
            grid-template-columns: repeat(2, minmax(0, 1fr));
        }
        .run-steps {
            grid-template-columns: repeat(2, minmax(0, 1fr));
        }
        .hero-title {
            font-size: 32px;
        }
    }
    </style>
    """,
    unsafe_allow_html=True,
)

PROJECT_ROOT = Path(__file__).resolve().parents[2]
DATABASES_DIR = PROJECT_ROOT / "data" / "databases"
DATABASES_DIR.mkdir(parents=True, exist_ok=True)
CHARTS_DIR = PROJECT_ROOT / "data" / "charts"
IMAGE_MARKDOWN_RE = re.compile(r"!\[([^\]]*)\]\(([^)]+)\)")


def get_projects():
    return sorted([f.stem for f in DATABASES_DIR.glob("*.db")])


def html_escape(value):
    return escape(str(value), quote=True)


def get_db_tables():
    db_path = PROJECT_ROOT / config.get("database.path", "data/databases/default.db")
    try:
        with sqlite3.connect(str(db_path)) as conn:
            tables = conn.execute("SELECT name FROM sqlite_master WHERE type='table' ORDER BY name").fetchall()
            result = {}
            for (t,) in tables:
                cols = conn.execute("PRAGMA table_info([%s])" % t).fetchall()
                result[t] = [c[1] for c in cols]
            return result
    except sqlite3.Error:
        return {}


def get_db_row_count(tables):
    db_path = PROJECT_ROOT / config.get("database.path", "data/databases/default.db")
    total = 0
    try:
        with sqlite3.connect(str(db_path)) as conn:
            for table_name in tables:
                total += conn.execute("SELECT COUNT(*) FROM [%s]" % table_name).fetchone()[0]
    except sqlite3.Error:
        return 0
    return total


def count_files(path, suffixes=None):
    if not path.exists():
        return 0
    files = [item for item in path.iterdir() if item.is_file()]
    if suffixes:
        suffixes = {suffix.lower() for suffix in suffixes}
        files = [item for item in files if item.suffix.lower() in suffixes]
    return len(files)


def list_files(path, suffixes=None):
    if not path.exists():
        return []
    files = sorted([item for item in path.iterdir() if item.is_file()], key=lambda p: p.name)
    if suffixes:
        suffixes = {suffix.lower() for suffix in suffixes}
        files = [item for item in files if item.suffix.lower() in suffixes]
    return files


def get_table_preview(table_name, limit=5):
    db_path = PROJECT_ROOT / config.get("database.path", "data/databases/default.db")
    try:
        with sqlite3.connect(str(db_path)) as conn:
            conn.row_factory = sqlite3.Row
            rows = conn.execute("SELECT * FROM [%s] LIMIT ?" % table_name, (limit,)).fetchall()
            return [dict(row) for row in rows]
    except sqlite3.Error:
        return []


def get_table_count(table_name):
    db_path = PROJECT_ROOT / config.get("database.path", "data/databases/default.db")
    try:
        with sqlite3.connect(str(db_path)) as conn:
            return conn.execute("SELECT COUNT(*) FROM [%s]" % table_name).fetchone()[0]
    except sqlite3.Error:
        return 0


def set_pending_input(text):
    st.session_state.pending_input = text
    st.rerun()


def render_hero(agent):
    tables = get_db_tables()
    row_count = get_db_row_count(tables)
    tool_count = len(agent.registry.list_tools())
    skill_count = len(agent.skill_registry.list_skills())
    docs_count = count_files(PROJECT_ROOT / "data" / "documents")
    chart_count = count_files(CHARTS_DIR, {".png", ".jpg", ".jpeg", ".webp"})

    st.markdown(
        """
        <div class="hero-card">
            <div class="hero-eyebrow">Agent Workbench · Local Runtime</div>
            <div class="hero-title">Knowledge Agent Console</div>
            <div class="hero-subtitle">
                一个用于学习和演示的业务知识库数据 Agent。界面聚焦任务输入、工具轨迹、Trace 观测和产物预览，
                帮你像看真实 Agent 平台一样理解每一步执行。
            </div>
            <div class="hero-pills">
                <span class="hero-pill">ReAct Runtime</span>
                <span class="hero-pill">RAG + SQL Tools</span>
                <span class="hero-pill">Trace Inspector</span>
                <span class="hero-pill">Approval Gate</span>
            </div>
        </div>
        """,
        unsafe_allow_html=True,
    )

    st.markdown(
        """
        <div class="metric-grid">
            <div class="metric-card">
                <div class="metric-label">Capabilities</div>
                <div class="metric-value">%d / %d</div>
                <div class="metric-help">SQL / RAG / Python / Chart + 任务策略</div>
            </div>
            <div class="metric-card">
                <div class="metric-label">Data Tables</div>
                <div class="metric-value">%d</div>
                <div class="metric-help">共 %d 行模拟业务数据</div>
            </div>
            <div class="metric-card">
                <div class="metric-label">Knowledge Docs</div>
                <div class="metric-value">%d</div>
                <div class="metric-help">RAG 检索业务规则和数据字典</div>
            </div>
            <div class="metric-card">
                <div class="metric-label">Artifacts</div>
                <div class="metric-value">%d</div>
                <div class="metric-help">保存在 data/charts</div>
            </div>
        </div>
        """ % (tool_count, skill_count, len(tables), row_count, docs_count, chart_count),
        unsafe_allow_html=True,
    )


def render_status_details(agent):
    with st.expander("🔎 查看概览详情：工具、数据库、知识库、图表", expanded=False):
        tab_tools, tab_tables, tab_docs, tab_charts = st.tabs([
            "🛠️ 工具 / Skills",
            "🗄️ 数据库表",
            "📚 知识库文档",
            "📈 图表产物",
        ])

        with tab_tools:
            st.caption("Tool 是模型可调用的原子能力；Skill 是一类任务的策略和推荐工具组合。")
            tool_rows = []
            for item in agent.registry.list_tool_policies():
                policy = item["policy"]
                tool_rows.append({
                    "name": item["name"],
                    "risk": policy.get("risk_level"),
                    "read_only": policy.get("read_only"),
                    "confirmation": policy.get("requires_confirmation"),
                    "scope": ", ".join(policy.get("allowed_scopes") or []),
                    "description": item["description"],
                })
            st.dataframe(tool_rows, hide_index=True, width="stretch")

            st.markdown("**Skills**")
            skill_rows = [
                {
                    "name": skill.name,
                    "required_tools": ", ".join(skill.required_tools),
                    "description": skill.description,
                }
                for skill in agent.skill_registry.list_skills()
            ]
            st.dataframe(skill_rows, hide_index=True, width="stretch")

        with tab_tables:
            tables = get_db_tables()
            if not tables:
                st.info("当前数据库没有表。")
            else:
                table_names = list(tables.keys())
                selected_table = st.selectbox("选择一张表查看结构和前 5 行", table_names)
                st.caption("表 `%s`：%d 行，%d 列" % (
                    selected_table,
                    get_table_count(selected_table),
                    len(tables[selected_table]),
                ))
                st.markdown("**字段**")
                st.write(", ".join(tables[selected_table]))
                preview_rows = get_table_preview(selected_table)
                if preview_rows:
                    st.markdown("**数据预览**")
                    st.dataframe(preview_rows, hide_index=True, width="stretch")

        with tab_docs:
            docs_dir = PROJECT_ROOT / "data" / "documents"
            docs = list_files(docs_dir)
            if not docs:
                st.info("知识库目录里还没有文档。")
            else:
                selected_doc = st.selectbox("选择文档查看内容", docs, format_func=lambda path: path.name)
                stat = selected_doc.stat()
                st.caption("%s · %.1f KB" % (selected_doc.name, stat.st_size / 1024))
                try:
                    content = selected_doc.read_text(encoding="utf-8")
                except UnicodeDecodeError:
                    content = selected_doc.read_text(encoding="utf-8", errors="ignore")
                if selected_doc.suffix.lower() == ".md":
                    st.markdown(content)
                else:
                    st.code(content[:6000], language="python" if selected_doc.suffix == ".py" else None)

        with tab_charts:
            chart_files = list_files(CHARTS_DIR, {".png", ".jpg", ".jpeg", ".webp"})
            if not chart_files:
                st.info("还没有图表产物。可以先问：帮我画个各部门人数的柱状图。")
            else:
                selected_chart = st.selectbox("选择图表预览", chart_files, format_func=lambda path: path.name)
                st.image(str(selected_chart), caption=selected_chart.name, width="stretch")
                st.caption("路径：`%s`" % selected_chart.relative_to(PROJECT_ROOT))


def render_run_panel():
    steps = [
        ("1", "Route", "Skill match"),
        ("2", "Retrieve", "RAG / files"),
        ("3", "Act", "SQL / chart"),
        ("4", "Observe", "Tool result"),
        ("5", "Respond", "Trace saved"),
    ]
    step_markup = "\n".join(
        """
        <div class="run-step">
            <strong>%s. %s</strong>
            %s
        </div>
        """ % (number, html_escape(title), html_escape(caption))
        for number, title, caption in steps
    )
    st.markdown(
        """
        <div class="run-panel">
            <div class="run-title">Run Pipeline</div>
            <div class="run-steps">%s</div>
        </div>
        """ % step_markup,
        unsafe_allow_html=True,
    )


def render_module_map():
    modules = [
        (
            "🧠",
            "Agent Core",
            "编排上下文、模型调用、工具循环和最终回答。",
            "用户问题进入 Agent 后，Core 会构建 system prompt、注入记忆和 Skill，再循环调用 LLM 与工具，直到得到最终回答或达到 max_iterations。",
            "src/agent/core.py",
        ),
        (
            "🛠️",
            "Tools",
            "执行 SQL、文件、图表、Python、CSV 等原子动作。",
            "工具是真正执行外部动作的边界。每个工具都有 schema、description、execute 和 ToolPolicy，不能只靠 prompt 保证安全。",
            "src/tools/",
        ),
        (
            "📚",
            "RAG",
            "检索业务规则、数据字典和知识库引用。",
            "RAG 负责把业务规则、数据字典等外部知识变成可检索上下文，并返回 citation，减少模型凭空编造。",
            "src/rag/",
        ),
        (
            "💾",
            "Memory",
            "管理短期、长期、情景和工作记忆。",
            "Memory 让 Agent 能保存当前对话、长期偏好、历史交互摘要和当前任务状态，但生产场景还要有删除和隐私治理。",
            "src/memory/",
        ),
        (
            "🔌",
            "MCP",
            "用 client/server 协议接入外部系统。",
            "MCP 把外部系统标准化成 tools、resources、prompts，适合把数据库、文件、第三方服务接入 Agent。",
            "src/mcp/ + mcp_servers/",
        ),
        (
            "📡",
            "Trace",
            "记录 LLM、tool、error 的 span 轨迹。",
            "Trace 用于解释 Agent 每一步发生了什么、耗时多少、是否失败，是调试和面试演示的核心。",
            "src/observability.py",
        ),
        (
            "🧪",
            "Eval",
            "评估 RAG、回答质量和工具轨迹。",
            "Eval 不只看最终回答，还要看检索命中、工具选择、关键事实和 artifact 是否符合预期。",
            "src/eval/",
        ),
        (
            "🧭",
            "Harness",
            "标准化运行任务并验证成功标准。",
            "Harness 把任务目标、工具轨迹、限制、输出和 trace 统一验证，让 Agent 改动能被稳定回归。",
            "src/harness/",
        ),
    ]
    st.markdown('<div class="section-title">System Map</div>', unsafe_allow_html=True)
    st.markdown('<div class="section-caption">点开模块查看职责、工程边界和对应源码位置。</div>', unsafe_allow_html=True)

    for start in range(0, len(modules), 4):
        columns = st.columns(4)
        for column, (icon, name, desc, _detail, _path) in zip(columns, modules[start:start + 4]):
            with column:
                st.markdown(
                    """
                    <div class="module-card-lite">
                        <div class="module-title-lite">%s %s</div>
                        <div class="module-desc-lite">%s</div>
                    </div>
                    """ % (
                        html_escape(icon),
                        html_escape(name),
                        html_escape(desc),
                    ),
                    unsafe_allow_html=True,
                )

    with st.expander("模块职责详情", expanded=False):
        selected_module = st.selectbox(
            "选择模块",
            modules,
            format_func=lambda item: "%s %s" % (item[0], item[1]),
        )
        _icon, name, _desc, detail, path = selected_module
        st.markdown("**%s**" % name)
        st.write(detail)
        st.markdown("**对应位置**")
        st.code(path, language=None)


def render_prompt_gallery():
    if st.session_state.messages:
        return

    st.markdown('<div class="section-title">Start a Run</div>', unsafe_allow_html=True)
    st.markdown('<div class="section-caption">选择一个任务样例，观察 Agent 如何路由 Skill、调用工具并生成 Trace。</div>', unsafe_allow_html=True)
    examples = [
        ("📚 业务规则", "复购率是怎么计算的？"),
        ("🧮 SQL 分析", "各部门有多少员工？"),
        ("📈 图表生成", "帮我画个各部门人数的柱状图"),
        ("📝 报告生成", "生成一份销售月报"),
    ]
    cols = st.columns(4)
    for col, (icon, text) in zip(cols, examples):
        with col:
            if st.button("%s %s" % (icon, text), key="main_example_%s" % text, use_container_width=True):
                set_pending_input(text)


def resolve_local_image_path(raw_path):
    if not raw_path:
        return None

    path_text = unquote(str(raw_path).strip().strip("'\"`"))
    parsed = urlparse(path_text)
    if parsed.scheme in ("http", "https"):
        return path_text
    if parsed.scheme == "file":
        path_text = parsed.path

    path = Path(path_text)
    if path.is_absolute() and not path.exists() and path_text.startswith("/data/"):
        path = PROJECT_ROOT / path_text.lstrip("/")
    elif not path.is_absolute():
        path = PROJECT_ROOT / path

    try:
        resolved = path.resolve()
        resolved.relative_to(CHARTS_DIR.resolve())
    except (OSError, ValueError):
        return None

    if resolved.exists() and resolved.suffix.lower() in {".png", ".jpg", ".jpeg", ".webp"}:
        return resolved
    return None


def extract_chart_images_from_output(output):
    images = []
    for line in str(output or "").splitlines():
        if not any(ext in line.lower() for ext in [".png", ".jpg", ".jpeg", ".webp"]):
            continue
        candidate = line.split("图表已生成:", 1)[-1].strip()
        image_path = resolve_local_image_path(candidate)
        if image_path:
            images.append((Path(image_path).stem, image_path))
    return images


def get_latest_assistant_message():
    for msg in reversed(st.session_state.get("messages", [])):
        if msg.get("role") == "assistant":
            return msg
    return None


def extract_rag_sources(tool_calls):
    sources = []
    source_re = re.compile(
        r"source=(?P<source>\\S+)\\s+chunk_id=(?P<chunk>\\S+)\\s+score=(?P<score>[0-9.]+)\\s+citation=(?P<citation>\\S+)"
    )
    for tc in tool_calls or []:
        if tc.get("tool") != "rag_search":
            continue
        for block in str(tc.get("output", "")).split("\n---\n"):
            match = source_re.search(block)
            if not match:
                continue
            body = block[match.end():].strip()
            sources.append({
                "source": match.group("source"),
                "chunk_id": match.group("chunk"),
                "score": match.group("score"),
                "citation": match.group("citation"),
                "body": body[:700],
            })
    return sources


def extract_sql_tables(tool_calls):
    rows = []
    for tc in tool_calls or []:
        if tc.get("tool") != "sql_query":
            continue
        output = str(tc.get("output", ""))
        lines = [line for line in output.splitlines() if line.strip()]
        if len(lines) < 3 or " | " not in lines[0]:
            continue
        columns = [col.strip() for col in lines[0].split("|")]
        for line in lines[2:12]:
            if line.startswith("..."):
                continue
            values = [value.strip() for value in line.split("|")]
            if len(values) == len(columns):
                rows.append(dict(zip(columns, values)))
    return rows


def render_agent_markdown(content):
    local_images = []
    shown = set()

    def replace_local_image(match):
        alt_text = match.group(1).strip()
        image_path = resolve_local_image_path(match.group(2))
        if not image_path:
            return match.group(0)
        local_images.append((alt_text or Path(image_path).stem, image_path))
        return ""

    cleaned = IMAGE_MARKDOWN_RE.sub(replace_local_image, content or "").strip()
    if cleaned:
        st.markdown(cleaned)
    for caption, image_path in local_images:
        st.image(str(image_path), caption=caption, width="stretch")
        shown.add(str(image_path))
    return shown


def render_chart_artifacts(tool_calls, skip_paths=None):
    shown = set(skip_paths or [])
    for tool_call in tool_calls or []:
        if tool_call.get("tool") != "create_chart":
            continue
        for caption, image_path in extract_chart_images_from_output(tool_call.get("output", "")):
            key = str(image_path)
            if key in shown:
                continue
            shown.add(key)
            st.image(str(image_path), caption=caption, width="stretch")


def render_trajectory_chips(tool_calls):
    if not tool_calls:
        return
    chips = []
    for index, tc in enumerate(tool_calls, 1):
        success = tc.get("success", True)
        icon = "✅" if success else "⚠️"
        label = "%d. %s %s" % (index, icon, tc.get("tool", "unknown"))
        chips.append('<span class="trace-chip">%s</span>' % html_escape(label))
    st.markdown("".join(chips), unsafe_allow_html=True)


def summarize_tool_calls(tool_calls):
    summary = {}
    for tc in tool_calls or []:
        tool_name = tc.get("tool", "unknown")
        item = summary.setdefault(tool_name, {"tool": tool_name, "total": 0, "success": 0, "failed": 0})
        item["total"] += 1
        if tc.get("success", True):
            item["success"] += 1
        else:
            item["failed"] += 1
    return sorted(summary.values(), key=lambda item: (-item["total"], item["tool"]))


def render_compact_trajectory(tool_calls):
    if not tool_calls:
        return
    groups = []
    for tc in tool_calls:
        tool_name = tc.get("tool", "unknown")
        success = tc.get("success", True)
        if groups and groups[-1]["tool"] == tool_name and groups[-1]["success"] == success:
            groups[-1]["count"] += 1
        else:
            groups.append({"tool": tool_name, "success": success, "count": 1})

    chips = []
    for group in groups[:12]:
        icon = "✅" if group["success"] else "⚠️"
        suffix = " ×%d" % group["count"] if group["count"] > 1 else ""
        chips.append('<span class="trace-chip">%s %s%s</span>' % (
            icon,
            html_escape(group["tool"]),
            html_escape(suffix),
        ))
    if len(groups) > 12:
        chips.append('<span class="trace-chip">… 还有 %d 段</span>' % (len(groups) - 12))
    st.markdown("".join(chips), unsafe_allow_html=True)


def render_tool_calls_panel(tool_calls):
    tool_calls = tool_calls or []
    if not tool_calls:
        return

    success_count = sum(1 for tc in tool_calls if tc.get("success", True))
    failed_count = len(tool_calls) - success_count
    unique_count = len({tc.get("tool", "unknown") for tc in tool_calls})

    metric_cols = st.columns(4)
    metric_cols[0].metric("总调用", len(tool_calls))
    metric_cols[1].metric("成功", success_count)
    metric_cols[2].metric("告警/失败", failed_count)
    metric_cols[3].metric("工具种类", unique_count)

    st.caption("默认展示聚合信息，避免大量重复 SQL / calculator 调用把页面撑爆。")
    render_compact_trajectory(tool_calls)

    summary_rows = summarize_tool_calls(tool_calls)
    if summary_rows:
        st.dataframe(summary_rows, hide_index=True, width="stretch")

    with st.expander("查看完整调用轨迹", expanded=False):
        render_trajectory_chips(tool_calls)

    options = list(range(len(tool_calls)))
    selected_index = st.selectbox(
        "选择一次工具调用查看输入 / 输出 / 权限",
        options,
        format_func=lambda index: "%02d · %s · %s" % (
            index + 1,
            "✅" if tool_calls[index].get("success", True) else "⚠️",
            tool_calls[index].get("tool", "unknown"),
        ),
    )
    render_tool_call(tool_calls[selected_index])


def render_flow_graph(message):
    tool_calls = message.get("tool_calls") if message else []
    nodes = [("User", "ok"), ("Skill", "ok" if message and message.get("skill") else "")]
    for tc in tool_calls or []:
        nodes.append((tc.get("tool", "tool"), "ok" if tc.get("success", True) else "err"))
    nodes.extend([("LLM", "ok"), ("Answer", "ok")])
    markup = []
    for index, (label, state) in enumerate(nodes):
        if index:
            markup.append('<span class="flow-arrow">→</span>')
        klass = "flow-node %s" % state if state else "flow-node"
        markup.append('<span class="%s">%s</span>' % (klass, html_escape(label)))
    st.markdown('<div class="flow-wrap">%s</div>' % "".join(markup), unsafe_allow_html=True)


def render_trace(trace):
    if not trace:
        return
    summary = trace.get("summary", {})
    tokens = summary.get("tokens", {})
    spans = trace.get("spans") or trace.get("events", [])
    with st.expander("📡 Trace / 性能"):
        st.caption("trace_id: %s" % trace.get("trace_id", "unknown"))
        cols = st.columns(4)
        cols[0].metric("总耗时", "%sms" % summary.get("total_duration_ms", 0))
        cols[1].metric("LLM 调用", summary.get("llm_calls", 0))
        cols[2].metric("工具调用", summary.get("tool_calls", 0))
        cols[3].metric("Token", tokens.get("total_tokens", 0))
        timeline = []
        for span in spans:
            if span.get("type") == "run":
                continue
            icon = {"llm": "🧠", "tool": "🛠️", "error": "⚠️"}.get(span.get("type"), "•")
            timeline.append(
                '<span class="trace-chip">%s %s · %sms</span>' % (
                    icon,
                    html_escape(span.get("name", "unknown")),
                    html_escape(span.get("duration_ms", 0)),
                )
            )
        if timeline:
            st.markdown("**执行时间线**")
            st.markdown("".join(timeline), unsafe_allow_html=True)
        span_rows = [
            {
                "type": span.get("type"),
                "name": span.get("name"),
                "status": span.get("status"),
                "duration_ms": span.get("duration_ms", 0),
                "parent": span.get("parent_id") or "-",
            }
            for span in spans
        ]
        if span_rows:
            st.dataframe(span_rows, hide_index=True, width="stretch")
        for span in spans:
            metadata = span.get("metadata") or {}
            if metadata:
                with st.expander("%s · %s metadata" % (span.get("type"), span.get("name")), expanded=False):
                    st.json(metadata, expanded=False)


def render_trace_inspector(message):
    trace = (message or {}).get("trace") or {}
    tool_calls = (message or {}).get("tool_calls") or []
    summary = trace.get("summary", {})
    tokens = summary.get("tokens", {})
    spans = trace.get("spans") or trace.get("events", [])

    st.markdown('<div class="inspector-title">Trace Inspector</div>', unsafe_allow_html=True)
    st.markdown(
        '<div class="inspector-caption">像观测平台一样看一次 Agent run：路线、耗时、token、工具状态。</div>',
        unsafe_allow_html=True,
    )
    if not message:
        st.info("还没有运行记录。先从左侧发起一个问题。")
        return

    render_flow_graph(message)
    st.markdown(
        """
        <div class="kv-row"><span>Trace ID</span><strong>%s</strong></div>
        <div class="kv-row"><span>Latency</span><strong>%sms</strong></div>
        <div class="kv-row"><span>LLM Calls</span><strong>%s</strong></div>
        <div class="kv-row"><span>Tool Calls</span><strong>%s</strong></div>
        <div class="kv-row"><span>Tokens</span><strong>%s</strong></div>
        """ % (
            html_escape(trace.get("trace_id", "not available")),
            html_escape(summary.get("total_duration_ms", 0)),
            html_escape(summary.get("llm_calls", 0)),
            html_escape(summary.get("tool_calls", len(tool_calls))),
            html_escape(tokens.get("total_tokens", 0)),
        ),
        unsafe_allow_html=True,
    )
    if spans:
        with st.expander("Span details", expanded=False):
            span_rows = [
                {
                    "type": span.get("type"),
                    "name": span.get("name"),
                    "status": span.get("status"),
                    "duration_ms": span.get("duration_ms", 0),
                }
                for span in spans
            ]
            st.dataframe(span_rows, hide_index=True, width="stretch")
    if tool_calls:
        st.markdown("**Tool trajectory**")
        render_compact_trajectory(tool_calls)


def render_rag_sources_panel(message):
    sources = extract_rag_sources((message or {}).get("tool_calls") or [])
    st.markdown('<div class="inspector-title">RAG Sources</div>', unsafe_allow_html=True)
    st.markdown(
        '<div class="inspector-caption">展示检索来源、chunk、score 和 citation，避免只看最终回答。</div>',
        unsafe_allow_html=True,
    )
    if not sources:
        st.caption("本轮没有 RAG 检索来源。")
        return
    for source in sources[:4]:
        st.markdown(
            """
            <div class="source-card">
                <div class="source-meta">%s · chunk=%s · score=%s</div>
                <div class="source-meta">citation: %s</div>
                <div class="source-body">%s</div>
            </div>
            """ % (
                html_escape(source["source"]),
                html_escape(source["chunk_id"]),
                html_escape(source["score"]),
                html_escape(source["citation"]),
                html_escape(source["body"]),
            ),
            unsafe_allow_html=True,
        )


def render_artifact_panel(message):
    tool_calls = (message or {}).get("tool_calls") or []
    images = []
    for tc in tool_calls:
        if tc.get("tool") == "create_chart":
            images.extend(extract_chart_images_from_output(tc.get("output", "")))
    sql_rows = extract_sql_tables(tool_calls)

    st.markdown('<div class="inspector-title">Artifacts / BI</div>', unsafe_allow_html=True)
    st.markdown(
        '<div class="inspector-caption">图表、SQL 结果和分析产物集中展示，更接近 BI 工作台。</div>',
        unsafe_allow_html=True,
    )
    if not images and not sql_rows:
        st.caption("本轮还没有图表或结构化查询产物。")
        return
    if sql_rows:
        st.markdown("**SQL result preview**")
        st.dataframe(sql_rows, hide_index=True, width="stretch")
    for caption, image_path in images[:3]:
        st.markdown('<div class="artifact-card">', unsafe_allow_html=True)
        st.image(str(image_path), caption=caption, width="stretch")
        st.download_button(
            "Download PNG",
            data=Path(image_path).read_bytes(),
            file_name=Path(image_path).name,
            mime="image/png",
            key="download_%s" % Path(image_path).name,
            use_container_width=True,
        )
        st.markdown("</div>", unsafe_allow_html=True)


def render_learning_panel(message):
    st.markdown('<div class="inspector-title">Learning Mode</div>', unsafe_allow_html=True)
    st.markdown(
        '<div class="inspector-caption">把本轮执行映射到 Agent 概念，适合学习和面试复盘。</div>',
        unsafe_allow_html=True,
    )
    if not message:
        st.caption("运行一次任务后，这里会解释 Skill、Tool、ReAct 和 Trace。")
        return
    skill = message.get("skill") or "未匹配，通用模式"
    tools = [tc.get("tool", "unknown") for tc in message.get("tool_calls") or []]
    steps = [
        ("Skill routing", "本轮激活 Skill：%s。Skill 是任务策略，不是真正执行动作。" % skill),
        ("Tool use", "调用工具：%s。Tool 和普通函数的区别是有 schema、description、policy 和 trace。" % (" → ".join(tools) if tools else "无")),
        ("ReAct", "Reason 由 LLM 完成，Act 是 tool call，Observe 是工具结果回填给 LLM。"),
        ("Safety", "高风险工具会经过 ToolPolicy 和会话级审批，不能只靠 prompt 控制。"),
    ]
    for title, body in steps:
        st.markdown(
            '<div class="learning-step"><strong>%s</strong><br/>%s</div>' % (
                html_escape(title),
                html_escape(body),
            ),
            unsafe_allow_html=True,
        )


def render_topbar(agent):
    st.markdown(
        """
        <div class="topbar">
            <div class="brand">
                <div class="brand-mark">KA</div>
                <div>
                    <div class="brand-title">Knowledge Agent Console</div>
                    <div class="brand-subtitle">Agent runtime · tools · trace · artifacts</div>
                </div>
            </div>
            <div class="topbar-actions">
                <span class="status-pill"><span class="status-dot"></span>Local runtime</span>
                <span class="status-pill">Model: %s</span>
                <span class="status-pill">Max iter: %s</span>
            </div>
        </div>
        """ % (
            html_escape(getattr(agent.llm, "model", config.get("llm.model", "unknown"))),
            html_escape(agent.max_iterations),
        ),
        unsafe_allow_html=True,
    )


def render_right_inspector(message):
    with st.container():
        st.markdown('<div class="inspector-card">', unsafe_allow_html=True)
        render_trace_inspector(message)
        st.markdown("</div>", unsafe_allow_html=True)

        st.markdown('<div class="inspector-card">', unsafe_allow_html=True)
        render_rag_sources_panel(message)
        st.markdown("</div>", unsafe_allow_html=True)

        st.markdown('<div class="inspector-card">', unsafe_allow_html=True)
        render_artifact_panel(message)
        st.markdown("</div>", unsafe_allow_html=True)

        st.markdown('<div class="inspector-card">', unsafe_allow_html=True)
        render_learning_panel(message)
        st.markdown("</div>", unsafe_allow_html=True)


def render_artifact_gallery():
    chart_files = list_files(CHARTS_DIR, {".png", ".jpg", ".jpeg", ".webp"})[-6:]
    if not chart_files:
        return
    st.markdown('<div class="section-title">Artifact Gallery</div>', unsafe_allow_html=True)
    st.markdown('<div class="section-caption">最近生成的图表产物，可用于演示数据分析 Agent 的输出。</div>', unsafe_allow_html=True)
    cols = st.columns(min(3, len(chart_files)))
    for index, chart_path in enumerate(reversed(chart_files)):
        with cols[index % len(cols)]:
            with st.container(border=True):
                st.image(str(chart_path), caption=chart_path.name, width="stretch")
                st.download_button(
                    "Download",
                    data=chart_path.read_bytes(),
                    file_name=chart_path.name,
                    mime="image/png",
                    key="gallery_%s" % chart_path.name,
                    use_container_width=True,
                )


def render_tool_call(tc):
    policy = tc.get("policy") or {}
    risk = policy.get("risk_level", "unknown")
    success = tc.get("success", True)
    status = "成功" if success else "失败"
    status_icon = "✅" if success else "⚠️"

    with st.container(border=True):
        header_cols = st.columns([2.5, 1])
        header_cols[0].markdown("**🔧 `%s`**" % tc.get("tool", "unknown"))
        header_cols[1].markdown(
            '<span class="tool-chip risk-%s">%s %s</span>' % (html_escape(risk), status_icon, status),
            unsafe_allow_html=True,
        )

        if policy:
            mode = "强制门禁" if policy.get("permission_enforced") else "仅审计"
            allowed = "允许" if policy.get("permission_allowed", True) else "拒绝"
            approved = "已审批" if policy.get("approved") else "未审批"
            st.caption(
                "Policy: risk=%s · %s · %s · %s" % (
                    risk,
                    mode,
                    allowed,
                    approved,
                )
            )

        input_tab, output_tab, policy_tab = st.tabs(["输入参数", "执行结果", "权限策略"])
        with input_tab:
            st.code(json.dumps(tc.get("input", {}), ensure_ascii=False, indent=2), language="json")
        with output_tab:
            output = tc.get("output", "")
            if tc.get("tool") == "rag_search" and "---" in output:
                st.markdown("**检索结果：**")
                for chunk in output.split("\n---\n"):
                    chunk = chunk.strip()
                    if chunk:
                        st.info(chunk[:700])
            else:
                st.text(output[:800])
                if tc.get("tool") == "create_chart":
                    for caption, image_path in extract_chart_images_from_output(output):
                        st.image(str(image_path), caption=caption, width="stretch")
        with policy_tab:
            if policy:
                st.json(policy, expanded=False)
            else:
                st.caption("没有权限策略元数据")

# 初始化
if "agent" not in st.session_state:
    st.session_state.agent = Agent()
if "messages" not in st.session_state:
    st.session_state.messages = []
if "current_project" not in st.session_state:
    st.session_state.current_project = "default"
if "approved_tools" not in st.session_state:
    st.session_state.approved_tools = []
if "last_run" not in st.session_state:
    st.session_state.last_run = None

agent = st.session_state.agent

# 侧边栏
with st.sidebar:
    st.markdown('<div class="sidebar-title">Agent 控制台</div>', unsafe_allow_html=True)
    st.markdown('<div class="sidebar-caption">选择任务、管理数据、观察记忆和权限。</div>', unsafe_allow_html=True)
    with st.expander("⚙️ 运行配置", expanded=False):
        st.caption("这些配置决定 Agent 用哪个模型、最多循环几轮，以及高风险工具是否需要确认。")
        st.write("Provider：`%s`" % config.get("llm.provider", "anthropic"))
        st.write("Model：`%s`" % getattr(agent.llm, "model", config.get("llm.model", "unknown")))
        st.write("Max iterations：`%s`" % agent.max_iterations)
        st.write("Skill match：`%s`" % config.get("agent.skill_match", "hybrid"))
        st.write("Tool permission：`%s`" % ("enforced" if agent.enforce_tool_permissions else "audit only"))
    tab1, tab2, tab3 = st.tabs(["💬 任务", "🧠 记忆", "📊 数据"])

    with tab1:
        if st.button("🗑️ 清空对话", use_container_width=True):
            st.session_state.messages = []
            st.session_state.last_run = None
            agent.reset()
            st.rerun()

        st.divider()
        st.caption("💡 任务模板")
        example_groups = {
            "数据分析": [
                ("📊", "各部门有多少员工？"),
                ("💰", "上个月销售额是多少？"),
                ("🏆", "哪个产品卖得最好？"),
            ],
            "知识库 / RAG": [
                ("🔄", "复购率是怎么计算的？"),
                ("📚", "GMV 是怎么计算的？"),
            ],
            "图表和报告": [
                ("📈", "帮我画个各部门人数的柱状图"),
                ("📝", "生成一份销售月报"),
                ("🎯", "公司整体业绩怎么样？"),
            ],
        }
        for group_name, examples in example_groups.items():
            with st.expander(group_name, expanded=group_name == "数据分析"):
                for icon, text in examples:
                    if st.button("%s %s" % (icon, text), key="sidebar_%s_%s" % (group_name, text), use_container_width=True):
                        set_pending_input(text)

    with tab2:
        st.subheader("记忆系统")
        stats = agent.get_memory_stats()
        st.caption(f"当前 memory namespace: `{agent.memory_namespace}`")
        st.metric("短期记忆", f"{stats['short_term']} 条")
        st.metric("长期记忆", f"{stats['long_term']} 条")
        st.metric("情景记忆", f"{stats['episodic']} 条")

        st.divider()
        st.subheader("保存记忆")
        mem_input = st.text_input("输入要记住的内容")
        mem_cat = st.selectbox("类别", ["preference", "insight", "general"])
        if st.button("保存") and mem_input:
            agent.save_memory(mem_input, category=mem_cat)
            st.success("已保存")
            st.rerun()

        if stats["episodic"] > 0:
            st.divider()
            st.subheader("最近交互")
            for ep in agent.episodic.get_recent(5):
                st.text(f"[{ep['time_str']}]")
                st.caption(ep["summary"][:80])

    with tab3:
        st.subheader("项目管理")
        projects = get_projects()
        if not projects:
            projects = ["default"]

        selected = st.selectbox("当前项目", projects,
                                index=projects.index(st.session_state.current_project)
                                if st.session_state.current_project in projects else 0)
        if selected != st.session_state.current_project:
            st.session_state.current_project = selected
            config.set("database.path", "data/databases/%s.db" % selected)
            agent.set_memory_namespace(selected)
            st.rerun()

        col1, col2 = st.columns(2)
        with col1:
            new_name = st.text_input("新建项目", placeholder="项目名")
            if st.button("创建") and new_name:
                try:
                    new_name = normalize_project_name(new_name)
                    new_db = resolve_under(DATABASES_DIR, "%s.db" % new_name)
                    if new_db.exists():
                        st.warning("项目已存在")
                    else:
                        sqlite3.connect(str(new_db)).close()
                        st.session_state.current_project = new_name
                        config.set("database.path", "data/databases/%s.db" % new_name)
                        agent.set_memory_namespace(new_name)
                        st.success("已创建: %s" % new_name)
                        st.rerun()
                except ValueError as e:
                    st.warning(str(e))
        with col2:
            if st.button("删除当前项目") and selected != "default":
                try:
                    safe_selected = normalize_project_name(selected)
                    db_file = resolve_under(DATABASES_DIR, "%s.db" % safe_selected)
                    if db_file.exists():
                        db_file.unlink()
                    st.session_state.current_project = "default"
                    config.set("database.path", "data/databases/default.db")
                    agent.set_memory_namespace("default")
                    st.rerun()
                except ValueError as e:
                    st.warning(str(e))
            elif selected == "default":
                st.caption("default 不可删除")

        st.divider()
        st.subheader("CSV 导入")
        uploaded_files = st.file_uploader("上传 CSV 文件（可多选）", type=["csv"], accept_multiple_files=True)
        if uploaded_files:
            import_mode = st.selectbox("导入模式", ["replace（覆盖）", "append（追加）"])
            mode = "replace" if "replace" in import_mode else "append"
            if st.button("导入全部（%d 个文件）" % len(uploaded_files)):
                import pandas as pd
                db_path = PROJECT_ROOT / config.get("database.path", "data/databases/default.db")
                success_count = 0
                for uf in uploaded_files:
                    table_name = table_name_from_filename(uf.name)
                    save_path = resolve_under(PROJECT_ROOT / "data", Path(uf.name).name)
                    save_path.write_bytes(uf.getvalue())
                    try:
                        df = pd.read_csv(str(save_path))
                        with sqlite3.connect(str(db_path)) as conn:
                            df.to_sql(table_name, conn, if_exists=mode, index=False)
                        st.success("%s → 表 %s（%d 行）" % (uf.name, table_name, len(df)))
                        success_count += 1
                    except Exception as e:
                        st.error("%s 导入失败: %s" % (uf.name, e))
                if success_count:
                    st.info("共导入 %d 个表" % success_count)
                    st.rerun()

        st.divider()
        st.subheader("已注册工具")
        tool_policies = agent.registry.list_tool_policies()
        tool_markup = []
        for item in tool_policies:
            risk = item["policy"].get("risk_level", "unknown")
            tool_markup.append(
                '<span class="tool-chip risk-%s">%s</span>' % (
                    html_escape(risk),
                    html_escape(item["name"]),
                )
            )
        st.markdown("".join(tool_markup), unsafe_allow_html=True)

        st.divider()
        st.subheader("高风险工具确认")
        confirmable_tools = [
            item["name"]
            for item in tool_policies
            if item["policy"].get("requires_confirmation") or item["policy"].get("risk_level") == "high"
        ]
        default_approved = [
            tool_name for tool_name in st.session_state.approved_tools if tool_name in confirmable_tools
        ]
        approved_tools = st.multiselect(
            "本次会话允许执行的高风险工具",
            options=confirmable_tools,
            default=default_approved,
            help="未勾选的高风险工具会被 Agent 拒绝执行。",
        )
        st.session_state.approved_tools = approved_tools
        agent.enforce_tool_permissions = True
        agent.approved_tools = set(approved_tools)
        if approved_tools:
            st.caption("已批准: %s" % ", ".join(approved_tools))
        else:
            st.caption("当前没有批准任何高风险工具")

        st.divider()
        st.subheader("已注册 Skill")
        for s in agent.skill_registry.list_skills():
            st.markdown(f"**{s.name}**")
            st.caption(s.description[:50])

        st.divider()
        st.subheader("数据库表")
        tables = get_db_tables()
        if tables:
            for tname, cols in tables.items():
                st.markdown(f"**{tname}**")
                st.caption(", ".join(cols))
        else:
            st.info("数据库中没有表")

render_topbar(agent)

latest_message = st.session_state.get("last_run") or get_latest_assistant_message()

render_hero(agent)
render_status_details(agent)
render_run_panel()
if not st.session_state.messages:
    render_module_map()
    render_prompt_gallery()

if latest_message:
    with st.expander("Run Inspector（工具轨迹 / RAG / Trace / 学习模式）", expanded=False):
        inspector_tabs = st.tabs(["Flow & Trace", "RAG Sources", "Artifacts", "Learning"])
        with inspector_tabs[0]:
            render_trace_inspector(latest_message)
        with inspector_tabs[1]:
            render_rag_sources_panel(latest_message)
        with inspector_tabs[2]:
            render_artifact_panel(latest_message)
        with inspector_tabs[3]:
            render_learning_panel(latest_message)

if st.session_state.messages:
    st.markdown('<div class="section-title">Conversation</div>', unsafe_allow_html=True)
    st.markdown('<div class="section-caption">主界面只保留对话；需要细节时展开 Run Inspector。</div>', unsafe_allow_html=True)

    # 渲染历史消息
    for msg in st.session_state.messages:
        with st.chat_message(msg["role"]):
            shown_images = render_agent_markdown(msg["content"])
            render_chart_artifacts(msg.get("tool_calls"), skip_paths=shown_images)

            if msg.get("skill") or msg.get("skill_scores"):
                with st.expander("🎯 Skill 路由详情"):
                    if msg.get("skill"):
                        st.success(f"激活 Skill: **{msg['skill']}**")
                    else:
                        st.info("未匹配到 Skill（通用对话模式）")
                    if msg.get("skill_scores"):
                        for s in msg["skill_scores"]:
                            kw_tag = " ✅ 关键词命中" if s["keyword_match"] else ""
                            st.text(f"  {s['skill']:15s}  语义={s['embedding_score']:.3f}{kw_tag}")

            if msg.get("tool_calls"):
                with st.expander(f"🔧 工具调用 ({len(msg['tool_calls'])} 次)"):
                    render_tool_calls_panel(msg["tool_calls"])

            render_trace(msg.get("trace"))

    if count_files(CHARTS_DIR, {".png", ".jpg", ".jpeg", ".webp"}):
        with st.expander("Artifact Gallery", expanded=False):
            render_artifact_gallery()

# 处理输入
pending = st.session_state.pop("pending_input", None)
user_input = st.chat_input("输入你的问题...") or pending

if user_input:
    st.session_state.messages.append({"role": "user", "content": user_input})
    with st.chat_message("user"):
        st.markdown(user_input)

    with st.chat_message("assistant"):
        skill_scores = agent.skill_registry.match_with_scores(user_input)

        response_placeholder = st.empty()
        tool_events = []
        full_text = ""
        final_result = None
        status_box = st.status("正在理解问题并构建上下文...", expanded=True)
        status_box.write("🎯 Skill 路由与 prompt 构建")

        for event in agent.chat_stream(user_input):
            if event["type"] == "token":
                if not full_text:
                    status_box.write("🧠 LLM 正在生成回答")
                full_text += event["content"]
                response_placeholder.markdown(full_text + "▌")
            elif event["type"] == "tool_call":
                tool_events.append(event)
                tool_name = event.get("tool", "unknown")
                success_icon = "✅" if event.get("success", True) else "⚠️"
                status_box.write("%s 工具执行：`%s`" % (success_icon, tool_name))
            elif event["type"] in ("done", "error"):
                final_result = event["result"]

        if final_result:
            status_box.write("📡 Trace 与执行结果已记录")
            status_box.update(label="Agent 运行完成", state="complete", expanded=False)
            response_placeholder.empty()
            shown_images = render_agent_markdown(final_result["response"])
            render_chart_artifacts(final_result.get("tool_calls"), skip_paths=shown_images)
        else:
            status_box.update(label="Agent 运行中断", state="error", expanded=True)

        with st.expander("🎯 Skill 路由详情"):
            if final_result and final_result.get("skill"):
                st.success(f"激活 Skill: **{final_result['skill']}**")
            else:
                st.info("未匹配到 Skill（通用对话模式）")
            if skill_scores:
                for s in skill_scores:
                    kw_tag = " ✅ 关键词命中" if s["keyword_match"] else ""
                    st.text(f"  {s['skill']:15s}  语义={s['embedding_score']:.3f}{kw_tag}")

        if final_result and final_result["tool_calls"]:
            with st.expander(f"🔧 工具调用 ({len(final_result['tool_calls'])} 次)"):
                render_tool_calls_panel(final_result["tool_calls"])

        if final_result:
            render_trace(final_result.get("trace"))

    st.session_state.messages.append({
        "role": "assistant",
        "content": final_result["response"] if final_result else "",
        "tool_calls": final_result["tool_calls"] if final_result else [],
        "skill": final_result.get("skill") if final_result else None,
        "skill_scores": skill_scores,
        "trace": final_result.get("trace") if final_result else None,
    })
    if final_result:
        st.session_state.last_run = {
            "role": "assistant",
            "content": final_result["response"],
            "tool_calls": final_result["tool_calls"],
            "skill": final_result.get("skill"),
            "skill_scores": skill_scores,
            "trace": final_result.get("trace"),
        }
