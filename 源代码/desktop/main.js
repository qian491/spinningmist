"use strict";

const { app, BrowserWindow, Menu, dialog, ipcMain, session, shell, clipboard } = require("electron");
const { spawn, spawnSync } = require("node:child_process");
const fs = require("node:fs");
const path = require("node:path");
const net = require("node:net");

const APP_TITLE = "Spinning Mist";
// Optional profile isolation (also useful for automated smoke tests of the packaged app).
if (process.env.LLAMA_CCP_USER_DATA) {
  try { app.setPath("userData", path.resolve(process.env.LLAMA_CCP_USER_DATA)); } catch (err) { /* ignore invalid path */ }
}
let splashWindow = null;
let mainWindow = null;
let backendProc = null;
let backendRoot = "";
let backendUrl = "";
let backendPort = 0;
let backendReady = false;
let allowClose = false;
let shutdownPromise = null;
let rendererDirty = false;
let logPath = "";

function log(line) {
  try {
    if (!logPath) return;
    fs.appendFileSync(logPath, `[${new Date().toISOString()}] ${line}\n`);
  } catch (err) { /* ignore logging failures */ }
}

function resolveBackendRoot() {
  const candidates = [];
  if (process.env.LLAMA_CCP_HOME) candidates.push(process.env.LLAMA_CCP_HOME);
  try {
    const cfgPath = path.join(__dirname, "runtime-config.json");
    if (fs.existsSync(cfgPath)) {
      const cfg = JSON.parse(fs.readFileSync(cfgPath, "utf8"));
      if (cfg.backendDir) candidates.push(cfg.backendDir);
    }
  } catch (err) { /* ignore malformed config */ }
  candidates.push(path.resolve(__dirname, ".."));
  candidates.push(path.resolve(__dirname, "../../../.."));
  for (const candidate of candidates) {
    try {
      if (candidate && fs.existsSync(path.join(candidate, "novel.py")) && fs.existsSync(path.join(candidate, "llama_ccp"))) return path.resolve(candidate);
    } catch (err) { /* keep looking */ }
  }
  return "";
}

function findPython() {
  if (process.env.LLAMA_CCP_PYTHON && fs.existsSync(process.env.LLAMA_CCP_PYTHON)) return process.env.LLAMA_CCP_PYTHON;
  const local = process.env.LOCALAPPDATA || "";
  const candidates = [
    path.join(local, "Programs", "Python", "Python313", "python.exe"),
    path.join(local, "Programs", "Python", "Python312", "python.exe"),
    path.join(local, "Programs", "Python", "Python311", "python.exe"),
  ];
  for (const candidate of candidates) if (fs.existsSync(candidate)) return candidate;
  return "python";
}

function updateSplash(text, kind = "info") {
  const safeText = JSON.stringify(String(text));
  const safeKind = JSON.stringify(String(kind));
  if (splashWindow && !splashWindow.isDestroyed()) {
    splashWindow.webContents.executeJavaScript(`window.__boot && window.__boot.status(${safeText}, ${safeKind})`).catch(() => {});
  }
}

function appendSplashLog(text) {
  if (splashWindow && !splashWindow.isDestroyed()) {
    splashWindow.webContents.executeJavaScript(`window.__boot && window.__boot.log(${JSON.stringify(String(text))})`).catch(() => {});
  }
}

function splashSafeText(text) {
  // Keep local service addresses in desktop.log for diagnostics, but never show
  // them on the launch screen. Handles 127.0.0.1/localhost with optional port.
  return String(text || "")
    .replace(/https?:\/\/(?:127\.0\.0\.1|localhost)(?::\d+)?(?:\/[^\s]*)?/gi, "")
    .replace(/\s+/g, " ")
    .trim()
    .replace(/[：:]\s*$/, "");
}

function findFreePort(start = 8765) {
  return new Promise((resolve, reject) => {
    const tryPort = (port, remaining) => {
      const server = net.createServer();
      server.unref();
      server.once("error", () => {
        if (remaining <= 0) reject(new Error("找不到可用本地端口（8765–8795）"));
        else tryPort(port + 1, remaining - 1);
      });
      server.listen(port, "127.0.0.1", () => {
        server.close(() => resolve(port));
      });
    };
    tryPort(start, 30);
  });
}

