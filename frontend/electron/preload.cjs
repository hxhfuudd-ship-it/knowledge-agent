"use strict";

const { contextBridge, ipcRenderer } = require("electron");

if (process.isMainFrame) {
  contextBridge.exposeInMainWorld(
    "knowledgeAgentDesktop",
    Object.freeze({
      getBackendBaseUrl: () => ipcRenderer.invoke("knowledge-agent:get-backend-base-url"),
      selectPluginSource: (kind) => ipcRenderer.invoke("knowledge-agent:select-plugin-source", kind),
      selectProjectFolder: () => ipcRenderer.invoke("knowledge-agent:select-project-folder"),
      revealProjectFolder: (rootPath) => ipcRenderer.invoke("knowledge-agent:reveal-project-folder", rootPath),
    }),
  );
}
