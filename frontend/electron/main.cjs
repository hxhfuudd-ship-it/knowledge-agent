"use strict";

const fs = require("node:fs");
const path = require("node:path");
const { pathToFileURL } = require("node:url");
const { app, BrowserWindow, dialog, ipcMain, shell } = require("electron");
const { BackendProcess } = require("./backend.cjs");

const IPC_GET_BACKEND_BASE_URL = "knowledge-agent:get-backend-base-url";
const IPC_SELECT_PLUGIN_SOURCE = "knowledge-agent:select-plugin-source";
const IPC_SELECT_PROJECT_FOLDER = "knowledge-agent:select-project-folder";
const IPC_REVEAL_PROJECT_FOLDER = "knowledge-agent:reveal-project-folder";
const rendererUrl = process.env.ELECTRON_RENDERER_URL?.trim() || null;
const rendererFile = path.join(__dirname, "..", "dist", "index.html");
const appIconFile = path.join(__dirname, "assets", "veyrin-app-icon.png");
const rendererDirectoryUrl = pathToFileURL(`${path.dirname(rendererFile)}${path.sep}`).href;
app.setName("Veyrin");
const hasSingleInstanceLock = app.requestSingleInstanceLock();

let mainWindow = null;
let cleanupStarted = false;
let cleanupComplete = false;

const backend = new BackendProcess({ electronDirectory: __dirname });

function isTrustedRendererUrl(url) {
  if (!url) return false;
  if (rendererUrl) {
    try {
      return new URL(url).origin === new URL(rendererUrl).origin;
    } catch {
      return false;
    }
  }
  return url.startsWith(rendererDirectoryUrl);
}

function openExternalUrl(url) {
  try {
    const parsed = new URL(url);
    if (parsed.protocol === "https:" || parsed.protocol === "http:") {
      void shell.openExternal(parsed.toString());
    }
  } catch {
    // Ignore malformed renderer-provided URLs.
  }
}

function registerIpc() {
  ipcMain.removeHandler(IPC_GET_BACKEND_BASE_URL);
  ipcMain.removeHandler(IPC_SELECT_PLUGIN_SOURCE);
  ipcMain.removeHandler(IPC_SELECT_PROJECT_FOLDER);
  ipcMain.removeHandler(IPC_REVEAL_PROJECT_FOLDER);
  ipcMain.handle(IPC_GET_BACKEND_BASE_URL, (event) => {
    if (!mainWindow || event.sender !== mainWindow.webContents || !isTrustedRendererUrl(event.sender.getURL())) {
      throw new Error("Untrusted renderer requested the backend address");
    }
    return backend.baseUrl;
  });
  ipcMain.handle(IPC_SELECT_PLUGIN_SOURCE, async (event, kind) => {
    if (!mainWindow || event.sender !== mainWindow.webContents || !isTrustedRendererUrl(event.sender.getURL())) {
      throw new Error("Untrusted renderer requested a Plugin source picker");
    }
    if (kind !== "directory" && kind !== "zip") {
      throw new Error("Unsupported Plugin source picker kind");
    }
    const result = await dialog.showOpenDialog(mainWindow, kind === "directory"
      ? { title: "选择 Plugin 文件夹", properties: ["openDirectory"] }
      : {
          title: "选择 Plugin ZIP",
          properties: ["openFile"],
          filters: [{ name: "Plugin ZIP", extensions: ["zip"] }],
        });
    return result.canceled ? null : result.filePaths[0] || null;
  });
  ipcMain.handle(IPC_SELECT_PROJECT_FOLDER, async (event) => {
    if (!mainWindow || event.sender !== mainWindow.webContents || !isTrustedRendererUrl(event.sender.getURL())) {
      throw new Error("Untrusted renderer requested a Project folder picker");
    }
    const result = await dialog.showOpenDialog(mainWindow, {
      title: "打开数据项目",
      properties: ["openDirectory"],
    });
    return result.canceled ? null : result.filePaths[0] || null;
  });
  ipcMain.handle(IPC_REVEAL_PROJECT_FOLDER, async (event, rootPath) => {
    if (!mainWindow || event.sender !== mainWindow.webContents || !isTrustedRendererUrl(event.sender.getURL())) {
      throw new Error("Untrusted renderer requested a Project folder reveal");
    }
    if (typeof rootPath !== "string" || !path.isAbsolute(rootPath)) {
      throw new Error("Project folder path must be absolute");
    }
    const canonicalPath = await fs.promises.realpath(rootPath);
    const stats = await fs.promises.stat(canonicalPath);
    if (!stats.isDirectory()) throw new Error("Project folder is not a directory");
    shell.showItemInFolder(canonicalPath);
    return true;
  });
}

