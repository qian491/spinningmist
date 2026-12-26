"use strict";

const { contextBridge, ipcRenderer } = require("electron");

contextBridge.exposeInMainWorld("desktop", {
  platform: process.platform,
  arch: process.arch,
  versions: {
    electron: process.versions.electron,
    chrome: process.versions.chrome,
    node: process.versions.node,
  },
  quit: () => ipcRenderer.send("app-quit"),
  setDirty: (dirty) => ipcRenderer.send("renderer-dirty", Boolean(dirty)),
  getInfo: () => ipcRenderer.invoke("app-info"),
  clipboard: {
    readText: () => ipcRenderer.invoke("clipboard:read"),
    writeText: (text) => ipcRenderer.invoke("clipboard:write", String(text == null ? "" : text)),
  },
  openPath: (target) => ipcRenderer.invoke("shell:open-path", String(target == null ? "" : target)),
  onMenuAction: (callback) => ipcRenderer.on("menu-action", (_event, command) => callback(command)),
  onOpenProject: (callback) => ipcRenderer.on("open-project", (_event, pid) => callback(pid)),
});
