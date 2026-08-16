"""Tool execution sandbox boundaries.

The current shared boundary is a local process profile used by PythonTool.
It does not claim portable filesystem, memory, or network isolation.
"""

from .local_process import LocalProcessSandbox, ProcessLimits, ProcessResult
from .docker import DockerSandbox, DockerSandboxUnavailable

__all__ = [
    "DockerSandbox",
    "DockerSandboxUnavailable",
    "LocalProcessSandbox",
    "ProcessLimits",
    "ProcessResult",
]
