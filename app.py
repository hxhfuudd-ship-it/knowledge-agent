"""Streamlit 主界面 - 展示所有模块"""
from html import escape
import json
import re
import sqlite3
from pathlib import Path
from urllib.parse import unquote, urlparse
import streamlit as st
from src.agent.core import Agent
from src import config
from src.path_utils import normalize_project_name, resolve_under, table_name_from_filename

st.set_page_config(page_title="知识库数据 Agent", page_icon="🤖", layout="wide")
st.markdown(
    """
    <style>
    :root {
        --agent-bg: #f6f8fc;
        --agent-card: rgba(255, 255, 255, 0.92);
        --agent-border: rgba(30, 41, 59, 0.10);
        --agent-text: #1f2937;
        --agent-muted: #64748b;
        --agent-primary: #4f46e5;
        --agent-primary-soft: #eef2ff;
        --agent-green: #10b981;
        --agent-orange: #f59e0b;
        --agent-red: #ef4444;
    }
    .stApp {
        background:
            radial-gradient(circle at top left, rgba(79, 70, 229, 0.12), transparent 32rem),
            radial-gradient(circle at top right, rgba(14, 165, 233, 0.10), transparent 28rem),
            var(--agent-bg);
    }
    [data-testid="stAppViewContainer"] .main .block-container {
        max-width: 1180px;
        padding-top: 1.8rem;
        padding-bottom: 5rem;
    }
    [data-testid="stSidebar"] {
        background: linear-gradient(180deg, #ffffff 0%, #f8fafc 100%);
        border-right: 1px solid var(--agent-border);
    }
    .hero-card {
        border: 1px solid var(--agent-border);
        border-radius: 28px;
        padding: 28px 30px;
        background:
            linear-gradient(135deg, rgba(79, 70, 229, 0.98), rgba(14, 165, 233, 0.88)),
            linear-gradient(135deg, #ffffff, #f8fafc);
        box-shadow: 0 24px 60px rgba(15, 23, 42, 0.13);
        color: white;
        margin-bottom: 18px;
    }
    .hero-eyebrow {
        display: inline-flex;
        align-items: center;
        gap: 8px;
        padding: 6px 12px;
        border-radius: 999px;
        background: rgba(255, 255, 255, 0.18);
        font-size: 13px;
        letter-spacing: 0.02em;
        margin-bottom: 14px;
    }
    .hero-title {
        font-size: 42px;
        line-height: 1.1;
        font-weight: 800;
        margin: 0 0 10px 0;
    }
    .hero-subtitle {
        max-width: 760px;
        color: rgba(255, 255, 255, 0.86);
        font-size: 16px;
        margin-bottom: 18px;
    }
    .hero-pills {
        display: flex;
        flex-wrap: wrap;
        gap: 10px;
    }
    .hero-pill {
        padding: 7px 12px;
        border-radius: 999px;
        background: rgba(255, 255, 255, 0.16);
        border: 1px solid rgba(255, 255, 255, 0.22);
        color: white;
        font-size: 13px;
    }
    .metric-grid {
        display: grid;
        grid-template-columns: repeat(4, minmax(0, 1fr));
        gap: 14px;
        margin: 12px 0 20px 0;
    }
    .metric-card {
        border: 1px solid var(--agent-border);
        border-radius: 20px;
        padding: 17px 18px;
        background: var(--agent-card);
        box-shadow: 0 12px 34px rgba(15, 23, 42, 0.06);
    }
    .metric-label {
        color: var(--agent-muted);
        font-size: 13px;
        margin-bottom: 5px;
    }
    .metric-value {
        color: var(--agent-text);
        font-size: 28px;
        font-weight: 800;
        line-height: 1.05;
    }
    .metric-help {
        color: var(--agent-muted);
        font-size: 12px;
        margin-top: 7px;
    }
    .section-title {
        display: flex;
        align-items: center;
        gap: 9px;
        color: var(--agent-text);
        font-size: 20px;
        font-weight: 800;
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
        background: var(--agent-primary-soft);
        color: #3730a3;
        font-size: 12px;
        font-weight: 650;
        margin: 0 6px 6px 0;
    }
    .risk-low { background: #ecfdf5; color: #047857; }
    .risk-medium { background: #fffbeb; color: #b45309; }
    .risk-high { background: #fef2f2; color: #b91c1c; }
    .sidebar-title {
        font-size: 22px;
        font-weight: 850;
        color: var(--agent-text);
        margin-bottom: 4px;
    }
    .sidebar-caption {
        color: var(--agent-muted);
        font-size: 13px;
        margin-bottom: 14px;
    }
    div[data-testid="stChatMessage"] {
        border-radius: 22px;
        border: 1px solid rgba(30, 41, 59, 0.08);
        background: rgba(255, 255, 255, 0.74);
        box-shadow: 0 12px 34px rgba(15, 23, 42, 0.04);
        padding: 0.6rem 0.8rem;
    }
    @media (max-width: 900px) {
        .metric-grid {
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

PROJECT_ROOT = Path(__file__).parent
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
            <div class="hero-eyebrow">✨ Learning Agent Console</div>
            <div class="hero-title">知识库数据 Agent</div>
            <div class="hero-subtitle">
                用一个清晰可观察的 Agent 项目学习 Tool Use、RAG、Memory、MCP、Trace、Harness 和 Eval。
                你可以问业务规则、查数据库、生成图表，也可以展开工具轨迹看它每一步做了什么。
            </div>
            <div class="hero-pills">
                <span class="hero-pill">ReAct Loop</span>
                <span class="hero-pill">RAG + SQL</span>
                <span class="hero-pill">Trace / Span</span>
                <span class="hero-pill">High-risk Approval</span>
            </div>
        </div>
        """,
        unsafe_allow_html=True,
    )

    st.markdown(
        """
        <div class="metric-grid">
            <div class="metric-card">
                <div class="metric-label">工具 / Skills</div>
                <div class="metric-value">%d / %d</div>
                <div class="metric-help">SQL / RAG / Python / Chart + 任务策略</div>
            </div>
            <div class="metric-card">
                <div class="metric-label">数据库表</div>
                <div class="metric-value">%d</div>
                <div class="metric-help">共 %d 行模拟业务数据</div>
            </div>
            <div class="metric-card">
                <div class="metric-label">知识库文档</div>
                <div class="metric-value">%d</div>
                <div class="metric-help">RAG 检索业务规则和数据字典</div>
            </div>
            <div class="metric-card">
                <div class="metric-label">图表产物</div>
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


def render_module_map():
    modules = [
        ("🧠", "Agent Core", "编排上下文、模型调用、工具循环和最终回答。"),
        ("🛠️", "Tools", "执行 SQL、文件、图表、Python、CSV 等原子动作。"),
        ("📚", "RAG", "检索业务规则、数据字典和知识库引用。"),
        ("💾", "Memory", "管理短期、长期、情景和工作记忆。"),
        ("🔌", "MCP", "用 client/server 协议接入外部系统。"),
        ("📡", "Trace", "记录 LLM、tool、error 的 span 轨迹。"),
        ("🧪", "Eval", "评估 RAG、回答质量和工具轨迹。"),
        ("🧭", "Harness", "标准化运行任务并验证成功标准。"),
    ]
    st.markdown('<div class="section-title">🧩 模块地图</div>', unsafe_allow_html=True)
    st.markdown('<div class="section-caption">面试和学习时，可以按这 8 个模块理解一个标准 Agent 项目。</div>', unsafe_allow_html=True)

    for start in range(0, len(modules), 4):
        cols = st.columns(4)
        for col, (icon, name, desc) in zip(cols, modules[start:start + 4]):
            with col:
                with st.container(border=True):
                    st.markdown("### %s %s" % (icon, name))
                    st.caption(desc)


def render_prompt_gallery():
    if st.session_state.messages:
        return

    st.markdown('<div class="section-title">🚀 从一个任务开始</div>', unsafe_allow_html=True)
    st.markdown('<div class="section-caption">这些问题分别覆盖 RAG、SQL、图表、Memory 和报告生成。</div>', unsafe_allow_html=True)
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

agent = st.session_state.agent

# 侧边栏
with st.sidebar:
    st.markdown('<div class="sidebar-title">Agent 控制台</div>', unsafe_allow_html=True)
    st.markdown('<div class="sidebar-caption">选择任务、管理数据、观察记忆和权限。</div>', unsafe_allow_html=True)
    tab1, tab2, tab3 = st.tabs(["💬 任务", "🧠 记忆", "📊 数据"])

    with tab1:
        if st.button("🗑️ 清空对话", use_container_width=True):
            st.session_state.messages = []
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

render_hero(agent)
render_status_details(agent)
render_module_map()
render_prompt_gallery()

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
                for tc in msg["tool_calls"]:
                    render_tool_call(tc)

        render_trace(msg.get("trace"))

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

        for event in agent.chat_stream(user_input):
            if event["type"] == "token":
                full_text += event["content"]
                response_placeholder.markdown(full_text + "▌")
            elif event["type"] == "tool_call":
                tool_events.append(event)
            elif event["type"] in ("done", "error"):
                final_result = event["result"]

        if final_result:
            response_placeholder.empty()
            shown_images = render_agent_markdown(final_result["response"])
            render_chart_artifacts(final_result.get("tool_calls"), skip_paths=shown_images)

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
                for tc in final_result["tool_calls"]:
                    render_tool_call(tc)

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
