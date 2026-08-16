"use strict";

const assert = require("node:assert/strict");
const fs = require("node:fs");
const http = require("node:http");
const path = require("node:path");
const { after, before, test } = require("node:test");
const {
  DEFAULT_BACKEND_PORT,
  EXPECTED_API_VERSION,
  EXPECTED_DISPATCHER_PROTOCOL,
  EXPECTED_RUNTIME,
  buildBackendEnvironment,
  canBindPort,
  findAvailablePort,
  healthCheck,
  isCompatibleHealthPayload,
  parseBackendPort,
  parsePythonVersion,
  redactLogTail,
  requestHealth,
  resolveEnvironmentFile,
  resolveProjectRoot,
  resolvePythonPath,
} = require("./backend.cjs");

test("parseBackendPort uses the desktop default and accepts an override", () => {
  assert.equal(parseBackendPort({}), DEFAULT_BACKEND_PORT);
  assert.equal(parseBackendPort({ KNOWLEDGE_AGENT_API_PORT: "9012" }), 9012);
  assert.throws(
    () => parseBackendPort({ KNOWLEDGE_AGENT_API_PORT: "not-a-port" }),
    /must be an integer/,
  );
});

test("Python 3.12 version output is parsed", () => {
  assert.deepEqual(parsePythonVersion("Python 3.12.13"), { major: 3, minor: 12, patch: 13 });
  assert.throws(() => parsePythonVersion("unknown"), /Could not read/);
});

test("project and virtualenv paths are resolved without hard-coded user paths", () => {
  const electronDirectory = path.join(path.sep, "workspace", "frontend", "electron");
  const root = resolveProjectRoot(electronDirectory, {});
  assert.equal(root, path.join(path.sep, "workspace"));
  assert.equal(resolvePythonPath(root, {}, "darwin"), path.join(root, ".venv", "bin", "python"));
  assert.equal(
    resolvePythonPath(root, { KNOWLEDGE_AGENT_PYTHON: "runtime/python" }, "darwin"),
    path.join(root, "runtime", "python"),
  );
});

test("Electron passes an explicit project environment and API port to Python", () => {
  const projectRoot = path.join(path.sep, "workspace", "knowledge-agent");
  assert.equal(resolveEnvironmentFile(projectRoot, {}), path.join(projectRoot, ".env"));
  const childEnv = buildBackendEnvironment(projectRoot, 9012, {
    AGENT_API_PORT: "1234",
    AGENT_LLM_MODEL: "deepseek-chat",
  });
  assert.equal(childEnv.AGENT_API_PORT, "9012");
  assert.equal(childEnv.PORT, "9012");
  assert.equal(childEnv.KNOWLEDGE_AGENT_PROJECT_ROOT, projectRoot);
  assert.equal(childEnv.KNOWLEDGE_AGENT_ENV_FILE, path.join(projectRoot, ".env"));
  assert.equal(childEnv.AGENT_LLM_MODEL, "deepseek-chat");
});

test("backend startup log redaction never echoes credential-shaped values", () => {
  const safe = redactLogTail(
    "Authorization: Bearer super-secret-token api_key=another-secret sk-12345678901234567890",
  );
  assert.doesNotMatch(safe, /super-secret-token/);
  assert.doesNotMatch(safe, /another-secret/);
  assert.doesNotMatch(safe, /sk-12345678901234567890/);
  assert.match(safe, /<redacted>/);
});

