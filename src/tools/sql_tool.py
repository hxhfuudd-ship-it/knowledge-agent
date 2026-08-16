"""SQL 查询工具：执行只读 SQLite 查询。"""
import sqlite3
from pathlib import Path
from .base import Tool, ToolPolicy
from .. import config

_project_root = Path(__file__).parent.parent.parent
MAX_RESULT_ROWS = 50


class SQLTool(Tool):
    name = "sql_query"
    _description_base = "对 SQLite 数据库执行 SQL 查询。只允许 SELECT 查询，禁止修改数据。"
    description = _description_base
    policy = ToolPolicy(
        risk_level="medium",
        read_only=True,
        idempotent=True,
        allowed_scopes=("data/databases/default.db",),
        description="只允许 SQLite SELECT 查询；仍需限制敏感表和输出规模。",
    )
    parameters = {
        "type": "object",
        "properties": {
            "sql": {
                "type": "string",
                "description": "要执行的 SQL SELECT 查询语句",
            },
            "query": {
                "type": "string",
                "description": "兼容字段；等同于 sql，建议优先使用 sql",
            },
        },
        "required": [],
        "anyOf": [{"required": ["sql"]}, {"required": ["query"]}],
    }

    FORBIDDEN_KEYWORDS = {"DROP", "DELETE", "UPDATE", "INSERT", "ALTER", "CREATE", "ATTACH", "DETACH"}

    @staticmethod
    def _get_table_info() -> str:
        db_path = _project_root / config.get("database.path", "data/databases/default.db")
        try:
            with sqlite3.connect(str(db_path)) as conn:
                cursor = conn.execute("SELECT name FROM sqlite_master WHERE type='table' ORDER BY name")
                tables = [row[0] for row in cursor.fetchall()]
                if not tables:
                    return "数据库中没有表"
                lines = []
                for t in tables:
                    cols = conn.execute("PRAGMA table_info([%s])" % t).fetchall()
                    col_names = ", ".join(c[1] for c in cols)
                    lines.append("- %s: %s" % (t, col_names))
                return "\n".join(lines)
        except sqlite3.Error:
            return "（无法读取表结构）"

    def to_claude_tool(self) -> dict:
        table_info = self._get_table_info()
        dynamic_desc = "%s\n数据库包含以下表：\n%s" % (self._description_base, table_info)
        return {
            "name": self.name,
            "description": dynamic_desc,
            "input_schema": self.parameters,
        }

    @staticmethod
    def _normalize_sql(sql: str) -> str:
        sql_stripped = (sql or "").strip()
        if not sql_stripped:
            return ""
        if ";" in sql_stripped.rstrip(";"):
            return ""
        return sql_stripped.rstrip(";").strip()

    @staticmethod
    def _connect_readonly(db_path: Path):
        db_path.parent.mkdir(parents=True, exist_ok=True)
        return sqlite3.connect("file:%s?mode=ro" % db_path.resolve(), uri=True)

    def execute(self, sql: str = None, query: str = None) -> str:
        sql_stripped = self._normalize_sql(sql or query or "")
        if not sql_stripped:
            return "错误：SQL 不能为空，且一次只能执行一条 SELECT 语句"

        sql_upper = sql_stripped.upper()

        if not sql_upper.startswith("SELECT"):
            return "错误：只允许 SELECT 查询"

        tokens = sql_upper.replace("(", " ").replace(")", " ").split()
        for kw in self.FORBIDDEN_KEYWORDS:
            if kw in tokens:
                return "错误：禁止使用 %s 操作" % kw

        db_path = _project_root / config.get("database.path", "data/databases/default.db")
        try:
            with self._connect_readonly(db_path) as conn:
                conn.execute("PRAGMA query_only = ON")
                conn.row_factory = sqlite3.Row
                cursor = conn.execute(sql_stripped)
                columns = [desc[0] for desc in cursor.description] if cursor.description else []
                rows = cursor.fetchmany(MAX_RESULT_ROWS + 1)

            if not rows:
                return "查询结果为空"

            result = " | ".join(columns) + "\n"
            result += " | ".join(["---"] * len(columns)) + "\n"
            for row in rows[:MAX_RESULT_ROWS]:
                result += " | ".join(str(row[c]) for c in columns) + "\n"

            if len(rows) > MAX_RESULT_ROWS:
                result += "\n... 结果超过 %d 行，仅显示前 %d 行" % (MAX_RESULT_ROWS, MAX_RESULT_ROWS)

            return result
        except sqlite3.Error as e:
            return "SQL 执行错误: %s" % e