function createSplashWindow() {
  splashWindow = new BrowserWindow({
    width: 820,
    height: 486,
    frame: false,
    resizable: false,
    movable: true,
    center: true,
    show: true,
    backgroundColor: "#0b1420",
    icon: path.join(__dirname, "assets", "icon.ico"),
    title: APP_TITLE,
    webPreferences: {
      preload: path.join(__dirname, "preload.js"),
      contextIsolation: true,
      nodeIntegration: false,
      sandbox: false,
    },
  });
  splashWindow.loadFile(path.join(__dirname, "splash.html"));
  splashWindow.on("closed", () => { splashWindow = null; });
}

function failStartup(message) {
  backendReady = false;
  log("STARTUP FAILED: " + message);
  updateSplash(message, "error");
}

function startBackend() {
  return new Promise(async (resolve, reject) => {
    try {
      backendRoot = resolveBackendRoot();
      if (!backendRoot) throw new Error("找不到 llama-ccp 后端目录（novel.py 与 llama_ccp/）。请确认工作区仍然存在，或设置环境变量 LLAMA_CCP_HOME。");
      logPath = path.join(backendRoot, "logs", "desktop.log");
      fs.mkdirSync(path.dirname(logPath), { recursive: true });
      log("=== desktop launch === electron=" + process.versions.electron + " app=" + app.getVersion());
      const bundledBackend = path.join(backendRoot, process.platform === "win32" ? "llama-ccp-backend.exe" : "llama-ccp-backend");
      const useBundled = fs.existsSync(bundledBackend);
      const python = useBundled ? bundledBackend : findPython();
      backendPort = await findFreePort(8765);
      let projectDir = path.join(backendRoot, "projects", "spinning_mist_01");
      if (!fs.existsSync(projectDir)) projectDir = path.join(backendRoot, "projects", "auto_vector_demo");
      const args = useBundled
        ? ["ui", "--port", String(backendPort), "--no-open", "--no-auto-start"]
        : ["-u", "-X", "utf8", path.join(backendRoot, "novel.py"), "ui", "--port", String(backendPort), "--no-open", "--no-auto-start"];
      if (fs.existsSync(projectDir)) args.push("--project", projectDir);
      backendUrl = `http://127.0.0.1:${backendPort}`;
      log(`spawn ${python} ${args.join(" ")} (cwd=${backendRoot})`);
      updateSplash(useBundled ? "正在启动 Spinning Mist…" : "正在启动 Spinning Mist（Python 后端）…");
      const env = { ...process.env, PYTHONUTF8: "1", PYTHONIOENCODING: "utf-8", LLAMA_CCP_DESKTOP: "1" };
      backendProc = spawn(python, args, { cwd: backendRoot, env, windowsHide: true, stdio: ["ignore", "pipe", "pipe"] });
      let buffer = "";
      let exitInfo = null;
      const onData = (chunk) => {
        buffer += chunk.toString("utf8");
        const lines = buffer.split(/\r?\n/);
        buffer = lines.pop() || "";
        for (const rawLine of lines) {
          const line = rawLine.trim();
          if (!line) continue;
          const clean = line.replace(/^[·\s]+/, "");
          log("backend: " + line);
          const splashLine = splashSafeText(clean);
          if (splashLine) appendSplashLog(splashLine);
          if (splashLine && /正在启动本机|正在加载模型|本机模型已就绪|向量模型已就绪|Spinning Mist 已启动|正在启动本地/.test(splashLine)) updateSplash(splashLine);
        }
      };
      backendProc.stdout.on("data", onData);
      backendProc.stderr.on("data", onData);
      backendProc.on("exit", (code, signal) => {
        exitInfo = { code, signal };
        log(`backend exited code=${code} signal=${signal}`);
        if (!allowClose && !backendReady) {
          reject(new Error(`后端服务提前退出（退出码 ${code}）。请查看日志：${logPath}`));
        }
      });
      backendProc.on("error", (err) => {
        log("backend spawn error: " + err.message);
        if (!backendReady) reject(new Error("无法启动 Python 后端：" + err.message));
      });
      const started = Date.now();
      const timeoutMs = 180000;
      while (true) {
        if (exitInfo) throw new Error(`后端服务提前退出（退出码 ${exitInfo.code}）。请查看日志：${logPath}`);
        try {
          const response = await fetch(backendUrl + "/api/library", { signal: AbortSignal.timeout(1200) });
          if (response.ok) {
            backendReady = true;
            log(`backend ready at ${backendUrl} after ${Date.now() - started} ms`);
            resolve();
            return;
          }
        } catch (err) { /* still loading */ }
        if (Date.now() - started > timeoutMs) throw new Error(`等待 Spinning Mist 服务就绪超时（${Math.round(timeoutMs / 1000)} 秒）。请查看日志：${logPath}`);
        await new Promise((r) => setTimeout(r, 350));
      }
    } catch (err) {
      // kill a half-started backend if needed
      if (backendProc && backendProc.pid) {
        try { spawnSync("taskkill", ["/pid", String(backendProc.pid), "/T", "/F"], { windowsHide: true }); } catch (e) { /* ignore */ }
      }
      backendProc = null;
      reject(err);
    }
  });
}

