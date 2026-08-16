"use strict";

const fs = require("node:fs");
const http = require("node:http");
const net = require("node:net");
const path = require("node:path");
const { spawn, spawnSync } = require("node:child_process");

const DEFAULT_BACKEND_HOST = "127.0.0.1";
const DEFAULT_BACKEND_PORT = 8765;
const DEFAULT_STARTUP_TIMEOUT_MS = 30_000;
const MAX_LOG_TAIL_LENGTH = 8_000;
const EXPECTED_API_VERSION = "0.2.0";
const EXPECTED_RUNTIME = "openai-agents";
const EXPECTED_DISPATCHER_PROTOCOL = "1";

function resolveProjectRoot(electronDirectory, env = process.env) {
  const configuredRoot = env.KNOWLEDGE_AGENT_PROJECT_ROOT;
  return configuredRoot
    ? path.resolve(configuredRoot)
    : path.resolve(electronDirectory, "..", "..");
}

function resolvePythonPath(projectRoot, env = process.env, platform = process.platform) {
  if (env.KNOWLEDGE_AGENT_PYTHON) {
    return path.resolve(projectRoot, env.KNOWLEDGE_AGENT_PYTHON);
  }
  return platform === "win32"
    ? path.join(projectRoot, ".venv", "Scripts", "python.exe")
    : path.join(projectRoot, ".venv", "bin", "python");
}

function resolveEnvironmentFile(projectRoot, env = process.env) {
  const configured = String(env.KNOWLEDGE_AGENT_ENV_FILE || "").trim();
  return path.resolve(projectRoot, configured || ".env");
}

function parseBackendPort(env = process.env) {
  const rawPort = env.KNOWLEDGE_AGENT_API_PORT || String(DEFAULT_BACKEND_PORT);
  const port = Number(rawPort);
  if (!Number.isInteger(port) || port < 1 || port > 65_535) {
    throw new Error(`KNOWLEDGE_AGENT_API_PORT must be an integer from 1 to 65535; received ${rawPort}`);
  }
  return port;
}

function parsePythonVersion(output) {
  const match = String(output).match(/Python\s+(\d+)\.(\d+)\.(\d+)/);
  if (!match) {
    throw new Error(`Could not read the Python version from: ${String(output).trim() || "<empty output>"}`);
  }
  return {
    major: Number(match[1]),
    minor: Number(match[2]),
    patch: Number(match[3]),
  };
}

function assertPython312(pythonPath) {
  if (!fs.existsSync(pythonPath)) {
    throw new Error(
      `Python 3.12 environment not found at ${pythonPath}. Run \"make setup\" from the project root first.`,
    );
  }

  const result = spawnSync(pythonPath, ["--version"], {
    encoding: "utf8",
    windowsHide: true,
  });
  if (result.error) {
    throw new Error(`Could not start ${pythonPath}: ${result.error.message}`);
  }
  if (result.status !== 0) {
    throw new Error(`Could not check ${pythonPath}: ${(result.stderr || result.stdout).trim()}`);
  }

  const version = parsePythonVersion(`${result.stdout}\n${result.stderr}`);
  if (version.major !== 3 || version.minor !== 12) {
    throw new Error(
      `Veyrin requires Python 3.12, but ${pythonPath} reports ${version.major}.${version.minor}.${version.patch}. Run \"make setup\" to recreate .venv.`,
    );
  }
  return version;
}

function requestHealth(baseUrl, timeoutMs = 1_000) {
  return new Promise((resolve) => {
    const request = http.get(`${baseUrl}/api/health`, { timeout: timeoutMs }, (response) => {
      let body = "";
      response.setEncoding("utf8");
      response.on("data", (chunk) => {
        body += chunk;
      });
      response.on("end", () => {
        if (response.statusCode !== 200) {
          resolve({ ok: false, statusCode: response.statusCode, payload: null });
          return;
        }
        try {
          const payload = JSON.parse(body);
          resolve({ ok: payload.status === "ok", statusCode: response.statusCode, payload });
        } catch {
          resolve({ ok: false, statusCode: response.statusCode, payload: null });
        }
      });
    });
    request.on("timeout", () => request.destroy());
    request.on("error", () => resolve({ ok: false, statusCode: null, payload: null }));
  });
}