async function createMainWindow() {
  const window = new BrowserWindow({
    width: 1480,
    height: 960,
    minWidth: 1080,
    minHeight: 720,
    show: false,
    backgroundColor: "#ffffff",
    icon: fs.existsSync(appIconFile) ? appIconFile : undefined,
    title: "Veyrin",
    autoHideMenuBar: true,
    titleBarStyle: process.platform === "darwin" ? "hiddenInset" : "default",
    trafficLightPosition: process.platform === "darwin" ? { x: 19, y: 11 } : undefined,
    webPreferences: {
      preload: path.join(__dirname, "preload.cjs"),
      nodeIntegration: false,
      contextIsolation: true,
      sandbox: true,
      webSecurity: true,
      allowRunningInsecureContent: false,
      devTools: Boolean(rendererUrl),
    },
  });

  mainWindow = window;
  window.once("ready-to-show", () => window.show());
  window.on("closed", () => {
    if (mainWindow === window) mainWindow = null;
  });

  window.webContents.setWindowOpenHandler(({ url }) => {
    openExternalUrl(url);
    return { action: "deny" };
  });
  window.webContents.on("will-navigate", (event, url) => {
    if (!isTrustedRendererUrl(url)) {
      event.preventDefault();
      openExternalUrl(url);
    }
  });
  window.webContents.session.setPermissionCheckHandler(() => false);
  window.webContents.session.setPermissionRequestHandler((_webContents, _permission, callback) => callback(false));

  if (rendererUrl) {
    await window.loadURL(rendererUrl);
    if (process.env.ELECTRON_OPEN_DEVTOOLS === "1") {
      window.webContents.openDevTools({ mode: "detach" });
    }
  } else {
    if (!fs.existsSync(rendererFile)) {
      throw new Error(`Built renderer not found at ${rendererFile}. Run \"npm run build\" first.`);
    }
    await window.loadFile(rendererFile);
  }
  return window;
}

async function bootstrap() {
  if (process.platform === "darwin" && app.dock && fs.existsSync(appIconFile)) {
    app.dock.setIcon(appIconFile);
  }
  await backend.start();
  registerIpc();
  await createMainWindow();
}

app.on("window-all-closed", () => {
  if (process.platform !== "darwin") app.quit();
});

app.on("activate", () => {
  if (!mainWindow && !cleanupStarted) {
    void createMainWindow();
  }
});

app.on("second-instance", () => {
  if (!mainWindow) return;
  if (mainWindow.isMinimized()) mainWindow.restore();
  mainWindow.show();
  mainWindow.focus();
});

app.on("before-quit", (event) => {
  if (cleanupComplete) return;
  event.preventDefault();
  if (cleanupStarted) return;
  cleanupStarted = true;
  void backend.stop().finally(() => {
    cleanupComplete = true;
    app.quit();
  });
});

process.once("SIGINT", () => app.quit());
process.once("SIGTERM", () => app.quit());
process.once("exit", () => backend.stopSync());

if (!hasSingleInstanceLock) {
  app.quit();
} else {
  app.whenReady().then(bootstrap).catch((error) => {
    console.error(error);
    dialog.showErrorBox("Veyrin could not start", error instanceof Error ? error.message : String(error));
    app.quit();
  });
}
