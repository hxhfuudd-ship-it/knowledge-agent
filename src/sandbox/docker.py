"""Docker-backed execution boundary for untrusted process-backed Tools.

The local process profile remains the development fallback.  This backend is
the production-oriented option when Docker is available: the process runs in
an ephemeral, non-networked container with a read-only root filesystem,
resource limits, dropped capabilities, and a bounded host-side I/O pump.
"""

from __future__ import annotations

import os
import signal
import shutil
import subprocess
import tempfile
import threading
import time
from pathlib import Path
from typing import Sequence

from .local_process import ProcessLimits, ProcessResult, _BoundedOutput, _OutputBudget


class DockerSandboxUnavailable(RuntimeError):
    """Raised when the configured Docker backend cannot be used."""


class DockerSandbox:
    """Run one command in a disposable, resource-limited Docker container."""

    def __init__(
        self,
        *,
        image: str = "python:3.12-slim",
        docker_binary: str = "docker",
        pull: bool = False,
    ) -> None:
        self.image = str(image or "").strip()
        self.docker_binary = str(docker_binary or "docker").strip()
        self.pull = bool(pull)
        if not self.image:
            raise ValueError("image is required")
        if not self.docker_binary:
            raise ValueError("docker_binary is required")

    @property
    def capabilities(self) -> dict[str, bool]:
        return {
            "environment_filtering": True,
            "temporary_cwd": True,
            "process_group_termination": True,
            "output_cap": True,
            "cpu_limit": True,
            "memory_limit": True,
            "network_isolation": True,
            "filesystem_isolation": True,
            "read_only_root": True,
            "capability_drop": True,
            "pids_limit": True,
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
        if shutil.which(self.docker_binary) is None:
            raise DockerSandboxUnavailable("Docker executable is not available")

        limits = limits or ProcessLimits(
            memory_bytes=256 * 1024 * 1024,
            pids_limit=64,
        )
        if limits.memory_bytes is None or limits.pids_limit is None:
            raise ValueError("DockerSandbox requires memory_bytes and pids_limit")
        temporary_directory: tempfile.TemporaryDirectory[str] | None = None
        if cwd is None:
            temporary_directory = tempfile.TemporaryDirectory(prefix="knowledge-agent-docker-")
            host_cwd = Path(temporary_directory.name)
        else:
            host_cwd = Path(cwd).expanduser().resolve()
            host_cwd.mkdir(parents=True, exist_ok=True)

        environment = self._environment(env_allowlist)
        command = self._docker_command(argv, limits, environment)
        started_at = time.perf_counter()
        try:
            process = subprocess.Popen(
                command,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                cwd=str(host_cwd),
                env={"PATH": os.environ.get("PATH", "")},
                shell=False,
                start_new_session=True,
            )
        except OSError as exc:
            if temporary_directory is not None:
                temporary_directory.cleanup()
            raise DockerSandboxUnavailable("Could not start Docker: %s" % exc) from exc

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
            cwd=str(host_cwd),
            environment_keys=tuple(sorted(environment)),
        )

    def _docker_command(
        self,
        argv: Sequence[str],
        limits: ProcessLimits,
        environment: dict[str, str],
    ) -> list[str]:
        command = [
            self.docker_binary,
            "run",
            "--rm",
            "--init",
            "--network=none",
            "--read-only",
            "--tmpfs",
            "/tmp:rw,noexec,nosuid,size=64m",
            "--cap-drop=ALL",
            "--security-opt=no-new-privileges",
            "--user",
            "65532:65532",
            "--workdir",
            "/tmp",
            "--memory",
            "%db" % int(limits.memory_bytes or 0),
            "--pids-limit",
            str(int(limits.pids_limit or 0)),
        ]
        if limits.cpu_seconds is not None:
            command.extend(["--cpus", "1"])
        if self.pull:
            command.append("--pull=missing")
        for key, value in environment.items():
            command.extend(["--env", "%s=%s" % (key, value)])
        command.extend([self.image, *[str(value) for value in argv]])
        return command

    @staticmethod
    def _environment(env_allowlist: Sequence[str] | None) -> dict[str, str]:
        allowlist = tuple(dict.fromkeys(env_allowlist or ("PYTHONIOENCODING", "LANG", "LC_ALL")))
        environment = {
            key: os.environ[key]
            for key in allowlist
            if key in os.environ and key not in {"PYTHONPATH", "PYTHONHOME"}
        }
        environment.setdefault("PYTHONIOENCODING", "utf-8")
        environment.setdefault("LANG", "C.UTF-8")
        environment.setdefault("LC_ALL", "C.UTF-8")
        return environment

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


__all__ = ["DockerSandbox", "DockerSandboxUnavailable"]