function healthCheck(baseUrl, timeoutMs = 1_000) {
  return requestHealth(baseUrl, timeoutMs).then((result) => result.ok);
}

function isCompatibleHealthPayload(payload) {
  return Boolean(
    payload &&
    payload.status === "ok" &&
    payload.runtime === EXPECTED_RUNTIME &&
    payload.version === EXPECTED_API_VERSION &&
    payload.dispatcher_protocol_version === EXPECTED_DISPATCHER_PROTOCOL &&
    payload.dispatcher_ready === true,
  );
}

function canBindPort(host, port) {
  return new Promise((resolve, reject) => {
    const server = net.createServer();
    server.unref();
    server.once("error", (error) => {
      if (error && error.code === "EADDRINUSE") {
        resolve(false);
        return;
      }
      reject(error);
    });
    server.listen(port, host, () => {
      server.close((error) => (error ? reject(error) : resolve(true)));
    });
  });
}

function findAvailablePort(host = DEFAULT_BACKEND_HOST) {
  return new Promise((resolve, reject) => {
    const server = net.createServer();
    server.unref();
    server.once("error", reject);
    server.listen(0, host, () => {
      const address = server.address();
      const port = address && typeof address === "object" ? address.port : null;
      server.close((error) => {
        if (error) reject(error);
        else if (!port) reject(new Error("Could not allocate a local backend port"));
        else resolve(port);
      });
    });
  });
}

function delay(milliseconds) {
  return new Promise((resolve) => setTimeout(resolve, milliseconds));
}

function appendLogTail(current, chunk) {
  return `${current}${chunk}`.slice(-MAX_LOG_TAIL_LENGTH);
}

function redactLogTail(text) {
  return String(text || "")
    .replace(/(authorization\s*[:=]\s*bearer\s+)[^\s,;]+/gi, "$1<redacted>")
    .replace(/((?:api[_-]?key|token|secret)\s*[:=]\s*)[^\s,;]+/gi, "$1<redacted>")
    .replace(/\b(?:sk|key|token)-[A-Za-z0-9._-]{12,}\b/g, "<redacted>");
}

function buildBackendEnvironment(projectRoot, port, env = process.env) {
  return {
    ...env,
    HOST: DEFAULT_BACKEND_HOST,
    PORT: String(port),
    AGENT_API_HOST: DEFAULT_BACKEND_HOST,
    AGENT_API_PORT: String(port),
    KNOWLEDGE_AGENT_PROJECT_ROOT: projectRoot,
    KNOWLEDGE_AGENT_ENV_FILE: resolveEnvironmentFile(projectRoot, env),
    PYTHONUNBUFFERED: "1",
  };
}

class BackendProcess {
  constructor({ electronDirectory, env = process.env, logger = console } = {}) {
    if (!electronDirectory) {
      throw new Error("electronDirectory is required");
    }
    this.env = env;
    this.logger = logger;
    this.projectRoot = resolveProjectRoot(electronDirectory, env);
    this.pythonPath = resolvePythonPath(this.projectRoot, env);
    this.environmentFile = resolveEnvironmentFile(this.projectRoot, env);
    this.port = parseBackendPort(env);
    this.portConfigured = Boolean(String(env.KNOWLEDGE_AGENT_API_PORT || "").trim());
    this.host = DEFAULT_BACKEND_HOST;
    this.baseUrl = `http://${this.host}:${this.port}`;
    this.child = null;
    this.owned = false;
    this.stderrTail = "";
    this.spawnError = null;
  }

