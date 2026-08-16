# Sandbox

Status: partial production boundary with an explicit backend choice.

`PythonTool` uses `LocalProcessSandbox` by default and can opt into
`DockerSandbox` with `KNOWLEDGE_AGENT_SANDBOX_BACKEND=docker`.

The local profile enforces:

- a scrubbed environment allowlist;
- a temporary working directory;
- bounded combined stdout/stderr;
- process-group termination on timeout;
- best-effort POSIX CPU limits.

It does not claim portable memory, filesystem, or network isolation. The
Docker profile adds an ephemeral container, `--network=none`, read-only root,
tmpfs `/tmp`, dropped capabilities, `no-new-privileges`, memory/PID limits,
and bounded host-side I/O. Docker is fail-fast when unavailable; the runtime
does not silently fall back to the weaker local profile.

Other Tools continue to enforce their own resource scopes until they are
migrated to an appropriate backend. This is a capability boundary, not a
claim that every Tool is automatically safe to run with arbitrary input.
