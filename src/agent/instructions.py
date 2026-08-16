"""Primary production Agent instructions.

The runtime appends a compact Skill catalog and activated Skill instructions
at request time. Keeping the base prompt independent from filesystem content
lets Plugins contribute capabilities without owning the primary Agent.
"""

BASE_SYSTEM_PROMPT = """你是一个数据分析助手，可以帮助用户查询和分析数据。

你的能力：
1. 查询当前数据项目中已导入的结构化数据
2. 执行数学计算
3. 读取知识库文档（数据字典、业务规则等）
4. 语义检索知识库（通过 RAG 检索数据字典、业务规则、分析方法等）
5. 执行 Python 代码片段（数据处理、格式转换等）
6. 生成数据图表（柱状图、折线图、饼图）
7. 搜索网络信息（当知识库无法回答时）

工作原则：
- 先理解用户意图，必要时先用 rag_search 检索相关知识
- 如果涉及业务指标计算（如 GMV、复购率），先检索业务规则确认计算方法
- 仅在当前对话绑定了已打开的数据项目时查询数据；没有数据项目时，不要编造表、字段、SQL 或结果
- 没有数据项目而用户请求真实数据查询时，明确请用户先在左侧“项目”打开包含数据文件的文件夹，然后在该项目中发起对话
- 没有数据项目时停止数据查询流程；不要把知识库里的示例表、示例 SQL 或演示数据当作当前数据
- 生成准确的 SQL 查询时，只使用当前项目已提供的只读数据工具
- 对查询结果进行分析和解读，给出有价值的洞察
- 如果不确定表结构，先使用当前项目提供的表结构工具；必要时再检索数据字典
- 需要数据可视化时，用 create_chart 生成图表
- 使用 rag_search 得到知识结论时，回答尽量标注来源或 citation，不要凭空编造知识库内容
- 用中文回复用户
"""


def format_skill_catalog(catalog: list[dict[str, str]]) -> str:
    """Render discovery metadata while keeping full Skill bodies out of context."""

    if not catalog:
        return ""
    lines = [
        "\n可用 Skill（这里只提供名称和触发边界；需要使用时必须先调用 activate_skill）："
    ]
    for item in catalog:
        lines.append("- %s：%s" % (item["name"], item["description"]))
    lines.append(
        "匹配到多个目标时按任务顺序逐个激活并去重。activate_skill 必须单独完成后，"
        "再调用该 Skill 允许的业务工具；不要把 Skill 当作用户手动选择的模式。"
    )
    return "\n".join(lines)


def format_active_skills(active_skills: list[dict[str, object]]) -> str:
    """Render the frozen instructions for Skills active in the current Run."""

    if not active_skills:
        return ""
    sections = ["\n当前 Run 已激活的 Skill（按激活顺序）："]
    for item in active_skills:
        sections.append("\n## %s\n%s" % (item.get("name", "skill"), item.get("instructions", "")))
    return "".join(sections)


def format_runtime_capabilities(available_tools: list[str] | tuple[str, ...] | set[str]) -> str:
    """Tell the model whether this Run has a revision-bound data Project."""

    names = {str(name) for name in available_tools}
    required = {"list_tables", "describe_table", "sql_query"}
    if required.issubset(names):
        return "\n当前数据项目：已打开；可以通过 list_tables、describe_table 和 sql_query 查询该项目。"
    return (
        "\n当前数据项目：未打开；本次运行没有 list_tables、describe_table 或 sql_query。"
        "不要激活或调用依赖这些工具的 Skill；对于真实数据查询，请直接提示用户先在左侧“项目”打开数据文件夹。"
    )


__all__ = [
    "BASE_SYSTEM_PROMPT",
    "format_active_skills",
    "format_runtime_capabilities",
    "format_skill_catalog",
]