function createMainWindow() {
  mainWindow = new BrowserWindow({
    width: 1520,
    height: 960,
    minWidth: 1080,
    minHeight: 680,
    show: false,
    backgroundColor: "#1e1e1e",
    title: APP_TITLE,
    icon: path.join(__dirname, "assets", "icon.ico"),
    autoHideMenuBar: true,
    titleBarStyle: "hidden",
    titleBarOverlay: { color: "#181818", symbolColor: "#cccccc", height: 36 },
    webPreferences: {
      preload: path.join(__dirname, "preload.js"),
      contextIsolation: true,
      nodeIntegration: false,
      sandbox: false,
      spellcheck: false,
    },
  });
  try { mainWindow.setMenuBarVisibility(false); } catch (err) { /* ignore */ }
  // Right-click: copy selection anywhere, and cut/copy/paste in every editable field.
  mainWindow.webContents.on("context-menu", (_event, params) => {
    const items = [];
    if (params.isEditable) {
      items.push({ role: "cut", label: "剪切", enabled: params.editFlags.canCut });
      items.push({ role: "copy", label: "复制", enabled: params.editFlags.canCopy });
      items.push({ role: "paste", label: "粘贴", enabled: params.editFlags.canPaste });
      items.push({ type: "separator" });
      items.push({ role: "selectAll", label: "全选" });
    } else if (params.selectionText) {
      items.push({ role: "copy", label: "复制" });
      items.push({ type: "separator" });
      items.push({ role: "selectAll", label: "全选" });
    }
    if (items.length) Menu.buildFromTemplate(items).popup({ window: mainWindow });
  });
  // Clipboard shortcuts work even though the native menu bar is hidden (Windows/Linux Electron).
  mainWindow.webContents.on("before-input-event", (event, input) => {
    if (input.type !== "keyDown" || !input.control || input.alt || input.meta) return;
    const key = String(input.key || "").toLowerCase();
    if (!["c", "x", "v", "a", "z", "y"].includes(key)) return;
    const wc = mainWindow.webContents;
    event.preventDefault();
    try {
      if (key === "c") wc.copy();
      else if (key === "x") wc.cut();
      else if (key === "v") wc.paste();
      else if (key === "a") wc.selectAll();
      else if (key === "y" || (key === "z" && input.shift)) wc.redo();
      else if (key === "z") wc.undo();
    } catch (err) { log("clipboard shortcut error: " + err.message); }
  });
  mainWindow.loadURL(backendUrl + "/ide");
  mainWindow.once("ready-to-show", () => {
    if (splashWindow && !splashWindow.isDestroyed()) splashWindow.close();
    splashWindow = null;
    mainWindow.show();
    mainWindow.focus();
  });
  mainWindow.webContents.setWindowOpenHandler(({ url }) => { shell.openExternal(url); return { action: "deny" }; });
  mainWindow.webContents.on("render-process-gone", (_event, details) => { log("renderer gone: " + JSON.stringify(details)); });
  mainWindow.on("close", (event) => {
    if (allowClose) return;
    event.preventDefault();
    if (shutdownPromise) return;
    shutdownPromise = (async () => {
      if (rendererDirty) {
        const choice = dialog.showMessageBoxSync(mainWindow, {
          type: "warning",
          buttons: ["仍然退出", "取消"],
          defaultId: 1,
          cancelId: 1,
          title: APP_TITLE,
          message: "有未保存的修改或正在生成章节",
          detail: "退出会丢失未保存的文件修改，并停止当前生成任务。确定退出吗？",
        });
        if (choice === 1) { shutdownPromise = null; return; }
      }
      allowClose = true;
      log("window close requested; shutting down backend");
      await shutdownBackend();
      app.quit();
    })();
  });
  mainWindow.on("closed", () => { mainWindow = null; });
}

