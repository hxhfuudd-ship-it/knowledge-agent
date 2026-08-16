"""Small, honest local process boundary for process-backed Tools.

This is intentionally narrower than a VM or OS container.  It provides
environment scrubbing, a temporary working directory, bounded output, process
group termination, and best-effort CPU limits on POSIX hosts.  Filesystem and
network isolation remain explicit capabilities rather than implied claims.
"""

from __future__ import annotations

import os
import signal
import subprocess
import tempfile
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Sequence


@dataclass(frozen=True)
class ProcessLimits:
    timeout_seconds: float = 3.0
    max_output_bytes: int = 32_000
    cpu_seconds: int | None = None
    memory_bytes: int | None = None
    pids_limit: int | None = None

    def __post_init__(self) -> None:
        if self.timeout_seconds <= 0:
            raise ValueError("timeout_seconds must be positive")
        if self.max_output_bytes <= 0:
            raise ValueError("max_output_bytes must be positive")
        if self.cpu_seconds is not None and self.cpu_seconds <= 0:
            raise ValueError("cpu_seconds must be positive when provided")
        if self.memory_bytes is not None and self.memory_bytes <= 0:
            raise ValueError("memory_bytes must be positive when provided")
        if self.pids_limit is not None and self.pids_limit <= 0:
            raise ValueError("pids_limit must be positive when provided")


@dataclass(frozen=True)
class ProcessResult:
    stdout: str
    stderr: str
    returncode: int | None
    timed_out: bool
    output_truncated: bool
    duration_ms: float
    cwd: str
    environment_keys: tuple[str, ...]


class _OutputBudget:
    def __init__(self, limit: int):
        self.remaining = limit
        self._lock = threading.Lock()

    def take(self, chunk: bytes) -> bytes:
        with self._lock:
            if self.remaining <= 0:
                return b""
            accepted = chunk[: self.remaining]
            self.remaining -= len(accepted)
            return accepted


class _BoundedOutput:
    def __init__(self, budget: _OutputBudget):
        self.budget = budget
        self.parts: list[bytes] = []
        self.truncated = False

    def append(self, chunk: bytes) -> None:
        accepted = self.budget.take(chunk)
        self.parts.append(accepted)
        if len(accepted) < len(chunk):
            self.truncated = True

    def value(self) -> bytes:
        return b"".join(self.parts)


class LocalProcessSandbox:
    """Execute one process with a bounded, scrubbed local capability profile."""

    default_environment = ("PATH", "PYTHONIOENCODING", "LANG", "LC_ALL")

    @property
    def capabilities(self) -> dict[str, bool]:
        return {
            "environment_filtering": True,
            "temporary_cwd": True,
            "process_group_termination": True,
            "output_cap": True,
            "cpu_limit": os.name == "posix",
            "memory_limit": False,
            "network_isolation": False,
            "filesystem_isolation": False,
        }

    def run(
        self,
        argv: Sequence[str],
        *,
        input_text: str = "",
        cwd: str | Path | None = None,
        env_allowlist: Sequence[str] | None = None,
        limits: ProcessLimits | None = None,
    ) -> ProcessResult:
        if not argv or any(not str(value) for value in argv):
            raise ValueError("argv must contain at least one non-empty argument")
        limits = limits or ProcessLimits()
        temporary_directory: tempfile.TemporaryDirectory[str] | None = None
        if cwd is None:
            temporary_directory = tempfile.TemporaryDirectory(prefix="knowledge-agent-sandbox-")
            cwd_path = Path(temporary_directory.name)
        else:
            cwd_path = Path(cwd).expanduser().resolve()
            cwd_path.mkdir(parents=True, exist_ok=True)
        allowlist = tuple(dict.fromkeys(env_allowlist or self.default_environment))
        environment = {
            key: os.environ[key]
            for key in allowlist
            if key in os.environ and key not in {"PYTHONPATH", "PYTHONHOME"}
        }
        environment.setdefault("PYTHONIOENCODING", "utf-8")
        environment.setdefault("LANG", "C.UTF-8")
        environment.setdefault("LC_ALL", "C.UTF-8")

        preexec_fn = self._preexec_fn(limits.cpu_seconds)
        started_at = time.perf_counter()
        process = subprocess.Popen(
            [str(value) for value in argv],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            cwd=str(cwd_path),
            env=environment,
            shell=False,
            start_new_session=True,
            preexec_fn=preexec_fn,
        )
        budget = _OutputBudget(limits.max_output_bytes)
        stdout = _BoundedOutput(budget)
        stderr = _BoundedOutput(budget)
        readers = [
            threading.Thread(target=self._drain, args=(process.stdout, stdout), daemon=True),
            threading.Thread(target=self._drain, args=(process.stderr, stderr), daemon=True),
        ]
        for reader in readers:
            reader.start()
        try:
            if process.stdin is not None:
                try:
                    process.stdin.write(input_text.encode("utf-8"))
                    process.stdin.close()
                except BrokenPipeError:
                    pass
            process.wait(timeout=limits.timeout_seconds)
            timed_out = False
        except subprocess.TimeoutExpired:
            timed_out = True
            self._terminate_group(process)
            process.wait()
        finally:
            for reader in readers:
                reader.join(timeout=1.0)
            if process.stdin is not None and not process.stdin.closed:
                process.stdin.close()
            if temporary_directory is not None:
                temporary_directory.cleanup()

        return ProcessResult(
            stdout=stdout.value().decode("utf-8", errors="replace"),
            stderr=stderr.value().decode("utf-8", errors="replace"),
            returncode=process.returncode,
            timed_out=timed_out,
            output_truncated=stdout.truncated or stderr.truncated,
            duration_ms=(time.perf_counter() - started_at) * 1_000,
            cwd=str(cwd_path),
            environment_keys=tuple(sorted(environment)),
        )

    @staticmethod
    def _drain(stream, output: _BoundedOutput) -> None:
        if stream is None:
            return
        while True:
            chunk = stream.read(4096)
            if not chunk:
                return
            output.append(chunk)

    @staticmethod
    def _terminate_group(process: subprocess.Popen) -> None:
        if os.name == "posix":
            try:
                os.killpg(process.pid, signal.SIGKILL)
                return
            except (OSError, ProcessLookupError):
                pass
        try:
            process.kill()
        except (OSError, ProcessLookupError):
            pass

    @staticmethod
    def _preexec_fn(cpu_seconds: int | None):
        if os.name != "posix" or cpu_seconds is None:
            return None
        try:
            import resource
        except ImportError:  # pragma: no cover - Windows
            return None

        def limit_cpu() -> None:
            resource.setrlimit(resource.RLIMIT_CPU, (cpu_seconds, cpu_seconds + 1))

        return limit_cpu


__all__ = ["LocalProcessSandbox", "ProcessLimits", "ProcessResult"]
