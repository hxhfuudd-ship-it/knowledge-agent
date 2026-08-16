"""Python 代码执行工具：在受限子进程中执行 Python 代码片段"""
import ast
import json
import logging
import os
import sys
from .base import Tool, ToolPolicy
from ..sandbox import DockerSandbox, DockerSandboxUnavailable, LocalProcessSandbox, ProcessLimits

logger = logging.getLogger(__name__)

FORBIDDEN_BUILTINS = {
    "exec",
    "eval",
    "compile",
    "__import__",
    "open",
    "input",
    "breakpoint",
    "getattr",
    "setattr",
    "delattr",
    "vars",
    "dir",
    "globals",
    "locals",
}

RUNNER = r'''
import contextlib
import importlib
import io
import json
import sys

ALLOWED_MODULES = {
    "math", "statistics", "json", "re", "datetime",
    "collections", "itertools", "functools", "decimal", "fractions",
}
MAX_OUTPUT_CHARS = 5000

payload = json.loads(sys.stdin.read())
code = payload["code"]

class LimitedWriter(io.StringIO):
    def write(self, text):
        remaining = MAX_OUTPUT_CHARS - len(self.getvalue())
        if remaining <= 0:
            return len(text)
        return super().write(text[:remaining])


def safe_import(name, globals=None, locals=None, fromlist=(), level=0):
    if name not in ALLOWED_MODULES:
        raise ImportError("禁止导入模块 %s" % name)
    return importlib.import_module(name)

safe_builtins = {
    "print": print, "len": len, "range": range, "enumerate": enumerate,
    "zip": zip, "map": map, "filter": filter, "sorted": sorted,
    "sum": sum, "min": min, "max": max, "abs": abs, "round": round,
    "int": int, "float": float, "str": str, "bool": bool,
    "list": list, "dict": dict, "set": set, "tuple": tuple,
    "isinstance": isinstance,
    "True": True, "False": False, "None": None,
    "__import__": safe_import,
}

safe_globals = {"__builtins__": safe_builtins}
for module_name in ALLOWED_MODULES:
    try:
        safe_globals[module_name] = importlib.import_module(module_name)
    except ImportError:
        pass

stdout = LimitedWriter()
try:
    with contextlib.redirect_stdout(stdout):
        exec(compile(code, "<agent>", "exec"), safe_globals, {})
    output = stdout.getvalue()
    if len(output) >= MAX_OUTPUT_CHARS:
        output += "\n... (输出过长，已截断)"
    print(output if output else "(代码执行完毕，无输出)")
except Exception as e:
    print("执行错误: %s: %s" % (type(e).__name__, e))
'''


class PythonTool(Tool):
    TIMEOUT_SECONDS = 3
    timeout_seconds = TIMEOUT_SECONDS
    MAX_CODE_CHARS = 10000
    MAX_OUTPUT_BYTES = 12_000
    SANDBOX_BACKEND = os.getenv("KNOWLEDGE_AGENT_SANDBOX_BACKEND", "local").strip().lower() or "local"
    if SANDBOX_BACKEND == "local":
        _sandbox = LocalProcessSandbox()
    elif SANDBOX_BACKEND == "docker":
        _sandbox = DockerSandbox(
            image=os.getenv("KNOWLEDGE_AGENT_SANDBOX_IMAGE", "python:3.12-slim"),
            pull=os.getenv("KNOWLEDGE_AGENT_SANDBOX_PULL", "0").strip().lower() in {"1", "true", "yes"},
        )
    else:
        raise ValueError("KNOWLEDGE_AGENT_SANDBOX_BACKEND must be local or docker")

    name = "python_exec"
    description = (
        "在受限子进程中执行 Python 代码片段并返回输出。适合数据处理、格式转换、简单计算等。\n"
        "限制：不能访问文件系统、网络、系统命令；默认 3 秒超时。"
        "可用库：math、statistics、json、re、datetime、collections。"
    )
    policy = ToolPolicy(
        risk_level="high",
        requires_confirmation=True,
        read_only=True,
        destructive=False,
        idempotent=False,
        allowed_scopes=("isolated-python-subprocess",),
        timeout_seconds=TIMEOUT_SECONDS,
        description="执行模型生成代码，即使有沙箱也属于高风险能力。",
    )
    parameters = {
        "type": "object",
        "properties": {
            "code": {
                "type": "string",
                "description": "要执行的 Python 代码",
            }
        },
        "required": ["code"],
    }

    def execute(self, code: str) -> str:
        if len(code) > self.MAX_CODE_CHARS:
            return "错误：代码过长，最多允许 %d 个字符" % self.MAX_CODE_CHARS

        unsafe = self._validate_code(code)
        if unsafe:
            return unsafe

        try:
            completed = self._sandbox.run(
                [sys.executable, "-I", "-c", RUNNER],
                input_text=json.dumps({"code": code}, ensure_ascii=False),
                limits=ProcessLimits(
                    timeout_seconds=self.TIMEOUT_SECONDS,
                    max_output_bytes=self.MAX_OUTPUT_BYTES,
                    cpu_seconds=self.TIMEOUT_SECONDS,
                    memory_bytes=256 * 1024 * 1024,
                    pids_limit=64,
                ),
            )
        except (OSError, DockerSandboxUnavailable, ValueError) as e:
            logger.error("Python 子进程启动失败: %s", e)
            return "执行错误: 无法启动 Python 沙箱（%s）" % e

        if completed.timed_out:
            return "执行超时：代码运行超过 %d 秒" % self.TIMEOUT_SECONDS
        output = completed.stdout.strip()
        error = completed.stderr.strip()
        if completed.output_truncated:
            output += "\n... (输出过长，已截断)"
        if completed.returncode != 0 and error:
            return "执行错误: %s" % error[:500]
        return output or "(代码执行完毕，无输出)"

    @staticmethod
    def _validate_code(code: str) -> str:
        try:
            tree = ast.parse(code, mode="exec")
        except SyntaxError as exc:
            return "错误：Python 语法无效（第 %s 行）" % (exc.lineno or "?")

        for node in ast.walk(tree):
            if isinstance(node, (ast.Import, ast.ImportFrom)):
                modules = [alias.name for alias in node.names] if isinstance(node, ast.Import) else [node.module or ""]
                for module in modules:
                    if (isinstance(node, ast.ImportFrom) and node.level) or module not in {
                        "math",
                        "statistics",
                        "json",
                        "re",
                        "datetime",
                        "collections",
                        "itertools",
                        "functools",
                        "decimal",
                        "fractions",
                    }:
                        return "错误：禁止导入模块 %s" % (module or "<relative>")

            identifier = None
            if isinstance(node, ast.Name):
                identifier = node.id
            elif isinstance(node, ast.Attribute):
                identifier = node.attr
            if identifier and identifier.startswith("_"):
                return "错误：禁止访问私有或双下划线属性 %s" % identifier
            if isinstance(node, ast.Name) and node.id in FORBIDDEN_BUILTINS:
                return "错误：禁止使用 %s" % node.id

        return ""