async function shutdownBackend() {
  const proc = backendProc;
  backendProc = null;
  if (!proc) return;
  try {
    await fetch(backendUrl + "/api/shutdown", { method: "POST", signal: AbortSignal.timeout(2500) });
    log("shutdown endpoint acknowledged");
  } catch (err) { log("shutdown endpoint failed: " + err.message); }
  const exited = await new Promise((resolve) => {
    if (proc.exitCode !== null) { resolve(true); return; }
    const timer = setTimeout(() => resolve(false), 5500);
    proc.once("exit", () => { clearTimeout(timer); resolve(true); });
  });
  if (!exited) {
    log("backend did not exit gracefully; taskkill tree pid=" + proc.pid);
    try { spawnSync("taskkill", ["/pid", String(proc.pid), "/T", "/F"], { windowsHide: true }); } catch (err) { log("taskkill failed: " + err.message); }
  }
}

function registerDownloadHandler() {
  session.defaultSession.on("will-download", (_event, item) => {
    const filename = item.getFilename();
    const ext = path.extname(filename).toLowerCase();
    const filters = ext === ".md" ? [{ name: "Markdown", extensions: ["md"] }] : ext === ".txt" ? [{ name: "纯文本", extensions: ["txt"] }] : undefined;
    const target = dialog.showSaveDialogSync(mainWindow, {
      title: "导出小说",
      defaultPath: path.join(app.getPath("documents"), filename),
      filters,
    });
    if (target) item.setSavePath(target); else item.cancel();
  });
}

ipcMain.handle("app-info", () => ({
  version: app.getVersion(),
  electron: process.versions.electron,
  chrome: process.versions.chrome,
  node: process.versions.node,
  platform: process.platform,
  arch: process.arch,
  backendDir: backendRoot,
  backendUrl,
  python: findPython(),
}));
ipcMain.on("renderer-dirty", (_event, dirty) => { rendererDirty = Boolean(dirty); });
ipcMain.handle("clipboard:read", () => clipboard.readText());
ipcMain.handle("clipboard:write", (_event, text) => { clipboard.writeText(String(text == null ? "" : text)); return true; });
ipcMain.handle("shell:open-path", async (_event, target) => {
  try { return await shell.openPath(String(target || "")); } catch (err) { return String(err.message || err); }
});
ipcMain.on("app-quit", () => {
  if (mainWindow && !mainWindow.isDestroyed()) mainWindow.close();
  else app.quit();
});

const allowMultiInstance = process.env.LLAMA_CCP_ALLOW_MULTI === "1";
const gotLock = allowMultiInstance ? true : app.requestSingleInstanceLock();
if (!gotLock) {
  app.quit();
} else {
  app.on("second-instance", () => {
    if (mainWindow && !mainWindow.isDestroyed()) {
      if (mainWindow.isMinimized()) mainWindow.restore();
      mainWindow.show();
      mainWindow.focus();
    }
  });
  app.whenReady().then(async () => {
    // Hidden native menu keeps role accelerators (undo/redo/cut/copy/paste/select all) alive.
    const editMenu = Menu.buildFromTemplate([
      { label: "文件", submenu: [{ role: "close", label: "关闭窗口" }, { type: "separator" }, { role: "quit", label: "退出" }] },
      { label: "编辑", submenu: [
        { role: "undo", label: "撤销" }, { role: "redo", label: "重做" }, { type: "separator" },
        { role: "cut", label: "剪切" }, { role: "copy", label: "复制" }, { role: "paste", label: "粘贴" },
        { type: "separator" }, { role: "selectAll", label: "全选" },
      ] },
      { label: "窗口", submenu: [{ role: "minimize", label: "最小化" }] },
    ]);
    Menu.setApplicationMenu(editMenu);
    createSplashWindow();
    try {
      await startBackend();
      updateSplash("Spinning Mist 已就绪（本地模型按需启动），正在打开…", "ok");
      registerDownloadHandler();
      createMainWindow();
    } catch (err) {
      failStartup(err && err.message ? err.message : String(err));
    }
  });
  app.on("before-quit", (event) => {
    if (!allowClose) {
      event.preventDefault();
      if (mainWindow && !mainWindow.isDestroyed()) mainWindow.close();
      else if (!shutdownPromise) {
        shutdownPromise = shutdownBackend().finally(() => { allowClose = true; app.quit(); });
      }
    }
  });
  app.on("window-all-closed", () => { if (allowClose) app.quit(); });
}