  async start() {
    const existingHealth = await requestHealth(this.baseUrl);
    if (existingHealth.ok && isCompatibleHealthPayload(existingHealth.payload)) {
      this.logger.info(`[desktop] Using the healthy backend already running at ${this.baseUrl}`);
      return { baseUrl: this.baseUrl, reused: true };
    }
    if (!(await canBindPort(this.host, this.port))) {
      if (this.portConfigured) {
        throw new Error(
          `Backend port ${this.port} is already occupied by an incompatible service. ` +
          "Stop that service or choose another KNOWLEDGE_AGENT_API_PORT.",
        );
      }
      const occupiedUrl = this.baseUrl;
      this.port = await findAvailablePort(this.host);
      this.baseUrl = `http://${this.host}:${this.port}`;
      this.logger.warn(
        `[desktop] ${occupiedUrl} is occupied by an incompatible service; using ${this.baseUrl} instead.`,
      );
    }

    const version = assertPython312(this.pythonPath);
    this.logger.info(
      `[desktop] Starting FastAPI with Python ${version.major}.${version.minor}.${version.patch} at ${this.baseUrl}`,
    );

    this.child = spawn(
      this.pythonPath,
      [
        "-m",
        "src.api.server",
        "--host",
        this.host,
        "--port",
        String(this.port),
      ],
      {
        cwd: this.projectRoot,
        env: buildBackendEnvironment(this.projectRoot, this.port, this.env),
        stdio: ["ignore", "pipe", "pipe"],
        windowsHide: true,
      },
    );
    this.owned = true;

    this.child.stdout.on("data", (chunk) => this.logger.info(`[api] ${redactLogTail(String(chunk).trimEnd())}`));
    this.child.stderr.on("data", (chunk) => {
      const output = String(chunk);
      this.stderrTail = appendLogTail(this.stderrTail, output);
      this.logger.error(`[api] ${redactLogTail(output.trimEnd())}`);
    });
    this.child.once("error", (error) => {
      this.spawnError = error;
    });

    try {
      await this.waitUntilHealthy();
      return { baseUrl: this.baseUrl, reused: false };
    } catch (error) {
      await this.stop();
      throw error;
    }
  }

  async waitUntilHealthy(timeoutMs = DEFAULT_STARTUP_TIMEOUT_MS) {
    const deadline = Date.now() + timeoutMs;
    while (Date.now() < deadline) {
      if (this.spawnError) {
        throw new Error(`FastAPI could not start: ${this.spawnError.message}`);
      }
      if (this.child && (this.child.exitCode !== null || this.child.signalCode !== null)) {
        const details = this.stderrTail.trim();
        const exitReason = this.child.exitCode !== null
          ? `exit ${this.child.exitCode}`
          : `signal ${this.child.signalCode}`;
        throw new Error(
          `FastAPI exited before it became healthy (${exitReason}).${details ? `\n${redactLogTail(details)}` : ""}`,
        );
      }
      const health = await requestHealth(this.baseUrl);
      if (health.ok && isCompatibleHealthPayload(health.payload)) {
        return;
      }
      await delay(200);
    }
    throw new Error(
      `FastAPI did not become healthy at ${this.baseUrl} within ${timeoutMs}ms. ` +
      `Check Python 3.12, the project environment file (${this.environmentFile}), and the API log.`,
    );
  }

  async stop(timeoutMs = 5_000) {
    const child = this.child;
    this.child = null;
    if (!this.owned || !child || child.exitCode !== null || child.signalCode !== null) {
      return;
    }

    const exitPromise = new Promise((resolve) => child.once("exit", () => resolve(true)));
    child.kill("SIGTERM");
    const exited = await Promise.race([
      exitPromise,
      delay(timeoutMs).then(() => false),
    ]);
    if (!exited && child.exitCode === null) {
      child.kill("SIGKILL");
    }
  }

  stopSync() {
    if (this.owned && this.child && this.child.exitCode === null && this.child.signalCode === null) {
      this.child.kill("SIGTERM");
    }
  }
}

module.exports = {
  BackendProcess,
  DEFAULT_BACKEND_PORT,
  EXPECTED_API_VERSION,
  EXPECTED_DISPATCHER_PROTOCOL,
  EXPECTED_RUNTIME,
  assertPython312,
  buildBackendEnvironment,
  canBindPort,
  findAvailablePort,
  healthCheck,
  isCompatibleHealthPayload,
  redactLogTail,
  parseBackendPort,
  parsePythonVersion,
  requestHealth,
  resolveEnvironmentFile,
  resolveProjectRoot,
  resolvePythonPath,
};