test("BrowserWindow and preload keep the Electron trust boundary narrow", () => {
  const mainSource = fs.readFileSync(path.join(__dirname, "main.cjs"), "utf8");
  const preloadSource = fs.readFileSync(path.join(__dirname, "preload.cjs"), "utf8");
  const packageJson = JSON.parse(fs.readFileSync(path.join(__dirname, "..", "package.json"), "utf8"));
  assert.match(mainSource, /nodeIntegration:\s*false/);
  assert.match(mainSource, /contextIsolation:\s*true/);
  assert.match(mainSource, /sandbox:\s*true/);
  assert.match(mainSource, /trafficLightPosition:[^\n]+\{ x: 19, y: 11 \}/);
  assert.match(mainSource, /setPermissionRequestHandler/);
  assert.match(preloadSource, /getBackendBaseUrl/);
  assert.match(preloadSource, /selectProjectFolder/);
  assert.match(preloadSource, /revealProjectFolder/);
  assert.match(mainSource, /knowledge-agent:select-project-folder/);
  assert.match(mainSource, /knowledge-agent:reveal-project-folder/);
  assert.match(mainSource, /properties:\s*\["openDirectory"\]/);
  assert.match(mainSource, /path\.isAbsolute\(rootPath\)/);
  assert.match(mainSource, /stats\.isDirectory\(\)/);
  assert.match(mainSource, /title:\s*"Veyrin"/);
  assert.match(mainSource, /icon:\s*fs\.existsSync\(appIconFile\)/);
  assert.match(mainSource, /app\.setName\("Veyrin"\)/);
  assert.match(mainSource, /process\.platform === "darwin" && app\.dock && fs\.existsSync\(appIconFile\)/);
  assert.match(mainSource, /app\.dock\.setIcon\(appIconFile\)/);
  assert.equal(packageJson.productName, "Veyrin");
  assert.ok(fs.existsSync(path.join(__dirname, "assets", "veyrin-app-icon.png")));
  assert.doesNotMatch(preloadSource, /ipcRenderer\.(send|sendSync|on|once)\(/);
});

test("desktop titlebar keeps drag surfaces separate from the sidebar control", () => {
  const styles = fs.readFileSync(path.join(__dirname, "..", "src", "styles.css"), "utf8");
  assert.match(
    styles,
    /\.app-shell--desktop \.sidebar__titlebar\s*\{[^}]*-webkit-app-region:\s*no-drag;/s,
  );
  assert.match(
    styles,
    /\.app-shell--desktop \.topbar\s*\{[^}]*-webkit-app-region:\s*no-drag;/s,
  );
  assert.match(
    styles,
    /\.app-shell--desktop \.topbar__left\s*\{[^}]*-webkit-app-region:\s*drag;/s,
  );
  assert.match(
    styles,
    /\.desktop-sidebar-toggle\s*\{[^}]*-webkit-app-region:\s*no-drag !important;/s,
  );
  assert.match(styles, /\.sidebar__titlebar-drag\s*\{[^}]*-webkit-app-region:\s*drag;/s);
  assert.match(styles, /\.plugin-center__topbar\s*\{[^}]*-webkit-app-region:\s*no-drag;/s);
  assert.match(styles, /\.plugin-center__topbar h1\s*\{[^}]*-webkit-app-region:\s*drag;/s);
  assert.match(styles, /\.sidebar__brand > \.brand-mark\s*\{[^}]*color:\s*var\(--accent\);/s);
});

let server;
let baseUrl;

before(async () => {
  server = http.createServer((request, response) => {
    response.setHeader("Content-Type", "application/json");
    if (request.url === "/api/health") {
      response.writeHead(200);
      response.end(JSON.stringify({ status: "ok" }));
      return;
    }
    response.writeHead(404);
    response.end(JSON.stringify({ status: "missing" }));
  });
  await new Promise((resolve) => server.listen(0, "127.0.0.1", resolve));
  const address = server.address();
  baseUrl = `http://127.0.0.1:${address.port}`;
});

after(async () => {
  await new Promise((resolve, reject) => server.close((error) => (error ? reject(error) : resolve())));
});

test("healthCheck accepts only a healthy JSON response", async () => {
  assert.equal(await healthCheck(baseUrl), true);
  const details = await requestHealth(baseUrl);
  assert.equal(details.ok, true);
  assert.equal(details.payload.status, "ok");
  assert.equal(await healthCheck("http://127.0.0.1:1", 50), false);
});

test("backend reuse requires the current API protocol and runtime handshake", () => {
  assert.equal(
    isCompatibleHealthPayload({
      status: "ok",
      version: EXPECTED_API_VERSION,
      runtime: EXPECTED_RUNTIME,
      dispatcher_protocol_version: EXPECTED_DISPATCHER_PROTOCOL,
      dispatcher_ready: true,
    }),
    true,
  );
  assert.equal(
    isCompatibleHealthPayload({ status: "ok", version: "0.1.0", runtime: EXPECTED_RUNTIME }),
    false,
  );
  assert.equal(
    isCompatibleHealthPayload({ status: "ok", version: EXPECTED_API_VERSION, runtime: "legacy" }),
    false,
  );
  assert.equal(
    isCompatibleHealthPayload({
      status: "ok",
      version: EXPECTED_API_VERSION,
      runtime: EXPECTED_RUNTIME,
      dispatcher_protocol_version: EXPECTED_DISPATCHER_PROTOCOL,
      dispatcher_ready: false,
    }),
    false,
  );
  assert.equal(
    isCompatibleHealthPayload({ status: "ok", version: EXPECTED_API_VERSION, runtime: EXPECTED_RUNTIME }),
    false,
  );
});

test("desktop can move to a free local port when the default is occupied", async () => {
  const address = server.address();
  assert.equal(await canBindPort("127.0.0.1", address.port), false);
  const freePort = await findAvailablePort("127.0.0.1");
  assert.equal(Number.isInteger(freePort), true);
  assert.equal(freePort > 0, true);
  assert.equal(await canBindPort("127.0.0.1", freePort), true);
});
