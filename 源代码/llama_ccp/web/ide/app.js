/* llama-ccp Desktop — VS Code-inspired workbench renderer (vanilla JS, offline). */
"use strict";

const $ = (selector, root = document) => root.querySelector(selector);
const $$ = (selector, root = document) => Array.from(root.querySelectorAll(selector));
const SVG_NS = "http://www.w3.org/2000/svg";
const EDITABLE_FILES = ["world.json", "characters.json", "relations.json", "settings.json"];
const FILE_META = {
  "world.json": { icon: "json", cls: "file-icon json" },
  "characters.json": { icon: "json", cls: "file-icon json" },
  "relations.json": { icon: "json", cls: "file-icon json" },
  "settings.json": { icon: "json", cls: "file-icon json" },
  "characters.md": { icon: "md", cls: "file-icon md" },
  "novel.md": { icon: "md", cls: "file-icon md" },
};
const DIM_META = {
  trust: { label: "信任", color: "#4ec9b0", cls: "v-trust", letter: "信" },
  affinity: { label: "好感 / 亲近", color: "#569cd6", cls: "v-affinity", letter: "亲" },
  tension: { label: "张力 / 对抗", color: "#f48771", cls: "v-tension", letter: "张" },
};

function h(tag, attrs = {}, ...children) {
  const node = document.createElement(tag);
  for (const [key, value] of Object.entries(attrs || {})) {
    if (value === undefined || value === null || value === false) continue;
    if (key === "class") node.className = value;
    else if (key === "text") node.textContent = value;
    else if (key === "value") node.value = value;
    else if (key === "checked") node.checked = Boolean(value);
    else if (key === "disabled") node.disabled = Boolean(value);
    else if (key === "readOnly") node.readOnly = Boolean(value);
    else if (key === "dataset") Object.assign(node.dataset, value);
    else if (key === "style") node.style.cssText = value;
    else if (key.startsWith("on") && typeof value === "function") node.addEventListener(key.slice(2), value);
    else if (value === true) node.setAttribute(key, "");
    else node.setAttribute(key, value);
  }
  for (const child of children.flat()) {
    if (child === undefined || child === null || child === false) continue;
    node.appendChild(child instanceof Node ? child : document.createTextNode(String(child)));
  }
  return node;
}

function icon(name, cls = "") {
  const svg = document.createElementNS(SVG_NS, "svg");
  svg.setAttribute("class", "icon " + cls);
  const use = document.createElementNS(SVG_NS, "use");
  use.setAttribute("href", "#i-" + name);
  svg.appendChild(use);
  return svg;
}

function svgEl(tag, attrs = {}, ...children) {
  const node = document.createElementNS(SVG_NS, tag);
  for (const [key, value] of Object.entries(attrs || {})) {
    if (value !== undefined && value !== null) node.setAttribute(key, value);
  }
  for (const child of children.flat()) {
    if (child === undefined || child === null || child === false) continue;
    node.appendChild(child instanceof Node ? child : document.createTextNode(String(child)));
  }
  return node;
}

const IDE = {
  projects: [],
  library: null,
  pid: null,
  detail: null,
  activeView: "explorer",
  sidebarVisible: true,
  panelVisible: false,
  panelTab: "stream",
  tabs: [],
  activeTabId: null,
  controls: { note: "", manual: false, category: "", card: "", outcome: "", branch: "", relationDeltas: {} },
  generating: false,
  jobId: null,
  es: null,
  jobs: {},
  activePhase: null,
  lastProgress: "",
  outputLines: [],
  problems: [],
  console: { lines: [], history: [], histIndex: -1, busy: false, seeded: false, schema: null, schemaPid: null, schemaLoading: false },
  memory: { listing: null, results: null, query: "", character: "", topK: "5", note: "", error: "" },
  relationsDim: "trust",
  searchQuery: "",
  libQuery: "",
  libFilter: "all",
  cache: new Map(),
  palette: { items: [], index: 0 },
  modalBusy: false,
  treeCollapsed: new Set(),
  loading: false,
  chapterEdit: null,
  modelsCenter: { data: null, downloads: null, loading: false, error: "", routeDraft: null, testResults: {}, saving: false },
  modelsPoll: null,
  runtimeModels: { data: null, loading: false, error: "", poll: null },
  localModels: { data: null, loading: false, error: "", busy: null },
  terrain: { data: null, loading: false, error: "", target: null, yaw: 0.65, pitch: 0.32, inspection: null, inspecting: false, inspectMode: "text", realigning: false },
  shorthand: { data: null, loading: false, error: "", notationText: "", eventsText: "", busy: false },
  comic: { data: null, loading: false, busy: false, error: "", chapters: "", artStyle: "日系动画电影感，清透光影，精致线条，统一角色设定，电影构图", aspect: "9:16", duration: 60, brief: "", handoffDir: "" },
};

async function api(path, options = {}) {
  const opts = { ...options };
  if (opts.body && typeof opts.body !== "string") {
    opts.headers = { "Content-Type": "application/json", ...(opts.headers || {}) };
    opts.body = JSON.stringify(opts.body);
  }
  const response = await fetch(path, opts);
  if (!response.ok) {
    let message = `HTTP ${response.status}`;
    try {
      const payload = await response.json();
      if (payload && payload.error) message = payload.error;
    } catch (err) { /* keep HTTP status */ }
    throw new Error(message);
  }
  const contentType = response.headers.get("Content-Type") || "";
  return contentType.includes("application/json") ? response.json() : response.text();
}

function toast(message, type = "info") {
  const box = $("#toast-container");
  while (box.children.length >= 3) box.firstElementChild.remove();
  const node = h("div", { class: "toast " + type, text: message });
  box.appendChild(node);
  setTimeout(() => { node.style.opacity = "0"; node.style.transition = "opacity .2s"; setTimeout(() => node.remove(), 220); }, type === "error" ? 5200 : 3200);
}

/* ---------------------------------------------------------------- clipboard: copy / paste */
async function writeClipboardText(text) {
  const value = String(text == null ? "" : text);
  try {
    if (window.desktop && window.desktop.clipboard && window.desktop.clipboard.writeText) {
      await window.desktop.clipboard.writeText(value);
      return true;
    }
  } catch (err) { /* fall through */ }
  try {
    if (navigator.clipboard && navigator.clipboard.writeText) { await navigator.clipboard.writeText(value); return true; }
  } catch (err) { /* fall through */ }
  try {
    const helper = document.createElement("textarea");
    helper.value = value;
    helper.style.position = "fixed"; helper.style.left = "-9999px"; helper.style.opacity = "0";
    document.body.appendChild(helper);
    helper.focus(); helper.select();
    const ok = document.execCommand("copy");
    helper.remove();
    return ok;
  } catch (err) { return false; }
}

async function readClipboardText() {
  try {
    if (window.desktop && window.desktop.clipboard && window.desktop.clipboard.readText) return await window.desktop.clipboard.readText();
  } catch (err) { /* fall through */ }
  try {
    if (navigator.clipboard && navigator.clipboard.readText) return await navigator.clipboard.readText();
  } catch (err) { /* fall through */ }
  return null;
}

async function copyWithToast(text, label = "内容") {
  const value = String(text == null ? "" : text);
  if (!value) { toast(`没有可复制的${label}`, "error"); return false; }
  const ok = await writeClipboardText(value);
  toast(ok ? `已复制${label}（${value.length} 字符）；也可选中文字后 Ctrl+C / 右键复制` : `复制${label}失败：请选中文字后按 Ctrl+C`, ok ? "success" : "error");
  return ok;
}

async function pasteIntoTextarea(area, label = "文本") {
  if (!area) return false;
  const text = await readClipboardText();
  if (text === null || text === undefined) { toast("读取剪贴板失败：请在输入框中按 Ctrl+V，或右键 → 粘贴", "error"); return false; }
  if (!text) { toast("剪贴板为空，没有可粘贴的内容", "error"); return false; }
  area.focus();
  let inserted = false;
  try { inserted = document.execCommand("insertText", false, text); } catch (err) { /* fall through */ }
  if (!inserted) {
    const start = area.selectionStart == null ? area.value.length : area.selectionStart;
    const end = area.selectionEnd == null ? area.value.length : area.selectionEnd;
    area.setRangeText(text, start, end, "end");
    area.dispatchEvent(new Event("input", { bubbles: true }));
  }
  toast(`已粘贴 ${text.length} 个字符到${label}`, "success");
  return true;
}

function activeTextField() {
  const el = document.activeElement;
  return el && (el.tagName === "TEXTAREA" || el.tagName === "INPUT") ? el : null;
}

function activeEditableField() {
  const el = activeTextField();
  return el && !el.readOnly && !el.disabled ? el : null;
}

function selectedOrFieldText() {
  const el = activeTextField();
  if (el) {
    const selected = String(el.value || "").slice(el.selectionStart == null ? 0 : el.selectionStart, el.selectionEnd == null ? 0 : el.selectionEnd);
    return selected || String(el.value || "");
  }
  try { return String(window.getSelection ? window.getSelection().toString() : ""); } catch (err) { return ""; }
}

async function commandCopy() {
  let text = selectedOrFieldText();
  if (!text && IDE.chapterEdit) text = IDE.chapterEdit.draft || "";
  if (!text) {
    const tab = activeTab();
    if (tab && tab.kind === "chapter") {
      const record = (IDE.detail?.rounds || []).find((item) => item.number === tab.round);
      text = record ? record.prose || "" : "";
    } else if (tab && tab.kind === "file") {
      text = tab.text || "";
    }
  }
  if (!text) { toast("没有可复制的内容：请先选中文字，或打开章节/编辑文件", "error"); return; }
  await copyWithToast(text, "文本");
}

async function commandCut() {
  const el = activeEditableField();
  if (!el) { toast("请先进入可编辑区域（章节页点“编辑正文”，或打开设定文件）再剪切文字", "error"); return; }
  const start = el.selectionStart == null ? 0 : el.selectionStart;
  const end = el.selectionEnd == null ? 0 : el.selectionEnd;
  if (start === end) { toast("请先选中要剪切的文字", "error"); return; }
  const text = String(el.value || "").slice(start, end);
  if (!(await writeClipboardText(text))) { toast("写入剪贴板失败，未剪切", "error"); return; }
  el.focus();
  let cut = false;
  try { cut = document.execCommand("insertText", false, ""); } catch (err) { /* fall through */ }
  if (!cut) {
    el.setRangeText("", start, end, "start");
    el.dispatchEvent(new Event("input", { bubbles: true }));
  }
  toast(`已剪切 ${text.length} 个字符到剪贴板`, "success");
}

async function commandPaste() {
  let target = activeEditableField();
  if (!target) {
    const tab = activeTab();
    if (tab && tab.kind === "chapter") {
      const record = (IDE.detail?.rounds || []).find((item) => item.number === tab.round);
      if (!IDE.chapterEdit && record) {
        startChapterEdit(record.number);
        await new Promise((resolve) => setTimeout(resolve, 40));
      }
      target = $("#chapter-edit-area");
    } else if (tab && tab.kind === "file" && !tab.readOnly) {
      target = $("#editors textarea.code-area:not([readonly])");
    }
  }
  if (!target) { toast("当前没有可编辑区域：请先在章节页点“编辑正文”，或打开可编辑的设定文件，再粘贴", "error"); return; }
  await pasteIntoTextarea(target, IDE.chapterEdit ? "本章正文" : (activeTab()?.file || "编辑器"));
}

function commandSelectAll() {
  const el = activeEditableField();
  if (el) { el.focus(); if (el.select) el.select(); return; }
  if (IDE.chapterEdit) {
    const area = $("#chapter-edit-area");
    if (area) { area.focus(); area.select(); return; }
  }
  const prose = document.querySelector("#editors .chapter-prose");
  if (prose) {
    const range = document.createRange();
    range.selectNodeContents(prose);
    const selection = window.getSelection();
    selection.removeAllRanges();
    selection.addRange(range);
    toast("已选中本章正文；按 Ctrl+C 或右键复制", "info");
    return;
  }
  toast("当前页面没有可全选的文本区域", "info");
}

function formatNumber(value) {
  try { return Number(value || 0).toLocaleString("zh-CN"); } catch (err) { return String(value || 0); }
}

function formatCompact(value) {
  const n = Number(value || 0);
  if (n >= 100000000) return (n / 100000000).toFixed(1).replace(/\.0$/, "") + "亿";
  if (n >= 10000) return (n / 10000).toFixed(1).replace(/\.0$/, "") + "万";
  return formatNumber(n);
}

function formatRelative(iso) {
  if (!iso) return "—";
  const t = new Date(iso).getTime();
  if (!Number.isFinite(t)) return String(iso);
  const mins = Math.floor(Math.max(0, Date.now() - t) / 60000);
  if (mins < 1) return "刚刚";
  if (mins < 60) return `${mins} 分钟前`;
  const hours = Math.floor(mins / 60);
  if (hours < 24) return `${hours} 小时前`;
  const days = Math.floor(hours / 24);
  return days < 30 ? `${days} 天前` : String(iso).slice(0, 10);
}

function formatTime(iso) {
  const d = iso ? new Date(iso) : new Date();
  if (!Number.isFinite(d.getTime())) return "";
  const p = (n) => String(n).padStart(2, "0");
  return `${p(d.getHours())}:${p(d.getMinutes())}:${p(d.getSeconds())}`;
}

function parseTags(value) {
  return String(value || "").split(/[,，、\s]+/).map((tag) => tag.trim().replace(/^#+/, "")).filter(Boolean);
}

function uniqueFolderName(base) {
  const taken = new Set();
  for (const item of IDE.projects || []) taken.add(String(item.id).toLowerCase());
  for (const item of (IDE.library && IDE.library.archived) || []) {
    taken.add(String(item.original_id || "").toLowerCase());
    taken.add(String(item.archive_id || "").toLowerCase());
  }
  let candidate = base;
  let n = 2;
  while (taken.has(candidate.toLowerCase())) { candidate = `${base}_${n}`; n += 1; }
  return candidate;
}

function nextSpinningMistDefaults() {
  let max = 0;
  for (const item of IDE.projects || []) {
    const match = /^spinning_mist_(\d+)/i.exec(String(item.id || ""));
    if (match) max = Math.max(max, parseInt(match[1], 10) || 0);
  }
  const number = String(max + 1).padStart(2, "0");
  return { number, prefix: `Spinning Mist ${number}`, name: uniqueFolderName(`spinning_mist_${number}`) };
}

function activeTab() {
  return IDE.tabs.find((tab) => tab.id === IDE.activeTabId) || null;
}

function markDirtyState() {
  const dirty = IDE.tabs.some((tab) => tab.dirty) || IDE.generating || Boolean(IDE.chapterEdit);
  try { window.desktop?.setDirty?.(Boolean(dirty)); } catch (err) { /* browser preview */ }
}

/* ================================================================ boot & project loading */
async function init() {
  bindStaticEvents();
  try {
    const library = await api("/api/library");
    IDE.library = library;
    IDE.projects = library.projects || [];
    let pid = null;
    try { pid = localStorage.getItem("llama-ccp-ide-project"); } catch (err) { /* ignore */ }
    if (!pid || !IDE.projects.some((p) => p.id === pid)) pid = IDE.projects[0] ? IDE.projects[0].id : null;
    if (pid) await loadProject(pid, { resetTabs: true, silent: true });
    else { renderNoProject(); renderEverything(); }
  } catch (err) {
    const msg = "无法连接本地创作服务：" + err.message;
    $("#editors").replaceChildren(h("div", { class: "empty-editors", text: msg }));
    toast(msg, "error");
  }
  setTimeout(() => { const input = $("#search-input"); if (input && IDE.activeView === "search") input.focus(); }, 100);
}

async function refreshLibraryState() {
  try {
    const library = await api("/api/library");
    applyLibrary(library);
  } catch (err) { /* keep previous */ }
}

function applyLibrary(library) {
  IDE.library = library;
  IDE.projects = (library && library.projects) || [];
  if (IDE.activeView === "library") renderSidebar();
  if (activeTab() && activeTab().kind === "welcome") renderActiveEditor();
  renderStatusbar();
}

async function loadProject(pid, { resetTabs = false, silent = false } = {}) {
  const switching = pid !== IDE.pid;
  const dirty = IDE.tabs.filter((tab) => tab.dirty);
  const dirtyCount = dirty.length + (IDE.chapterEdit && IDE.chapterEdit.dirty ? 1 : 0);
  if (dirtyCount && pid !== IDE.pid) {
    if (!window.confirm(`有 ${dirtyCount} 处未保存的修改（文件/正文），切换项目将丢失这些修改。继续吗？`)) return false;
  }
  const detail = await api(`/api/projects/${encodeURIComponent(pid)}`);
  IDE.pid = pid;
  IDE.detail = detail;
  if (IDE.console) { IDE.console.schema = null; IDE.console.schemaPid = null; }
  try { localStorage.setItem("llama-ccp-ide-project", pid); } catch (err) { /* ignore */ }
  IDE.cache.clear();
  IDE.memory = { listing: null, results: null, query: "", character: "", topK: "5", note: "", error: "" };
  IDE.controls = { note: "", manual: false, category: "", card: "", outcome: "", branch: "", relationDeltas: {} };
  IDE.lastProgress = "";
  IDE.searchQuery = "";
  if (resetTabs) {
    IDE.chapterEdit = null;
    IDE.tabs = [];
    IDE.activeTabId = null;
    addWelcomeTab(false);
    if (detail.rounds && detail.rounds.length) {
      const latest = detail.rounds[detail.rounds.length - 1].number;
      addChapterTab(latest, true);
    } else {
      IDE.activeTabId = "welcome";
    }
  } else {
    // refresh existing tabs: keep file tabs, update welcome/chapter displays through detail
    if (!IDE.tabs.length) addWelcomeTab(true);
  }
  if (!IDE.activeView) IDE.activeView = "explorer";
  if (switching) { resetStreamLog(); IDE.activePhase = null; }
  syncGenerationState();
  renderEverything();
  restoreGenerationJobs(pid);
  ensureRuntimeModels(true);
  ensureLocalModels(true);
  if (IDE.panelVisible && IDE.panelTab === "console") ensureConsoleSchema(true);
  if (!silent) toast(`已打开《${detail.title}》`);
  markDirtyState();
  return true;
}

function renderEverything() {
  renderActivityBar();
  renderSidebar();
  renderTabs();
  renderActiveEditor();
  renderPanelTabs();
  renderOutput();
  renderProblems();
  renderStatusbar();
  renderTitlebar();
  updateLayoutClasses();
}

function updateLayoutClasses() {
  document.body.classList.toggle("sidebar-collapsed", !IDE.sidebarVisible);
  document.body.classList.toggle("panel-collapsed", !IDE.panelVisible);
}

function renderNoProject() {
  IDE.pid = null;
  IDE.detail = null;
  IDE.tabs = [];
  IDE.activeTabId = null;
  const welcome = buildWelcomePane();
  $("#editors").replaceChildren(welcome);
  $("#breadcrumbs").replaceChildren();
  $("#status-project").textContent = "未打开项目";
  $("#status-next").textContent = "下一章：—";
  $("#status-model").textContent = "LOCAL · CPU";
}

function renderTitlebar() {
  const tab = activeTab();
  const title = IDE.detail ? `${tab && tab.dirty ? "● " : ""}${tab ? tab.title + " — " : ""}${IDE.detail.title} — Spinning Mist` : "Spinning Mist";
  document.title = IDE.detail ? `${IDE.detail.title} · Spinning Mist` : "Spinning Mist";
  $("#titlebar-title").textContent = title;
}

/* ================================================================ tabs */
function addWelcomeTab(activate = true) {
  let tab = IDE.tabs.find((item) => item.id === "welcome");
  if (!tab) {
    tab = { id: "welcome", kind: "welcome", title: "欢迎", icon: "home", iconCls: "icon-home", dirty: false };
    IDE.tabs.unshift(tab);
  }
  if (activate) IDE.activeTabId = "welcome";
  return tab;
}

function addChapterTab(round, activate = true) {
  const id = `chapter:${round}`;
  let tab = IDE.tabs.find((item) => item.id === id);
  if (!tab) {
    const record = IDE.detail && IDE.detail.rounds.find((r) => r.number === round);
    const chapterSuffix = record && record.chapter_title ? ` · ${record.chapter_title}` : "";
    tab = { id, kind: "chapter", round, title: `第 ${round} 章${chapterSuffix}`, icon: "book", iconCls: "icon-book", dirty: false, subtitle: record ? (record.imported ? "导入原稿" : record.event.category) : "" };
    let insertAt = IDE.tabs.length;
    const welcomeIndex = IDE.tabs.findIndex((item) => item.id === "welcome");
    if (welcomeIndex >= 0) insertAt = welcomeIndex + 1;
    IDE.tabs.splice(insertAt, 0, tab);
  }
  if (activate) IDE.activeTabId = id;
  return tab;
}

function addSpecialTab(kind, activate = true) {
  const meta = {
    relations: { title: "关系图", icon: "network", iconCls: "icon-network" },
    memory: { title: "长期记忆", icon: "db", iconCls: "icon-db" },
    timing: { title: "时间花费", icon: "clock", iconCls: "icon-clock" },
    models: { title: "模型中心", icon: "cpu", iconCls: "icon-models" },
    terrain: { title: "地形 3DGS", icon: "terrain", iconCls: "icon-terrain" },
    shorthand: { title: "人物速记", icon: "hash", iconCls: "icon-shorthand" },
    comic: { title: "AI漫剧工坊", icon: "terrain", iconCls: "icon-terrain" },
  }[kind];
  let tab = IDE.tabs.find((item) => item.id === kind);
  if (!tab) {
    tab = { id: kind, kind, ...meta, dirty: false };
    IDE.tabs.push(tab);
  }
  if (activate) IDE.activeTabId = kind;
  return tab;
}
const openSpecialTab = addSpecialTab;

async function openFileTab(name, activate = true) {
  if (!IDE.pid) return null;
  let tab = IDE.tabs.find((item) => item.id === `file:${name}`);
  if (!tab) {
    let text = "";
    let missing = false;
    const cacheKey = `${IDE.pid}:${name}`;
    if (IDE.cache.has(cacheKey)) {
      const cached = IDE.cache.get(cacheKey);
      text = cached.text; missing = cached.missing;
    } else {
      try {
        const data = await api(`/api/projects/${encodeURIComponent(IDE.pid)}/file?name=${encodeURIComponent(name)}`);
        text = data.content || ""; missing = Boolean(data.missing);
        IDE.cache.set(cacheKey, { text, missing });
      } catch (err) { toast(`打开 ${name} 失败：${err.message}`, "error"); return null; }
    }
    const meta = FILE_META[name] || { icon: "md", cls: "file-icon md" };
    tab = { id: `file:${name}`, kind: "file", file: name, title: name, icon: meta.icon, iconCls: name.endsWith(".json") ? "icon-json" : "icon-md", cls: meta.cls, text, original: text, dirty: false, readOnly: !EDITABLE_FILES.includes(name), missing };
    IDE.tabs.push(tab);
  } else if (!tab.dirty && IDE.cache.has(`${IDE.pid}:${name}`)) {
    const cached = IDE.cache.get(`${IDE.pid}:${name}`);
    tab.text = cached.text; tab.original = cached.text; tab.missing = cached.missing;
  }
  if (activate) {
    IDE.activeTabId = tab.id;
    renderTabs();
    renderActiveEditor();
    renderSidebar();
  }
  return tab;
}

async function closeTab(id, force = false) {
  const index = IDE.tabs.findIndex((tab) => tab.id === id);
  if (index < 0) return;
  const tab = IDE.tabs[index];
  if (tab.dirty && !force) {
    if (!window.confirm(`“${tab.title}”有未保存的修改，确定关闭吗？`)) return;
  }
  if (IDE.chapterEdit && tab.kind === "chapter" && tab.round === IDE.chapterEdit.number) {
    if (IDE.chapterEdit.dirty && !force && !window.confirm("本章正文有未保存的修改，确定关闭吗？")) return;
    IDE.chapterEdit = null;
  }
  IDE.tabs.splice(index, 1);
  if (IDE.activeTabId === id) {
    const next = IDE.tabs[index] || IDE.tabs[index - 1] || null;
    IDE.activeTabId = next ? next.id : null;
  }
  renderTabs();
  renderActiveEditor();
  renderSidebar();
  renderTitlebar();
  markDirtyState();
}

function activateTab(id) {
  if (!IDE.tabs.some((tab) => tab.id === id)) return;
  IDE.activeTabId = id;
  renderTabs();
  renderActiveEditor();
  renderSidebar();
  renderTitlebar();
}

async function closeActiveTab() {
  if (!IDE.activeTabId) return;
  await closeTab(IDE.activeTabId);
}

function renderTabs() {
  const box = $("#tabs");
  box.replaceChildren();
  for (const tab of IDE.tabs) {
    const active = tab.id === IDE.activeTabId;
    const node = h("div", {
      class: `tab${active ? " active" : ""}${tab.dirty ? " dirty" : ""} ${tab.iconCls || ""}`,
      role: "tab", title: tab.title, "aria-selected": active ? "true" : "false", dataset: { tab: tab.id },
      onclick: () => activateTab(tab.id),
      onauxclick: (event) => { if (event.button === 1) { event.preventDefault(); closeTab(tab.id); } },
    }, icon(tab.icon || "files", "tab-icon"), h("span", { class: "tab-label", text: tab.title }),
      h("button", { type: "button", class: "tab-close", title: "关闭", "aria-label": "关闭" + tab.title, text: "×",
        onclick: (event) => { event.stopPropagation(); closeTab(tab.id); } }));
    box.appendChild(node);
  }
  const activeNode = box.querySelector(".tab.active");
  if (activeNode) activeNode.scrollIntoView({ inline: "nearest", block: "nearest" });
  renderTitlebar();
}

function renderBreadcrumbs(tab) {
  const box = $("#breadcrumbs");
  box.replaceChildren();
  if (!IDE.detail) return;
  const add = (label, iconName) => {
    if (box.childNodes.length) box.appendChild(h("span", { class: "crumb-sep", text: "›" }));
    box.appendChild(h("span", { class: "crumb-item" }, iconName ? icon(iconName) : null, h("span", { text: label })));
  };
  add(IDE.detail.title, "book");
  if (!tab) return;
  if (tab.kind === "welcome") add("欢迎");
  else if (tab.kind === "chapter") { add("小说正文", "folder"); add(`第 ${tab.round} 章`, "book"); }
  else if (tab.kind === "file") add(tab.file, tab.file.endsWith(".json") ? "json" : "md");
  else if (tab.kind === "relations") add("关系图", "network");
  else if (tab.kind === "memory") add("长期记忆", "db");
  else if (tab.kind === "timing") add("时间花费", "clock");
  else if (tab.kind === "models") add("模型中心", "cpu");
  else if (tab.kind === "terrain") add("地形 3DGS", "terrain");
  else if (tab.kind === "shorthand") add("人物速记", "hash");
  else if (tab.kind === "comic") add("AI漫剧工坊", "terrain");
}

function renderActiveEditor() {
  const box = $("#editors");
  box.replaceChildren();
  const tab = activeTab();
  renderBreadcrumbs(tab);
  if (!tab) {
    box.appendChild(h("div", { class: "empty-editors" },
      h("div", {}, "没有打开的编辑器。", h("br"), h("br"), "按 ", h("kbd", { text: "Ctrl+Shift+P" }), " 打开命令面板，或在左侧资源管理器选择章节与文件。")));
    updateDirtyIndicators();
    return;
  }
  let pane;
  if (tab.kind === "welcome") pane = buildWelcomePane();
  else if (tab.kind === "chapter") pane = buildChapterPane(tab);
  else if (tab.kind === "file") pane = buildFilePane(tab);
  else if (tab.kind === "relations") pane = buildRelationsPane();
  else if (tab.kind === "memory") {
    pane = buildMemoryPane();
    if (!IDE.memory.listing) ensureMemoryListing();
  } else if (tab.kind === "timing") pane = buildTimingPane();
  else if (tab.kind === "models") {
    pane = buildModelsPane();
    if (!IDE.modelsCenter.data && !IDE.modelsCenter.loading) ensureModelsCenter();
  }
  else if (tab.kind === "terrain") {
    pane = buildTerrainPane();
    if (!IDE.terrain.data && !IDE.terrain.loading) ensureTerrain();
  }
  else if (tab.kind === "shorthand") {
    pane = buildShorthandPane();
    if (!IDE.shorthand.data && !IDE.shorthand.loading) ensureShorthand();
  }
  else if (tab.kind === "comic") {
    pane = buildComicPane();
    if (!IDE.comic.data && !IDE.comic.loading) ensureComic();
  }
  else pane = h("div", { class: "empty-editors", text: "未知编辑器类型" });
  box.appendChild(pane);
  updateDirtyIndicators();
  renderStatusbar();
  renderTitlebar();
}

function updateDirtyIndicators() {
  const tab = activeTab();
  const dirty = tab && tab.dirty;
  $("#status-dirty").classList.toggle("hidden", !dirty);
  markDirtyState();
}

/* ================================================================ chapter progress / 剧情分叉 helpers */
function chapterCharCount(record) {
  return String((record && record.prose) || "").replace(/\s/g, "").length;
}

function chapterProgress(record = null) {
  const detail = IDE.detail;
  const target = Number((detail && detail.chapter_target_chars) || (detail && detail.dice && detail.dice.chapter_target_chars) || 0);
  const rounds = (detail && detail.rounds) || [];
  const latest = rounds.length ? rounds[rounds.length - 1] : null;
  const rec = record || latest;
  if (!rec) {
    return { hasChapter: false, isLatest: false, number: 1, chars: 0, target, remaining: target, needsFork: false, complete: false, forks: 0, pct: 0, next: 1 };
  }
  const chars = chapterCharCount(rec);
  const imported = Boolean(rec.imported);
  const needsFork = target > 0 && chars < target && !imported;
  return {
    hasChapter: true,
    isLatest: Boolean(latest && rec.number === latest.number),
    number: rec.number,
    chars,
    target,
    remaining: imported ? 0 : Math.max(0, target - chars),
    needsFork,
    complete: !needsFork,
    forks: (rec.forks || []).length,
    pct: imported ? 100 : (target > 0 ? Math.min(100, Math.round((chars / target) * 1000) / 10) : 100),
    next: rounds.length + 1,
    imported,
  };
}

function needsChapterFork() {
  const progress = chapterProgress();
  return Boolean(progress.hasChapter && progress.isLatest && progress.needsFork);
}

function chapterProgressBar(progress) {
  return h("div", { class: "chapter-progress-bar", title: `${progress.chars}/${progress.target} 字` },
    h("i", { class: progress.needsFork ? "" : "full", style: `width:${Math.max(0, Math.min(100, progress.pct))}%` }));
}

/* ================================================================ staging: director-authored appearance order */
function appearanceTableElement(orders, { compact = false } = {}) {
  const sourceLabel = { director: "导演生成", director_partial: "导演部分生成·已补全", fallback: "骰选回退", legacy: "旧章回填" };
  const list = (orders || []).filter((item) => item && item.entries && item.entries.length);
  const wrap = h("div", { class: "appearance-order" + (compact ? " compact" : "") });
  if (!list.length) {
    wrap.appendChild(h("p", { class: "side-hint", text: "尚无人物出场顺序表。生成新章节时，导演会先选角并排出登场顺序。" }));
    return wrap;
  }
  for (const table of list.slice(-3).reverse()) {
    const source = table.source || "legacy";
    wrap.appendChild(h("div", { class: "appearance-order-head" },
      h("b", { text: `第 ${table.chapter} 章` }),
      h("span", { class: "meta-chip appearance-source " + source, text: sourceLabel[source] || source }),
      h("span", { class: "side-hint", style: "margin-left:auto", text: `${table.entries.length} 位 · ${source === "legacy" ? "按旧章出镜顺序回填" : source === "fallback" ? "骰选兜底名单" : "导演选角结果"}` })));
    const rows = h("div", { class: "appearance-order-rows", role: "table", "aria-label": `第 ${table.chapter} 章人物出场顺序表` });
    for (const row of table.entries) {
      rows.appendChild(h("div", { class: "appearance-order-row", role: "row" },
        h("span", { class: "appearance-rank", text: String(row.order) }),
        h("span", { class: "appearance-name", text: row.name }),
        compact ? null : h("span", { class: "appearance-role", text: row.role || "" }),
        h("span", { class: "appearance-cue", text: row.entrance || (source === "director" ? "按导演顺序登场" : "按骰选顺序登场") })));
    }
    wrap.appendChild(rows);
  }
  return wrap;
}

function latestAppearanceOrder() {
  const orders = IDE.detail && IDE.detail.appearance_orders;
  return orders && orders.length ? orders[orders.length - 1] : null;
}

/* ================================================================ welcome pane */
function buildWelcomePane() {
  const detail = IDE.detail;
  const pane = h("div", { class: "editor-pane active" });
  const wrap = h("div", { class: "welcome" });
  wrap.appendChild(h("h1", { text: detail ? `《${detail.title}》` : "Spinning Mist" }));
  wrap.appendChild(h("p", { class: "welcome-sub", text: "本地多角色随机小说引擎 · VS Code 风格桌面工作台" }));
  const grid = h("div", { class: "welcome-grid" });
  const left = h("section", { class: "welcome-section" });
  left.appendChild(h("h3", { text: "开始" }));
  const action = (iconName, label, detailText, handler) => h("button", { type: "button", class: "welcome-action", onclick: handler }, icon(iconName), h("span", { text: label }), detailText ? h("span", { class: "wa-detail", text: detailText }) : null);
  left.appendChild(action("plus", "新建项目…", "Ctrl+N", openCreateModal));
  left.appendChild(action("export", "导入已有文本…", "TXT / MD / HTML / DOCX", () => openImportModal({ mode: "new" })));
  left.appendChild(action("terminal", "打开控制台…", "改设定 / 运行生成 · Ctrl+Shift+`", consoleFocus));
  const welcomeProgress = chapterProgress();
  left.appendChild(action("play", welcomeProgress.hasChapter && welcomeProgress.needsFork ? `生成剧情分叉（续入第 ${welcomeProgress.number} 章）` : "生成下一章", "Ctrl+Enter", () => triggerGenerate()));
  left.appendChild(action("edit", "打开创作控制", "Ctrl+Shift+G", () => activateView("write")));
  wrap.appendChild(grid);
  grid.appendChild(left);
  const right = h("section", { class: "welcome-section" });
  right.appendChild(h("h3", { text: "当前工作区" }));
  if (detail) {
    const record = detail.rounds[detail.rounds.length - 1];
    const progress = chapterProgress();
    const card = h("div", { class: "welcome-workspace" },
      h("div", { class: "ww-title", text: `《${detail.title}》` }),
      h("div", { class: "ww-sub", text: `${detail.world.premise || detail.world.era || detail.world.tone || "本地小说项目"}` }),
      h("div", { class: "ww-stats" },
        h("div", { class: "ww-stat" }, h("b", { text: String(detail.rounds.length) }), "章节总数"),
        h("div", { class: "ww-stat" }, h("b", { text: String(detail.characters.length) }), "角色"),
        h("div", { class: "ww-stat" }, h("b", { text: String(detail.relations.length) }), "关系对"),
        h("div", { class: "ww-stat" }, h("b", { text: String(detail.memory.stats.chunks || 0) }), "记忆片段"),
        h("div", { class: "ww-stat" }, h("b", { text: String(detail.seed) }), "随机种子"),
      ),
      progress.hasChapter && progress.target > 0 ? h("div", { class: "ww-progress" },
        h("div", { class: "ww-progress-line" },
          h("span", { text: `第 ${progress.number} 章进度` }),
          h("b", { text: `${progress.chars} / ${progress.target} 字` }),
          h("span", { class: progress.needsFork ? "ww-fork-tag" : "ww-done-tag", text: progress.needsFork ? `未满 · 还差 ${progress.remaining} 字 · 可剧情分叉` : "已写满" })),
        chapterProgressBar(progress)) : null,
      h("div", { class: "ww-sub", style: "margin:0", text: record ? (record.imported ? `最近一章：第 ${record.number} 章 · 导入原稿${record.imported_from ? " · " + record.imported_from : ""}` : `最近一章：第 ${record.number} 章 · ${record.event.category} · ${record.outcome.name} · 出镜 ${record.cast.join("、")}${progress.needsFork ? " · 剧情分叉续写中" : ""}`) : "尚未开篇：在左侧“创作控制”里点击“生成下一章”。" }),
    );
    right.appendChild(card);
    right.appendChild(h("h3", { text: "人物出场顺序表 · 导演选角" }));
    right.appendChild(appearanceTableElement(latestAppearanceOrder() ? [latestAppearanceOrder()] : [], { compact: true }));
  const quick = h("div", { class: "ww-quick", style: "gap:6px 12px;margin-bottom:18px;flex-wrap:wrap" },
      progress.hasChapter && progress.needsFork ? h("button", { type: "button", class: "vsc-btn small", onclick: () => { activateView("write"); triggerGenerate(); } }, icon("play"), `剧情分叉 · 续写第 ${progress.number} 章`) : null,
      h("button", { type: "button", class: "vsc-btn small secondary", onclick: () => { addChapterTab(Math.max(1, detail.rounds.length), true); renderTabs(); renderActiveEditor(); renderSidebar(); } }, icon("book"), detail.rounds.length ? "打开最新章节" : "打开第一章"),
      h("button", { type: "button", class: "vsc-btn small secondary", onclick: () => openImportModal({ mode: "append" }) }, icon("export"), "导入文本"),
      h("button", { type: "button", class: "vsc-btn small secondary", onclick: () => openSpecialTab("relations", true) }, icon("network"), "关系图"),
      h("button", { type: "button", class: "vsc-btn small secondary", onclick: () => openSpecialTab("memory", true) }, icon("db"), "长期记忆"),
      h("button", { type: "button", class: "vsc-btn small secondary", onclick: () => openSpecialTab("timing", true) }, icon("clock"), "时间花费"),
      h("button", { type: "button", class: "vsc-btn small secondary", onclick: openComicWorkbench }, icon("terrain"), "AI漫剧工坊"),
    );
    right.appendChild(quick);
  } else {
    right.appendChild(h("div", { class: "welcome-note", text: "还没有项目。新建一个项目，或从项目库恢复归档项目。" }));
  }
  right.appendChild(h("h3", { text: "最近项目" }));
  const recent = (IDE.library?.projects || []).slice().sort((a, b) => new Date(b.updated_at || 0) - new Date(a.updated_at || 0)).slice(0, 6);
  if (!recent.length) right.appendChild(h("p", { class: "welcome-note", text: "暂无项目。点击“新建项目…”开始。" }));
  for (const item of recent) {
    right.appendChild(h("button", { type: "button", class: "recent-item", onclick: () => openProjectFromSidebar(item.id) },
      h("div", { class: "recent-title" }, icon("book"), h("span", { text: `《${item.title}》` }), h("span", { class: "recent-meta", text: `${item.rounds} 章 · ${formatCompact(item.words)} 字 · ${formatRelative(item.updated_at)}` })),
      h("div", { class: "recent-path", text: `projects/${item.id}${item.tags && item.tags.length ? " · #" + item.tags.join(" #") : ""}` })));
  }
  right.appendChild(h("p", { class: "welcome-note", text: "提示：Ctrl+Shift+P 打开命令面板；左侧活动栏可切换资源管理器、创作控制、项目库、搜索、关系图、长期记忆、时间花费与设定。" }));
  grid.appendChild(right);
  pane.appendChild(wrap);
  return pane;
}

/* ================================================================ chapter pane */
function buildChapterPane(tab) {
  const pane = h("div", { class: "editor-pane active" });
  const detail = IDE.detail;
  const record = detail ? detail.rounds.find((r) => r.number === tab.round) : null;
  if (!record) { pane.appendChild(h("div", { class: "empty-editors", text: "这一章不存在或已被归档。" })); return pane; }
  const progress = chapterProgress(record);
  const imported = Boolean(record.imported);
  const chapterTitle = record.chapter_title || "";
  const latestNeedsFork = progress.isLatest && progress.needsFork;
  const editing = Boolean(IDE.chapterEdit && IDE.chapterEdit.number === record.number);
  const view = h("div", { class: "chapter-view" });
  const manual = record.manual_dice && Object.keys(record.manual_dice).length;
  const actionButtons = h("div", { style: "display:flex;gap:6px;margin-left:auto;flex-wrap:wrap;justify-content:flex-end" });
  if (editing) {
    actionButtons.appendChild(h("button", { type: "button", class: "vsc-btn small secondary", disabled: IDE.chapterEdit.busy, title: "从剪贴板粘贴到光标处；也可直接 Ctrl+V 或右键 → 粘贴", onclick: () => pasteIntoTextarea($("#chapter-edit-area"), "本章正文") }, icon("clipboard"), "粘贴"));
    actionButtons.appendChild(h("button", { type: "button", class: "vsc-btn small secondary", disabled: IDE.chapterEdit.busy, title: "复制编辑中的全文（选中文字后 Ctrl+C 也可）", onclick: () => copyWithToast(IDE.chapterEdit.draft, "编辑中的正文") }, icon("copy"), "复制全文"));
    actionButtons.appendChild(h("button", { type: "button", class: "vsc-btn small", disabled: IDE.chapterEdit.busy, onclick: () => saveChapterEdit() }, icon("save"), IDE.chapterEdit.busy ? "保存中…" : "保存正文"));
    actionButtons.appendChild(h("button", { type: "button", class: "vsc-btn small secondary", disabled: IDE.chapterEdit.busy, onclick: () => cancelChapterEdit() }, "取消"));
  } else {
    actionButtons.appendChild(h("button", { type: "button", class: "vsc-btn small secondary", title: "复制本章全文；也可选中任意文字后 Ctrl+C / 右键 → 复制", onclick: () => copyWithToast(record.prose || "", `第 ${record.number} 章正文`) }, icon("copy"), "复制正文"));
    actionButtons.appendChild(h("button", { type: "button", class: "vsc-btn small secondary", onclick: () => startChapterEdit(record.number) }, icon("edit"), "编辑正文"));
    actionButtons.appendChild(latestNeedsFork
      ? h("button", { type: "button", class: "vsc-btn small", onclick: () => { activateView("write"); triggerGenerate(); } }, icon("play"), `继续本章 · 剧情分叉（还差 ${progress.remaining} 字）`)
      : h("button", { type: "button", class: "vsc-btn small", onclick: () => { activateView("write"); const note = $("#side-note"); if (note) note.focus(); } }, icon("play"), progress.isLatest ? "打开创作控制，生成下一章" : "打开创作控制"));
  }
  const toolbar = h("div", { class: "chapter-toolbar" });
  if (imported) {
    toolbar.appendChild(h("span", { class: "meta-chip", text: "导入原稿" }));
    if (record.imported_from) toolbar.appendChild(h("span", { class: "meta-chip", title: record.imported_from, text: `来源：${String(record.imported_from).slice(0, 26)}` }));
    toolbar.appendChild(h("span", { class: "meta-chip complete", text: `字数：${progress.chars}` }));
  } else {
    toolbar.appendChild(h("span", { class: "meta-chip", text: `事件：${record.event.category}` }));
    toolbar.appendChild(h("span", { class: "meta-chip", text: `结局：d6=${record.outcome.roll} ${record.outcome.name}` }));
    toolbar.appendChild(h("span", { class: "meta-chip", text: `出镜：${record.cast.join("、")}` }));
    toolbar.appendChild(h("span", { class: "meta-chip", text: `分支：${record.chosen_index}/${record.options.length}` }));
    if (progress.target > 0) toolbar.appendChild(h("span", { class: "meta-chip" + (progress.needsFork ? " fork" : " complete"), text: `字数：${progress.chars}/${progress.target}` }));
    if ((record.forks || []).length) toolbar.appendChild(h("span", { class: "meta-chip fork", text: `剧情分叉 ${record.forks.length} 次` }));
    if (manual) toolbar.appendChild(h("span", { class: "meta-chip manual", text: "手动骰子" }));
  }
  toolbar.appendChild(actionButtons);
  view.appendChild(toolbar);
  view.appendChild(h("h1", { text: `第 ${record.number} 章${chapterTitle ? " · " + chapterTitle : ""}` }));
  view.appendChild(h("div", { class: "chapter-submeta", text: imported
    ? `外部导入原稿 · ${record.imported_from || "粘贴文本"}${record.imported_at ? " · " + record.imported_at : ""} · 共 ${progress.chars} 字 · 非骰子/模型生成，已视为完成章节；下次生成从第 ${record.number + 1} 章开始`
    : `${record.event.category} · ${record.event.text.slice(0, 48)}${record.event.text.length > 48 ? "…" : ""}${progress.target > 0 ? ` · 本章 ${progress.chars}/${progress.target} 字${progress.needsFork ? (progress.isLatest ? "（未满，可进行剧情分叉续写，新字数继续计入本章）" : "（未满）") : "（已写满）"}` : ""}` }));
  const chapterOrders = (detail.appearance_orders || []).filter((item) => Number(item.chapter) === Number(record.number));
  if (chapterOrders.length) {
    const orderDetails = h("details", { class: "chapter-details appearance-order-details", open: true });
    orderDetails.appendChild(h("summary", { text: "人物出场顺序表 · 导演选角与登场顺序" }));
    orderDetails.appendChild(appearanceTableElement(chapterOrders));
    view.appendChild(orderDetails);
  }
  const independentReview = record.independent_review;
  if (independentReview) {
    const reviewStatus = { passed: "全部通过", skipped: "未执行", partial: "部分审查", failed: "未通过" }[independentReview.status] || independentReview.status;
    const reviewDetails = h("details", { class: "chapter-details independent-review-details" });
    reviewDetails.appendChild(h("summary", { text: `独立审查 · ${reviewStatus}${independentReview.enabled ? `（已审 ${independentReview.reviewed} 项）` : "（没有独立的第二路由或已关闭）"}` }));
    const list = h("div", { class: "independent-review-list" });
    for (const item of independentReview.items || []) {
      const who = item.stage === "narrator" ? "旁白正文" : `${item.actor || "演员"}的表演`;
      const statusText = { passed: "通过", skipped: "跳过", rejected: "退回重写" }[item.status] || item.status;
      const lines = [h("b", { text: `${who} · ${statusText}` }), " ", h("span", { class: "meta-chip", text: `${item.reviewer_route || "—"}${item.independent === false ? " · 同路由" : ""}` })];
      if (item.status === "skipped") lines.push(h("div", { class: "side-hint", text: item.reason === "no_independent_model" ? "没有与被审查模型不同的可用路由；配置第二个模型后自动启用独立审查。" : "独立审查已关闭。" }));
      else lines.push(h("div", { class: "side-hint", text: `审查 ${item.attempts || (item.reviews || []).length} 稿${(item.reviews || []).length > 1 ? "，前稿被退回修改后通过" : ""}${item.review ? ` · 评分 ${item.review.score}` : ""}` }));
      list.appendChild(h("div", { class: "independent-review-row" }, ...lines));
    }
    reviewDetails.appendChild(list);
    view.appendChild(reviewDetails);
  }
  if (editing) {
    const editWrap = h("div", { class: "chapter-edit-wrap" });
    editWrap.appendChild(h("div", { class: "chapter-edit-hint" }, icon("edit"), "直接编辑本章正文（支持多段、换行）。", h("b", { text: " Ctrl+S 保存" }), "；保存后立即写回 state.json / novel.md，重新统计字数并重建本章长期记忆。关系数值不会因手改正文自动重算。"));
    const area = h("textarea", { class: "chapter-edit-area", id: "chapter-edit-area", spellcheck: "false", "aria-label": "编辑第 " + record.number + " 章正文" });
    area.value = IDE.chapterEdit.draft;
    area.addEventListener("input", () => { IDE.chapterEdit.draft = area.value; IDE.chapterEdit.dirty = area.value.trim() !== IDE.chapterEdit.original.trim(); markDirtyState(); const state = $("#chapter-edit-state"); if (state) state.textContent = IDE.chapterEdit.dirty ? "● 有未保存修改" : "已保存"; });
    editWrap.appendChild(area);
    editWrap.appendChild(h("div", { class: "chapter-edit-foot" }, h("span", { id: "chapter-edit-state", text: IDE.chapterEdit.dirty ? "● 有未保存修改" : "已保存" }), h("span", { text: `${String(IDE.chapterEdit.draft || "").replace(/\s/g, "").length} 字` })));
    view.appendChild(editWrap);
    pane.appendChild(view);
    return pane;
  }
  const prose = h("div", { class: "chapter-prose" });
  const paragraphs = (record.prose || "").split(/\n+/).map((p) => p.trim()).filter(Boolean);
  for (const p of paragraphs) prose.appendChild(h("p", { text: p }));
  view.appendChild(prose);
  if (imported) {
    const importDetails = h("details", { class: "chapter-details" });
    importDetails.appendChild(h("summary", { text: "导入原稿信息（无骰子记录 / 无候选分支）" }));
    const importBody = h("div", { class: "details-body" },
      h("p", {}, h("span", { class: "label", text: "来源文件：" }), record.imported_from || "粘贴文本"),
      h("p", {}, h("span", { class: "label", text: "导入时间：" }), record.imported_at || "—"),
      h("p", { text: "本章由外部已写好的文本原样导入；没有骰子、候选分支、角色排练或剧情分叉记录。可直接点“编辑正文”修改并保存；如需进入长期记忆检索，请到“长期记忆”面板执行“补索引”。下次生成会开启新章节，不会在本章内续写分叉。" }));
    importDetails.appendChild(importBody);
    view.appendChild(importDetails);
    pane.appendChild(view);
    return pane;
  }
  const details = h("details", { class: "chapter-details" });
  details.appendChild(h("summary", { text: (record.forks || []).length ? `骰子记录、候选分支、剧情分叉记录（${record.forks.length} 次）与角色排练素材` : "骰子记录、候选分支与角色排练素材" }));
  const body = h("div", { class: "details-body" });
  for (const roll of record.rolls || []) {
    const value = roll.kind === "cast" ? `${roll.result}${roll.forced ? "（事件卡点名）" : "（加权票）"}` : `${roll.roll} → ${roll.result}`;
    body.appendChild(h("p", {}, h("span", { class: "label", text: `${roll.label}${roll.manual ? "（手动）" : ""}：` }), value));
  }
  if (record.user_note) body.appendChild(h("p", {}, h("span", { class: "label", text: "作者指示：" }), record.user_note));
  body.appendChild(h("p", { class: "label", text: "全部候选走向：" }));
  record.options.forEach((option, index) => body.appendChild(h("p", { text: `${index + 1}. ${option}${index + 1 === record.chosen_index ? "  ← 抽中" : ""}` })));
  for (const line of record.dialogue || []) {
    body.appendChild(h("p", { class: "role-line", text: `${line.character} 的表演素材：` }));
    body.appendChild(h("p", { text: line.text }));
  }
  for (const fork of record.forks || []) {
    const beforeChars = Math.max(0, Number(fork.words_total || 0) - Number(fork.words_added || 0));
    body.appendChild(h("p", { class: "role-line", style: "margin-top:12px", text: `剧情分叉 ${fork.index}（续入本章 +${fork.words_added} 字；累计 ${beforeChars} → ${fork.words_total}${progress.target > 0 ? "/" + progress.target : ""} 字）` }));
    body.appendChild(h("p", { text: `走向 ${fork.chosen_index}/${fork.options.length}：${fork.direction}` }));
    if (fork.user_note) body.appendChild(h("p", {}, h("span", { class: "label", text: "作者指示：" }), fork.user_note));
    for (const line of fork.dialogue || []) {
      body.appendChild(h("p", { class: "role-line", text: `剧情分叉 ${fork.index} · ${line.character} 的表演素材：` }));
      body.appendChild(h("p", { text: line.text }));
    }
    body.appendChild(h("p", { class: "label", text: `剧情分叉 ${fork.index} 候选走向：` }));
    (fork.options || []).forEach((option, index) => body.appendChild(h("p", { text: `${index + 1}. ${option}${index + 1 === fork.chosen_index ? "  ← 抽中" : ""}` })));
  }
  details.appendChild(body);
  view.appendChild(details);
  pane.appendChild(view);
  return pane;
}

/* ================================================================ in-app chapter / manuscript editing */
function startChapterEdit(number) {
  const record = IDE.detail && (IDE.detail.rounds || []).find((item) => item.number === number);
  if (!record) { toast("章节不存在", "error"); return; }
  IDE.chapterEdit = { number, draft: record.prose || "", original: record.prose || "", dirty: false, busy: false };
  markDirtyState();
  renderActiveEditor();
  renderSidebar();
  const area = $("#chapter-edit-area");
  if (area) { try { area.focus(); area.setSelectionRange(area.value.length, area.value.length); } catch (err) { /* ignore */ } }
}

function cancelChapterEdit() {
  if (!IDE.chapterEdit) return;
  if (IDE.chapterEdit.dirty && !window.confirm("放弃对本章正文的未保存修改？")) return;
  IDE.chapterEdit = null;
  markDirtyState();
  renderActiveEditor();
  renderSidebar();
}

async function saveChapterEdit() {
  if (!IDE.chapterEdit || IDE.chapterEdit.busy || !IDE.pid) return;
  const edit = IDE.chapterEdit;
  if (!String(edit.draft || "").trim()) { toast("正文不能为空，未保存", "error"); return; }
  edit.busy = true;
  renderActiveEditor();
  try {
    const result = await api(`/api/projects/${encodeURIComponent(IDE.pid)}/chapters/${edit.number}`, { method: "PUT", body: { prose: edit.draft } });
    IDE.detail = result.detail;
    if (result.library) { IDE.library = result.library; IDE.projects = result.library.projects || []; }
    IDE.chapterEdit = null;
    renderEverything();
    toast(`第 ${edit.number} 章正文已保存：${result.chars} 字；已写回 novel.md 并重建本章长期记忆`, "success");
  } catch (err) {
    edit.busy = false;
    toast("保存正文失败：" + err.message, "error");
    renderActiveEditor();
  }
}

/* ================================================================ file editor pane */
function linesText(text) {
  const count = Math.max(1, String(text).split("\n").length);
  let out = "";
  for (let i = 1; i <= count; i += 1) out += i + "\n";
  return out;
}

function buildFilePane(tab) {
  const pane = h("div", { class: "editor-pane file-pane active" });
  const toolbar = h("div", { class: "file-toolbar" });
  const stateNode = h("span", { class: "doc-state" });
  const saveBtn = h("button", { type: "button", class: "vsc-btn small", disabled: tab.readOnly, onclick: () => saveActiveFile() }, icon("save"), "保存");
  const revertBtn = h("button", { type: "button", class: "vsc-btn small secondary", disabled: tab.readOnly, onclick: () => revertActiveFile() }, "还原");
  const copyBtn = h("button", { type: "button", class: "vsc-btn small secondary", title: "复制当前文件全文；也可选中文字后 Ctrl+C / 右键复制", onclick: () => copyWithToast(area.value, tab.file) }, icon("copy"), "复制");
  const pasteBtn = h("button", { type: "button", class: "vsc-btn small secondary", disabled: tab.readOnly, title: tab.readOnly ? "只读预览不可粘贴" : "从剪贴板粘贴到光标处；也可 Ctrl+V / 右键 → 粘贴", onclick: () => pasteIntoTextarea(area, tab.file) }, icon("clipboard"), "粘贴");
  toolbar.appendChild(h("span", { class: "doc-path", text: `${IDE.detail ? "《" + IDE.detail.title + "》" : ""} › ${tab.file}` }));
  toolbar.appendChild(h("span", { class: "spacer" }));
  if (tab.readOnly) toolbar.appendChild(h("span", { class: "read-only-hint", text: "只读预览" }));
  toolbar.appendChild(stateNode); toolbar.appendChild(copyBtn); toolbar.appendChild(pasteBtn); toolbar.appendChild(revertBtn); toolbar.appendChild(saveBtn);
  const gutter = h("pre", { class: "code-gutter", text: linesText(tab.text) });
  const area = h("textarea", { class: "code-area" + (tab.readOnly ? " readonly" : ""), spellcheck: "false", wrap: "off", readonly: tab.readOnly, "aria-label": tab.file });
  area.value = tab.text;
  const refreshState = () => {
    stateNode.textContent = tab.dirty ? "● 有未保存修改" : (tab.readOnly ? "" : "已保存");
    stateNode.classList.toggle("dirty-note", tab.dirty);
    saveBtn.disabled = tab.readOnly || !tab.dirty;
    revertBtn.disabled = tab.readOnly || !tab.dirty;
    const tabNode = document.querySelector(`.tab[data-tab="${CSS.escape(tab.id)}"]`);
    if (tabNode) { tabNode.classList.toggle("dirty", tab.dirty); }
    $("#status-dirty").classList.toggle("hidden", !tab.dirty);
    markDirtyState();
    renderTitlebar();
  };
  refreshState();
  area.addEventListener("input", () => {
    tab.text = area.value;
    tab.dirty = tab.text !== tab.original;
    gutter.textContent = linesText(tab.text);
    refreshState();
  });
  area.addEventListener("scroll", () => { gutter.scrollTop = area.scrollTop; });
  area.addEventListener("keydown", (event) => {
    if (event.key === "Tab" && !event.ctrlKey && !event.altKey && !event.metaKey) {
      event.preventDefault();
      const start = area.selectionStart, end = area.selectionEnd;
      area.setRangeText("  ", start, end, "end");
      area.dispatchEvent(new Event("input", { bubbles: true }));
    }
  });
  const editor = h("div", { class: "code-editor" }, gutter, area);
  pane.appendChild(toolbar);
  pane.appendChild(editor);
  return pane;
}

async function saveTabFile(tab) {
  if (!tab || tab.kind !== "file" || tab.readOnly) return true;
  if (!tab.dirty) return true;
  try {
    const response = await api(`/api/projects/${encodeURIComponent(IDE.pid)}/file`, { method: "PUT", body: { name: tab.file, content: tab.text } });
    tab.original = tab.text;
    tab.dirty = false;
    IDE.cache.set(`${IDE.pid}:${tab.file}`, { text: tab.text, missing: false });
    if (response.detail) IDE.detail = response.detail;
    return true;
  } catch (err) {
    addProblem(`保存 ${tab.file} 失败：${err.message}`);
    toast(`保存 ${tab.file} 失败：${err.message}`, "error");
    return false;
  }
}

async function saveActiveFile() {
  const tab = activeTab();
  if (!tab || tab.kind !== "file") { toast("当前编辑器不是可保存的设定文件"); return; }
  if (tab.readOnly) { toast("该文件由系统自动生成，为只读预览"); return; }
  if (!tab.dirty) { toast("没有需要保存的修改"); return; }
  if (await saveTabFile(tab)) {
    toast(`已保存 ${tab.file}`, "success");
    try { await refreshLibraryState(); } catch (err) { /* ignore */ }
    renderEverything();
    const freshTab = activeTab();
    if (freshTab && freshTab.id === tab.id) {
      const newTabNode = document.querySelector(`.tab[data-tab="${CSS.escape(tab.id)}"]`);
      if (newTabNode) newTabNode.classList.remove("dirty");
    }
  }
}

function revertActiveFile() {
  const tab = activeTab();
  if (!tab || tab.kind !== "file" || tab.readOnly || !tab.dirty) return;
  if (!window.confirm("放弃对当前文件的未保存修改，还原到上次保存的内容？")) return;
  tab.text = tab.original; tab.dirty = false;
  renderTabs();
  renderActiveEditor();
  renderTitlebar();
}

async function saveAllFiles() {
  let saved = 0;
  for (const tab of IDE.tabs.filter((item) => item.kind === "file" && item.dirty && !item.readOnly)) {
    if (await saveTabFile(tab)) saved += 1;
  }
  if (saved) {
    toast(`已保存 ${saved} 个文件`, "success");
    await refreshLibraryState();
    renderEverything();
  } else toast("没有需要保存的修改");
}

/* ================================================================ special editor panes */
function buildRelationsPane() {
  const pane = h("div", { class: "editor-pane active" });
  if (!IDE.detail) { pane.appendChild(h("div", { class: "empty-editors", text: "未打开项目" })); return pane; }
  const detail = IDE.detail;
  const dim = IDE.relationsDim;
  const rows = detail.relations || [];
  const wrap = h("div", { class: "special-pane" });
  const seg = h("div", { class: "vsc-seg" });
  for (const [key, label] of [["trust", "信任"], ["affinity", "好感 / 亲近"], ["tension", "张力 / 对抗"], ["overview", "三值总览"]]) {
    seg.appendChild(h("button", { type: "button", class: dim === key ? "active" : "", text: label, onclick: () => { IDE.relationsDim = key; renderActiveEditor(); } }));
  }
  wrap.appendChild(h("div", { class: "special-head" },
    h("div", {}, h("h2", { text: "多人关系数值图" }), h("p", { text: "−100 到 100；线条越粗、越亮表示绝对值越大。每章生成后自动由模型评估（失败时退回确定性规则）。点击维度切换视图。" })),
    seg));
  const color = dim === "overview" ? "#dcdcaa" : DIM_META[dim].color;
  const W = 640, H = 470, cx = W / 2, cy = H / 2, radius = detail.characters.length <= 2 ? 170 : 165;
  const svg = svgEl("svg", { viewBox: `0 0 ${W} ${H}`, role: "img", "aria-label": "人物关系图" });
  svg.appendChild(svgEl("defs", {}, svgEl("radialGradient", { id: "ideNodeFill", cx: "35%", cy: "25%", r: "85%" },
    svgEl("stop", { offset: "0%", "stop-color": "#2d4a63" }), svgEl("stop", { offset: "100%", "stop-color": "#252526" }))));
  svg.appendChild(svgEl("circle", { cx, cy, r: radius + 46, fill: "none", stroke: "#2f3c49", "stroke-width": 1, "stroke-dasharray": "3 9" }));
  const positions = {};
  detail.characters.forEach((character, index) => {
    const angle = -Math.PI / 2 + (2 * Math.PI * index) / detail.characters.length;
    positions[character.name] = { x: cx + radius * Math.cos(angle), y: cy + radius * Math.sin(angle), character };
  });
  rows.forEach((row, rowIndex) => {
    const pa = positions[row.a], pb = positions[row.b];
    if (!pa || !pb) return;
    const dx = pb.x - pa.x, dy = pb.y - pa.y, len = Math.hypot(dx, dy) || 1;
    let width, opacity, dash = "";
    if (dim === "overview") {
      const strength = (Math.abs(row.trust) + Math.abs(row.affinity) + Math.abs(row.tension)) / 3;
      width = 1.5 + (strength / 100) * 6; opacity = 0.35 + (strength / 100) * 0.5;
    } else {
      const value = Number(row[dim]) || 0;
      width = value === 0 ? 1.2 : 1.5 + (Math.min(100, Math.abs(value)) / 100) * 9;
      opacity = 0.3 + (Math.min(100, Math.abs(value)) / 100) * 0.65;
      if (value === 0) dash = "6 7";
    }
    const line = svgEl("line", { x1: pa.x, y1: pa.y, x2: pb.x, y2: pb.y, stroke: color, "stroke-width": width.toFixed(2), "stroke-opacity": opacity.toFixed(2), "stroke-linecap": "round", "stroke-dasharray": dash });
    line.appendChild(svgEl("title", {}, `${row.a} ↔ ${row.b}\n信任 ${row.trust} · 好感 ${row.affinity} · 张力 ${row.tension}\n${row.note || ""}`));
    svg.appendChild(line);
    const sign = rowIndex % 2 === 0 ? 1 : -1;
    const offset = sign * (14 + (rowIndex % 3) * 5);
    const lx = (pa.x + pb.x) / 2 + (-dy / len) * offset;
    const ly = (pa.y + pb.y) / 2 + (dx / len) * offset;
    const label = dim === "overview" ? `信${row.trust} 亲${row.affinity} 张${row.tension}` : `${row[dim] > 0 ? "+" : ""}${row[dim]}`;
    svg.appendChild(svgEl("text", { x: lx, y: ly, fill: color, "font-size": dim === "overview" ? "11" : "14", "font-weight": "700", "text-anchor": "middle", "dominant-baseline": "middle", stroke: "#1e1e1e", "stroke-width": "4", "paint-order": "stroke" }, label));
  });
  for (const character of detail.characters) {
    const p = positions[character.name];
    const g = svgEl("g");
    g.appendChild(svgEl("circle", { cx: p.x, cy: p.y, r: 31, fill: "url(#ideNodeFill)", stroke: "#569cd6", "stroke-width": 2 }));
    g.appendChild(svgEl("circle", { cx: p.x, cy: p.y, r: 37, fill: "none", stroke: "#569cd6", "stroke-opacity": 0.2, "stroke-width": 1 }));
    g.appendChild(svgEl("text", { x: p.x, y: p.y + 1, fill: "#e7e7e7", "font-size": character.name.length > 3 ? "12" : "15", "font-weight": "700", "text-anchor": "middle", "dominant-baseline": "middle", "font-family": "Microsoft YaHei UI, sans-serif" }, character.name));
    g.appendChild(svgEl("text", { x: p.x, y: p.y + 52, fill: "#8a8a8a", "font-size": "11", "text-anchor": "middle" }, (character.role || "").slice(0, 10)));
    g.appendChild(svgEl("title", {}, `${character.name} · ${character.role}`));
    svg.appendChild(g);
  }
  const history = detail.relation_history || [];
  const latestRound = history.length ? Math.max(...history.map((item) => item.round)) : null;
  const side = h("div", { class: "rel-side" },
    h("div", { class: "vsc-card" }, h("h4", { text: dim === "overview" ? "三值总览" : `当前维度：${DIM_META[dim].label}` }),
      ["trust", "affinity", "tension"].map((key) => h("div", { class: "legend-row" }, h("span", { class: "legend-dot", style: `background:${DIM_META[key].color}` }), `${DIM_META[key].label}${dim === key ? "（当前线条）" : ""}`)),
      h("p", { class: "side-hint", text: "虚线表示中立 0。每章完成后自动更新当前值并在“最近变化”列记录增量与原因。" })),
    h("div", { class: "vsc-card" }, h("h4", { text: "当前数值" }),
      rows.map((row) => h("div", { class: "legend-row", style: "justify-content:space-between;gap:8px" }, h("span", { text: `${row.a} ↔ ${row.b}` }), h("b", { style: "font-family:var(--mono);font-weight:500;color:#dcdcaa", text: `信${row.trust} 亲${row.affinity} 张${row.tension}` }))),
      h("p", { class: "side-hint", text: latestRound ? `最近更新：第 ${latestRound} 章，共 ${history.filter((x) => x.round === latestRound).length} 对关系变化。` : "尚无变化记录，生成下一章后自动评估。" })),
  );
  wrap.appendChild(h("div", { class: "rel-layout" }, h("div", { class: "rel-graph-box" }, svg), side));
  // table
  const table = h("table", { class: "vsc-table" });
  table.appendChild(h("thead", {}, h("tr", {}, ["角色对", "信任 trust", "好感 affinity", "张力 tension", "最近变化", "备注"].map((t) => h("th", { text: t })))));
  const tbody = h("tbody");
  const latestByKey = {};
  for (const item of history) latestByKey[item.key] = item;
  for (const row of rows) {
    const last = latestByKey[`${row.a}|${row.b}`];
    const deltaBits = last ? Object.entries(last.deltas || {}).map(([k, v]) => `${DIM_META[k] ? DIM_META[k].letter : k} ${v > 0 ? "+" : ""}${v}`).join(" · ") : "";
    tbody.appendChild(h("tr", {},
      h("td", {}, h("b", { text: `${row.a} ↔ ${row.b}` })),
      ...["trust", "affinity", "tension"].map((key) => h("td", { class: "num " + DIM_META[key].cls, text: `${row[key] > 0 ? "+" : ""}${row[key]}` })),
      h("td", {}, last ? h("div", {}, h("div", { text: `第 ${last.round} 章 · ${last.source === "model" ? "模型评估" : "规则回退"}` }), h("div", { class: "side-hint", text: deltaBits || "无变化" }), last.reason ? h("div", { class: "side-hint", text: last.reason }) : null) : h("span", { class: "side-hint", text: "—" })),
      h("td", { style: "color:#9d9d9d", text: row.note || "—" })));
  }
  table.appendChild(tbody);
  wrap.appendChild(h("div", { class: "vsc-table-wrap" }, table));
  pane.appendChild(wrap);
  return pane;
}

function buildTimingPane() {
  const pane = h("div", { class: "editor-pane active" });
  if (!IDE.detail) { pane.appendChild(h("div", { class: "empty-editors", text: "未打开项目" })); return pane; }
  const report = IDE.detail.timing_report || { rows: [], total_wall_ms: 0, total_calls: 0, round_wall: [] };
  const rows = report.rows || [];
  const wrap = h("div", { class: "special-pane" });
  wrap.appendChild(h("div", { class: "special-head" }, h("div", {}, h("h2", { text: "时间花在哪里" }), h("p", { text: "每次模型 / 向量调用按阶段计时；llama.cpp 的 prompt_ms / predicted_ms 拆出提示处理与生成，其余为本地开销。模型加载不计入调用计时。" }))));
  wrap.appendChild(h("div", { class: "stat-row" },
    h("div", { class: "vsc-stat" }, h("div", { class: "k", text: "模型 / 向量调用累计" }), h("div", { class: "v", text: `${(report.total_wall_ms / 1000).toFixed(1)} s` }), h("div", { class: "s", text: `${report.total_calls} 次调用` })),
    h("div", { class: "vsc-stat" }, h("div", { class: "k", text: "章节实际墙钟累计" }), h("div", { class: "v", text: `${(report.total_round_wall_ms / 1000).toFixed(1)} s` }), h("div", { class: "s", text: `${(report.round_wall || []).length} 章（含后处理与本地开销）` })),
    h("div", { class: "vsc-stat" }, h("div", { class: "k", text: "最大耗时阶段" }), h("div", { class: "v", text: rows.length ? rows.slice().sort((a, b) => b.wall_ms - a.wall_ms)[0].label : "—" }), h("div", { class: "s", text: rows.length ? `${(rows.slice().sort((a, b) => b.wall_ms - a.wall_ms)[0].wall_ms / 1000).toFixed(1)} s · 占调用时间 ${rows.slice().sort((a, b) => b.wall_ms - a.wall_ms)[0].share_pct}%` : "暂无记录" })),
  ));
  if (!rows.length) {
    wrap.appendChild(h("div", { class: "empty-note", text: "暂无调用记录。生成章节、执行记忆检索或生成角色描写后，这里会出现分阶段耗时。" }));
  } else {
    const table = h("table", { class: "vsc-table" });
    table.appendChild(h("thead", {}, h("tr", {}, ["阶段", "调用次数", "总耗时(s)", "占比", "平均(s)", "输入 tok", "输出 tok", "提示处理(s)", "生成(s)", "其他开销(s)", "模型"].map((t) => h("th", { text: t })))));
    const tbody = h("tbody");
    for (const row of rows) {
      tbody.appendChild(h("tr", {},
        h("td", {}, h("div", {}, row.label), h("div", { class: "timing-bar" }, h("i", { style: `width:${Math.min(100, row.share_pct)}%` }))),
        h("td", { class: "num", text: row.calls }),
        h("td", { class: "num", text: (row.wall_ms / 1000).toFixed(1) }),
        h("td", { class: "num", text: `${row.share_pct.toFixed(1)}%` }),
        h("td", { class: "num", text: (row.avg_ms / 1000).toFixed(1) }),
        h("td", { class: "num", text: row.prompt_tokens || "—" }),
        h("td", { class: "num", text: row.completion_tokens || "—" }),
        h("td", { class: "num", text: row.has_server_timings ? (row.prompt_ms / 1000).toFixed(1) : "—" }),
        h("td", { class: "num", text: row.has_server_timings ? (row.predicted_ms / 1000).toFixed(1) : "—" }),
        h("td", { class: "num", text: (row.other_ms / 1000).toFixed(1) }),
        h("td", { text: (row.models || []).join(", ") || "—" })));
    }
    table.appendChild(tbody);
    wrap.appendChild(h("div", { class: "vsc-table-wrap" }, table));
  }
  wrap.appendChild(h("h3", { style: "margin:18px 0 8px;font-size:13px;font-weight:600;color:#e7e7e7", text: "按章节的实际墙钟耗时" }));
  const walls = report.round_wall || [];
  if (!walls.length) wrap.appendChild(h("div", { class: "empty-note", text: "暂无按章节的实际墙钟记录（旧版本生成的章节不含）。" }));
  else wrap.appendChild(h("div", { class: "stat-row" }, walls.slice().reverse().map((item) => h("div", { class: "vsc-stat" },
    h("div", { class: "k", text: `第 ${item.round} 章 · 实际墙钟` }), h("div", { class: "v", text: `${(item.wall_ms / 1000).toFixed(1)} s` }), h("div", { class: "s", text: `模型/向量 ${(item.llm_ms / 1000).toFixed(1)} s · 本地其他 ${(item.overhead_ms / 1000).toFixed(1)} s` })))));
  pane.appendChild(wrap);
  return pane;
}

function buildMemoryPane() {
  const pane = h("div", { class: "editor-pane active" });
  if (!IDE.detail) { pane.appendChild(h("div", { class: "empty-editors", text: "未打开项目" })); return pane; }
  const mem = IDE.memory;
  const detail = IDE.detail;
  const wrap = h("div", { class: "special-pane" });
  const stats = (mem.listing && mem.listing.stats) || detail.memory.stats || {};
  wrap.appendChild(h("div", { class: "special-head" },
    h("div", {}, h("h2", { text: "角色长期记忆向量库" }), h("p", { text: "每章生成完成后自动切块、用 bge-m3 嵌入写入向量库；演员只检索自己见证过的旧事。下面的按钮仅用于给旧版本生成的历史章节补建索引。" })),
    h("span", { class: "meta-chip", text: `${stats.chunks || 0} 个片段 · 已索引 ${(stats.chapters || []).length ? "第 " + stats.chapters.join("、") + " 章" : "0 章"} · ${stats.models?.join(", ") || detail.memory.model || "bge-m3"}` })));
  const queryInput = h("input", { type: "text", class: "vsc-input", id: "mem-query", placeholder: "自然语言检索，例如：怀表、旧报纸、封死的暗道……", value: mem.query, autocomplete: "on" });
  queryInput.addEventListener("input", () => { mem.query = queryInput.value; });
  queryInput.addEventListener("keydown", (event) => { if (event.key === "Enter") { event.preventDefault(); searchMemoryFromIDE(); } });
  const charSelect = h("select", { class: "vsc-select", id: "mem-character" }, h("option", { value: "", text: "全部角色视角（作者）" }), ...detail.characters.map((character) => h("option", { value: character.name, text: `只看 ${character.name} 见证的记忆` })));
  charSelect.value = mem.character || "";
  charSelect.addEventListener("change", () => { mem.character = charSelect.value; });
  const topk = h("select", { class: "vsc-select", id: "mem-topk" }, ["3", "5", "10"].map((n) => h("option", { value: n, text: `Top ${n}` })));
  topk.value = mem.topK || "5";
  topk.addEventListener("change", () => { mem.topK = topk.value; });
  const searchBtn = h("button", { type: "button", class: "vsc-btn small", onclick: () => searchMemoryFromIDE() }, icon("search"), "语义检索");
  const indexBtn = h("button", { type: "button", class: "vsc-btn small secondary", onclick: () => indexMemoryFromIDE() }, icon("refresh"), "给旧章节补建索引");
  wrap.appendChild(h("div", { class: "mem-toolbar" }, queryInput, charSelect, topk, searchBtn, indexBtn));
  const isListing = mem.results === null;
  const noteText = mem.error || mem.note || (mem.listing ? (isListing
    ? `新章节会自动写入向量库。当前共 ${stats.chunks || 0} 个片段（正文场景 ${stats.scene_chunks || 0}、角色表演 ${stats.inner_chunks || 0}），模型 ${(stats.models || []).join(", ") || "尚未写入"}，维度 ${stats.dim || "-"}。下方按章节列出全部片段；输入问题可按语义检索。`
    : `语义检索“${mem.query}” · ${mem.character ? "角色视角：" + mem.character + "（只返回该角色见证过的片段）" : "作者视角：全部片段"} · 返回 ${(mem.results || []).length} 条`) : "正在加载向量库…");
  wrap.appendChild(h("div", { class: "mem-note", text: noteText }));
  const listBox = h("div", { class: "mem-list" });
  const results = mem.results === null ? ((mem.listing && mem.listing.chunks || []).slice().reverse().map((item) => ({ ...item, withScore: false }))) : (mem.results || []).map((item) => ({ ...item, withScore: true }));
  if (!results.length) listBox.appendChild(h("div", { class: "empty-note", text: mem.results === null ? "还没有记忆片段。生成第一章后会自动写入；旧项目可点击“给旧章节补建索引”。" : "没有找到匹配片段。可以换一个问法，或先补建旧章节索引。" }));
  for (const item of results) {
    const kindLabel = item.kind === "inner" ? "角色表演 / 心声" : "正文场景";
    listBox.appendChild(h("div", { class: "mem-item" },
      h("div", { class: "mem-item-head" }, h("span", { class: "tag", text: `第 ${item.chapter} 章` }), h("span", { class: "tag " + (item.kind === "inner" ? "inner" : ""), text: kindLabel }), h("span", { text: "见证者：" + (item.witnesses || []).join("、") }), item.withScore ? h("span", { class: "score", text: `相似度 ${Number(item.score).toFixed(4)}` }) : null),
      h("p", { text: item.text || "" })));
  }
  wrap.appendChild(listBox);
  pane.appendChild(wrap);
  return pane;
}

async function ensureMemoryListing(force = false) {
  if (!IDE.pid) return;
  if (IDE.memory.listing && !force) return;
  try {
    const data = await api(`/api/projects/${encodeURIComponent(IDE.pid)}/memory`);
    IDE.memory.listing = data;
    IDE.memory.error = "";
    if (activeTab() && activeTab().kind === "memory") renderActiveEditor();
  } catch (err) { IDE.memory.error = "读取长期记忆失败：" + err.message; }
}

async function searchMemoryFromIDE() {
  const mem = IDE.memory;
  const query = (mem.query || "").trim();
  if (!query) { mem.results = null; mem.note = ""; if (activeTab()?.kind === "memory") renderActiveEditor(); return; }
  mem.note = "正在把问题嵌入向量并做余弦相似度检索…"; mem.error = "";
  if (activeTab()?.kind === "memory") renderActiveEditor();
  try {
    const params = new URLSearchParams({ q: query, top_k: mem.topK || "5" });
    if (mem.character) params.set("character", mem.character);
    const data = await api(`/api/projects/${encodeURIComponent(IDE.pid)}/memory/search?${params.toString()}`);
    mem.results = data.results || [];
    mem.note = "";
  } catch (err) { mem.error = "检索失败：" + err.message; mem.results = []; }
  if (activeTab()?.kind === "memory") renderActiveEditor();
}

async function indexMemoryFromIDE() {
  if (!IDE.pid) return;
  addOutput(IDE.generating ? "生成期间补建长期记忆索引（索引与生成结果会在提交时合并）…" : "开始为旧章节补建长期记忆索引…");
  try {
    const result = await api(`/api/projects/${encodeURIComponent(IDE.pid)}/memory/index`, { method: "POST", body: {} });
    const stats = result.stats || {};
    addOutput(`索引完成：本次新增 ${result.indexed_rounds ?? 0} 章，共 ${stats.chunks || 0} 个片段`);
    toast(`记忆索引完成：共 ${stats.chunks || 0} 个片段`, "success");
    IDE.detail = await api(`/api/projects/${encodeURIComponent(IDE.pid)}`);
    await ensureMemoryListing(true);
    renderSidebar(); renderStatusbar();
    if (activeTab()?.kind === "welcome") renderActiveEditor();
  } catch (err) { addProblem("补建记忆索引失败：" + err.message); toast("补建记忆索引失败：" + err.message, "error"); }
}

/* ================================================================ sidebar */
function renderActivityBar() {
  $$(".activity-btn").forEach((button) => button.classList.toggle("active", button.dataset.view === IDE.activeView));
}

function renderSidebar() {
  updateLayoutClasses();
  const titles = { explorer: "资源管理器", write: "创作控制", library: "项目库", search: "搜索", relations: "关系图", memory: "长期记忆", timing: "时间花费", models: "模型中心", terrain: "地形 3DGS", shorthand: "人物速记", comic: "AI漫剧工坊", settings: "设定" };
  $("#sidebar-title").textContent = titles[IDE.activeView] || "资源管理器";
  const actions = $("#sidebar-actions");
  actions.replaceChildren();
  const actionBtn = (iconName, title, handler) => h("button", { type: "button", class: "icon-btn", title, "aria-label": title, onclick: handler }, icon(iconName));
  if (IDE.activeView === "explorer") {
    actions.appendChild(actionBtn("plus", "新建项目", openCreateModal));
    actions.appendChild(actionBtn("export", "导入已有文本", () => openImportModal({ mode: "new" })));
    actions.appendChild(actionBtn("person", "新建角色", openCharacterModal));
    actions.appendChild(actionBtn("refresh", "重新扫描项目并刷新当前项目", async () => { await refreshCurrentDetail(); await refreshLibraryState(); renderSidebar(); toast("资源管理器已刷新"); }));
  } else if (IDE.activeView === "library") {
    actions.appendChild(actionBtn("plus", "新建项目", openCreateModal));
    actions.appendChild(actionBtn("export", "导入已有文本", () => openImportModal({ mode: "new" })));
    actions.appendChild(actionBtn("refresh", "重新扫描项目库", async () => { await refreshLibraryState(); renderSidebar(); toast("项目库已重新扫描"); }));
  } else if (IDE.activeView === "write") {
    actions.appendChild(actionBtn("refresh", "刷新当前项目数据", async () => { await refreshCurrentDetail(); renderSidebar(); }));
  }
  let content;
  if (IDE.activeView === "write") content = buildWriteView();
  else if (IDE.activeView === "library") content = buildLibraryView();
  else if (IDE.activeView === "search") content = buildSearchView();
  else if (IDE.activeView === "relations") content = buildRelationsSidebar();
  else if (IDE.activeView === "memory") content = buildMemorySidebar();
  else if (IDE.activeView === "timing") content = buildTimingSidebar();
  else if (IDE.activeView === "models") content = buildModelsSidebar();
  else if (IDE.activeView === "terrain") content = buildTerrainSidebar();
  else if (IDE.activeView === "shorthand") content = buildShorthandSidebar();
  else if (IDE.activeView === "settings") content = buildSettingsSidebar();
  else content = buildExplorerView();
  $("#sidebar-content").replaceChildren(content);
  renderActivityBar();
}

function treeGroup(id, title, defaultIcon, rows, countText = "") {
  const collapsed = IDE.treeCollapsed.has(id);
  const group = h("div", { class: "tree-group" + (collapsed ? " collapsed" : "") });
  const header = h("div", { class: "tree-group-header", onclick: () => { if (IDE.treeCollapsed.has(id)) IDE.treeCollapsed.delete(id); else IDE.treeCollapsed.add(id); renderSidebar(); } },
    icon("chevron", "tree-chevron"), h("span", { text: title }), countText ? h("span", { style: "margin-left:auto;color:#8a8a8a;font-weight:400;font-size:11px", text: countText }) : null);
  group.appendChild(header);
  group.appendChild(h("div", { class: "tree-group-body" }, rows.length ? rows : h("div", { class: "tree-empty", text: "（空）" })));
  return group;
}

function treeRow({ label, iconName, iconCls = "", meta = "", selected = false, title = "", onclick, action = null }) {
  const row = h("div", { class: "tree-row" + (selected ? " selected" : ""), title: title || label, onclick },
    icon(iconName, "file-icon " + iconCls), h("span", { class: "tree-label", text: label }), meta ? h("span", { class: "tree-meta", text: meta }) : null);
  if (action) {
    row.appendChild(h("button", { type: "button", class: "mini-action", title: action.title, onclick: (event) => { event.stopPropagation(); action.onclick(); } }, icon(action.icon)));
  }
  return row;
}

function actorModelOptionList(detail) {
  const models = (detail && detail.models) || {};
  const routing = models.routing || {};
  const providers = models.providers || [];
  const defaultRoute = routing.actor || "primary";
  const labelFor = (route) => {
    const target = route || defaultRoute;
    if (target === "primary" || !target) return `本地 · ${models.primary || "primary"}`;
    if (target === "utility") return "utility（第二本地模型）";
    const provider = providers.find((item) => item.name === target);
    return provider ? `${provider.label} · ${provider.model}` : target;
  };
  const options = [
    { value: "", label: `跟随默认 · ${labelFor(defaultRoute)}` },
    { value: "primary", label: labelFor("primary") },
  ];
  if (models.utility_configured) options.push({ value: "utility", label: "utility（第二本地模型）" });
  for (const provider of providers) options.push({ value: provider.name, label: `${provider.label} · ${provider.model}` });
  return options;
}

async function changeCharacterActorModel(name, select) {
  if (!IDE.pid || !IDE.detail) return;
  const route = select.value;
  const previous = select.dataset.current || "";
  if (route === previous) return;
  select.disabled = true;
  try {
    const result = await api(`/api/projects/${encodeURIComponent(IDE.pid)}/characters/actor-model`, { method: "POST", body: { name, route } });
    IDE.detail = result.detail || IDE.detail;
    if (result.models && IDE.modelsCenter) { IDE.modelsCenter.data = result.models; }
    if (result.library) applyLibrary(result.library);
    renderSidebar();
    if (activeTab()?.kind === "welcome") renderActiveEditor();
    renderStatusbar();
    ensureConsoleSchema(true);
    toast(result.message || `已更新「${name}」的演员模型`, "success");
  } catch (err) {
    select.value = previous;
    select.disabled = false;
    toast("设置演员模型失败：" + err.message, "error");
  }
}

function openCharacterModal() {
  if (!IDE.detail) { toast("请先打开一个项目", "error"); return; }
  const detail = IDE.detail;
  const nameInput = h("input", { type: "text", id: "character-name", maxlength: "24", placeholder: "例如：陆遥", autocomplete: "off" });
  const roleInput = h("input", { type: "text", id: "character-role", maxlength: "120", placeholder: "例如：港务厅气象观测员", autocomplete: "off" });
  const genderInput = h("input", { type: "text", id: "character-gender", maxlength: "20", placeholder: "可选", autocomplete: "off" });
  const ageInput = h("input", { type: "text", id: "character-age", maxlength: "20", placeholder: "可选", autocomplete: "off" });
  const personalityArea = h("textarea", { id: "character-personality", rows: "2", maxlength: "4000", placeholder: "可选：性格、说话方式、秘密…（创建后还可在 characters.json 里补充外貌/恐惧/关系）" });
  const goalInput = h("input", { type: "text", id: "character-goal", maxlength: "4000", placeholder: "可选：目标 / 动机", autocomplete: "off" });
  const voiceInput = h("input", { type: "text", id: "character-voice", maxlength: "4000", placeholder: "可选：说话风格", autocomplete: "off" });
  const actorSelect = h("select", { class: "vsc-select", id: "character-actor-model" });
  for (const option of actorModelOptionList(detail)) actorSelect.appendChild(h("option", { value: option.value, text: option.label }));
  actorSelect.value = "";
  const errorBox = h("div", { class: "form-error hidden", id: "character-error" });
  const submit = h("button", { type: "submit", class: "vsc-btn", text: "创建角色" });
  const form = h("form", { class: "modal-form", id: "character-form" },
    h("div", { class: "meta-preview" }, "创建角色会写入 ", h("b", { text: "characters.json" }), "，并在资源管理器“角色与素材”里生成该角色自己的", h("b", { text: " 演员模型下拉" }), "。留空则跟随默认演员模型；也可以现在挑选，创建后再随时更换。"),
    fieldBlock("角色名 *", nameInput, "1–24 字符，不能与现有角色重名；不要包含 | [ ]", "character-name"),
    fieldBlock("定位 / 身份 *", roleInput, "例：港务厅气象观测员、渡鸦社线人", "character-role"),
    h("div", { class: "form-row" },
      fieldBlock("性别（可选）", genderInput, null, "character-gender"),
      fieldBlock("年龄（可选）", ageInput, null, "character-age")),
    fieldBlock("性格（可选）", personalityArea, null, "character-personality"),
    h("div", { class: "form-row" },
      fieldBlock("目标 / 动机（可选）", goalInput, null, "character-goal"),
      fieldBlock("说话风格（可选）", voiceInput, null, "character-voice")),
    fieldBlock("演员模型", actorSelect, "默认跟随演员默认路由；可选本地模型或已配置的云端接口。创建后仍可在资源管理器角色下方直接更换，下一次生成/该角色入戏时生效。", "character-actor-model"),
    errorBox,
    h("div", { class: "modal-actions" }, modalCancel("取消"), submit));
  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    if (IDE.modalBusy) return;
    errorBox.classList.add("hidden");
    const name = nameInput.value.trim();
    const role = roleInput.value.trim();
    if (!name) { nameInput.focus(); errorBox.textContent = "请填写角色名"; errorBox.classList.remove("hidden"); return; }
    if (!role) { roleInput.focus(); errorBox.textContent = "请填写定位 / 身份"; errorBox.classList.remove("hidden"); return; }
    if ((detail.characters || []).some((item) => item.name === name)) { nameInput.focus(); errorBox.textContent = `角色名已存在：${name}`; errorBox.classList.remove("hidden"); return; }
    IDE.modalBusy = true; submit.disabled = true; submit.textContent = "正在创建…";
    try {
      const result = await api(`/api/projects/${encodeURIComponent(IDE.pid)}/characters`, {
        method: "POST",
        body: { name, role, gender: genderInput.value.trim(), age: ageInput.value.trim(), personality: personalityArea.value.trim(), goal: goalInput.value.trim(), voice: voiceInput.value.trim(), actor_model: actorSelect.value },
      });
      IDE.modalBusy = false; closeModal();
      IDE.detail = result.detail || IDE.detail;
      if (result.models && IDE.modelsCenter) { IDE.modelsCenter.data = result.models; }
      if (result.library) applyLibrary(result.library);
      IDE.shorthand.data = null;
      IDE.activeView = "explorer"; IDE.sidebarVisible = true;
      renderEverything();
      ensureConsoleSchema(true);
      toast(result.message || `已创建角色「${name}」`, "success");
    } catch (err) {
      IDE.modalBusy = false; submit.disabled = false; submit.textContent = "创建角色";
      errorBox.textContent = err.message || "创建角色失败"; errorBox.classList.remove("hidden");
    }
  });
  openModal("CHARACTER // 新建角色", "新建角色 · 随人物创建演员模型", form);
}

function buildExplorerView() {
  const wrap = h("div");
  const detail = IDE.detail;
  if (!detail) { wrap.appendChild(h("div", { class: "tree-empty", text: "没有打开的项目。请在项目库里新建或打开一个项目。" })); return wrap; }
  wrap.appendChild(h("div", { class: "tree-project-banner", title: "打开欢迎页 / 项目总览", onclick: () => { addWelcomeTab(true); renderTabs(); renderActiveEditor(); } },
    h("div", { class: "tp-title", text: `《${detail.title}》` }),
    h("div", { class: "tp-meta", text: `projects/${IDE.pid} · ${detail.rounds.length} 章 · 种子 ${detail.seed}` })));
  const active = activeTab();
  const detailProgress = chapterProgress();
  const chapterRows = (detail.rounds || []).map((record) => {
    const isImported = Boolean(record.imported);
    const label = `第 ${record.number} 章${record.chapter_title ? " · " + record.chapter_title : ""}`;
    const meta = isImported
      ? `导入原稿 · ${chapterCharCount(record)} 字`
      : (detailProgress.target > 0
        ? `${record.event.category} · ${chapterCharCount(record)}/${detailProgress.target} 字${record.number === detailProgress.number && detailProgress.needsFork ? " · 待剧情分叉" : ""}`
        : `${record.event.category} · ${chapterCharCount(record)} 字`);
    return treeRow({
      label, iconName: "book", iconCls: "book",
      meta,
      selected: active && active.id === `chapter:${record.number}`,
      title: isImported ? `导入原稿：${record.imported_from || "外部文本"}` : `${record.event.category}：${record.event.text}`,
      onclick: () => { addChapterTab(record.number, true); renderTabs(); renderActiveEditor(); renderSidebar(); },
    });
  });
  wrap.appendChild(treeGroup("chapters", "小说正文", "book", chapterRows, String(chapterRows.length)));
  const fileNames = ["world.json", "characters.json", "relations.json", "settings.json"];
  const fileRows = fileNames.map((name) => treeRow({
    label: name, iconName: "json", iconCls: "json", selected: active && active.id === `file:${name}`,
    onclick: () => { openFileTab(name, true); },
  }));
  wrap.appendChild(treeGroup("files", "设定文件", "json", fileRows, String(fileRows.length)));
  const actorRouting = ((detail.models || {}).routing || {}).actors || {};
  const actorOptions = actorModelOptionList(detail);
  const roleRows = (detail.characters || []).map((character) => {
    const row = treeRow({
      label: character.name, iconName: "person", iconCls: "person", meta: character.role || "", title: `${character.name} · ${character.role}（点击打开 characters.json 编辑）`,
      onclick: () => { openFileTab("characters.json", true); },
    });
    const select = h("select", { class: "vsc-select cast-model-select", title: `选择「${character.name}」的演员模型（下一次生成生效）`, "aria-label": `演员模型：${character.name}` });
    const current = actorRouting[character.name] || "";
    for (const option of actorOptions) select.appendChild(h("option", { value: option.value, text: option.label }));
    if (current && !actorOptions.some((option) => option.value === current)) select.appendChild(h("option", { value: current, text: `${current}（当前路由）` }));
    select.value = current;
    select.dataset.current = current;
    select.addEventListener("click", (event) => event.stopPropagation());
    select.addEventListener("change", () => changeCharacterActorModel(character.name, select));
    const modelLine = h("div", { class: "cast-model-line", title: "角色演员模型：可在资源管理器直接自行挑选；下一次生成生效" },
      h("span", { class: "cast-model-label", text: "演员模型" }), select);
    modelLine.addEventListener("click", (event) => event.stopPropagation());
    return h("div", { class: "cast-item" }, row, modelLine);
  });
  if (Object.keys(detail.descriptions || {}).length) {
    roleRows.push(treeRow({ label: "characters.md", iconName: "md", iconCls: "md", title: "模型生成的角色描写（只读）", onclick: () => openFileTab("characters.md", true) }));
  }
  wrap.appendChild(treeGroup("cast", "角色与素材", "person", roleRows, String(detail.characters.length)));
  wrap.appendChild(treeGroup("weave", "数据视图", "db", [
    treeRow({ label: "关系图", iconName: "network", iconCls: "person", meta: `${(detail.relations || []).length} 对`, onclick: () => { addSpecialTab("relations", true); renderTabs(); renderActiveEditor(); renderSidebar(); } }),
    treeRow({ label: "长期记忆", iconName: "db", iconCls: "book", meta: `${detail.memory.stats.chunks || 0} 片段`, onclick: () => { addSpecialTab("memory", true); renderTabs(); renderActiveEditor(); renderSidebar(); } }),
    treeRow({ label: "时间花费", iconName: "clock", iconCls: "json", meta: `${(detail.timing_report.rows || []).length} 阶段`, onclick: () => { addSpecialTab("timing", true); renderTabs(); renderActiveEditor(); renderSidebar(); } }),
  ], "3"));
  wrap.appendChild(h("div", { class: "side-hint", style: "padding:10px 14px 16px", text: `提示：点击章节在编辑器中阅读；“创作控制”里可填写导演指示、手动指定骰子并逐 token 观看生成。${detailProgress.target > 0 ? `每章写满 ${detailProgress.target} 字前，生成的新字数只计入当前章（剧情分叉续写），写满后才开启下一章。` : ""}` }));
  return wrap;
}

function buildWriteView() {
  const wrap = h("div", { class: "side-pad" });
  const detail = IDE.detail;
  if (!detail) { wrap.appendChild(h("div", { class: "side-hint", text: "未打开项目。" })); return wrap; }
  const c = IDE.controls;
  const progress = chapterProgress();
  const fork = progress.hasChapter && progress.isLatest && progress.needsFork;
  const next = detail.rounds.length + 1;
  const projectJobs = jobsForProject(IDE.pid);
  const activeJob = projectJobs.find((job) => !job.queued) || null;
  const queuedCount = projectJobs.filter((job) => job.queued).length;
  const generatingNow = Boolean(activeJob);
  const titleText = fork
    ? `第 ${progress.number} 章 · ${generatingNow ? "正在剧情分叉" : (queuedCount ? "已排队续写" : "剧情分叉续写")}`
    : `第 ${next} 章 · ${generatingNow ? "正在生成" : (queuedCount ? "已排队" : "待生成")}`;
  const badgeText = generatingNow ? "生成中" : (queuedCount ? `排队 ${queuedCount}` : (fork ? `未满 ${progress.chars}/${progress.target} 字` : "就绪"));
  wrap.appendChild(h("div", { class: "side-title-row" }, h("span", { style: "color:#e7e7e7;font-size:13px;font-weight:600", text: titleText }), h("span", { class: "lib-status" + (fork ? " running" : ""), text: badgeText })));
  if (fork) {
    wrap.appendChild(h("div", { class: "fork-banner", id: "side-fork-banner" },
      h("div", { class: "fork-banner-head" }, h("span", { text: "剧情分叉待续 · 新字数只计入本章" }), h("b", { text: `${progress.chars}/${progress.target} 字` })),
      chapterProgressBar(progress),
      h("p", { class: "fork-banner-text", text: `第 ${progress.number} 章尚未写满 ${progress.target} 字，还差约 ${progress.remaining} 字${progress.forks ? `，已剧情分叉 ${progress.forks} 次` : ""}。现在生成会在本章内进行“剧情分叉续写”：新生成的字数继续计入第 ${progress.number} 章，不会开启或计入第 ${next} 章；本章写满 ${progress.target} 字后才开启下一章。` })));
  } else if (progress.hasChapter) {
    wrap.appendChild(h("p", { class: "side-hint", style: "margin:0 0 8px", text: `第 ${progress.number} 章已写满 ${progress.chars}/${progress.target} 字（剧情分叉 ${progress.forks} 次）。下一次生成开启第 ${next} 章；第 ${next} 章在未满 ${progress.target} 字前，新的生成会先作为剧情分叉续入第 ${next} 章。` }));
  } else {
    wrap.appendChild(h("p", { class: "side-hint", style: "margin:0 0 8px", text: `尚未开篇。下一次生成第 1 章；每章写满 ${progress.target} 字前，新的生成都会作为剧情分叉续入当前章，新字数只计入当前章，写满后才开启下一章。` }));
  }
  if (latestAppearanceOrder()) {
    wrap.appendChild(h("div", { class: "side-section appearance-order-section" },
      h("div", { class: "side-title-row", style: "margin-bottom:4px" },
        h("label", { class: "side-label", style: "margin:0", text: "人物出场顺序表" }),
        h("span", { class: "side-hint", style: "margin:0", text: "导演负责选角与顺序" })),
      appearanceTableElement([latestAppearanceOrder()])));
  }
  const note = h("textarea", { class: "vsc-textarea", id: "side-note", rows: "3", placeholder: "导演指示（可选），可直接用速记：@S 开始怀疑 @B，但不要立刻撕破脸。", value: c.note });
  note.value = c.note;
  note.addEventListener("input", () => { c.note = note.value; });
  wrap.appendChild(h("div", { class: "side-section" }, h("label", { class: "side-label", text: "导演指示" }), note,
    h("p", { class: "side-hint", style: "margin:4px 0 0", text: "速记：@角色代号 会在发送前自动展开为全名；代号、关系码与地形锚点见“人物速记”页。模型提示也使用紧凑关系速记（P同行/H敌对/C冷淡疏远，T信任/D伤害/R救助）。" })));
  const manualHint = () => {
    if (c.manual) {
      return fork
        ? "已启用手动骰子：当前为本章剧情分叉，仅“剧情分支”可指定；事件类别、事件卡与结局骰已在开章时固定，不能更改。"
        : "已启用手动骰子：仅覆盖选中的点数，其余仍自动掷出；记录会标记“手动”。";
    }
    return fork
      ? "关闭时全部自动掷出。当前为本章剧情分叉：沿用本章事件、结局与出镜角色，打开后仅可手动指定“剧情分支”点数。"
      : "关闭时全部自动掷出。打开后可指定类别、事件卡、结局骰与分支点数。";
  };
  const toggle = h("input", { type: "checkbox", id: "side-manual-dice", checked: c.manual });
  toggle.addEventListener("change", () => { c.manual = toggle.checked; const grid = $("#side-dice-grid"); if (grid) grid.classList.toggle("disabled", !c.manual); const hint = $("#side-dice-hint"); if (hint) hint.textContent = manualHint(); });
  wrap.appendChild(h("label", { class: "switch-row", for: "side-manual-dice" }, toggle, "手动指定骰子点数"));
  const dice = detail.dice;
  const category = h("select", { class: "vsc-select", id: "side-die-category" }, h("option", { value: "", text: "自动" }), ...dice.categories.map((item, i) => h("option", { value: String(i + 1), text: `${i + 1}. ${item.name}` })));
  category.disabled = fork; category.title = fork ? "本章事件类别已固定（剧情分叉沿用开章时抽到的事件）" : "";
  category.value = c.category; category.addEventListener("change", () => { c.category = category.value; });
  const maxCards = Math.max(1, ...dice.categories.map((item) => item.count));
  const card = h("select", { class: "vsc-select", id: "side-die-card" }, h("option", { value: "", text: "自动" }), ...Array.from({ length: maxCards }, (_, i) => h("option", { value: String(i + 1), text: `第 ${i + 1} 张` })));
  card.disabled = fork; card.title = fork ? "本章事件卡已固定，剧情分叉不会再抽新事件" : "";
  card.value = c.card; card.addEventListener("change", () => { c.card = card.value; });
  const outcome = h("select", { class: "vsc-select", id: "side-die-outcome" }, h("option", { value: "", text: "自动" }), ...Array.from({ length: 6 }, (_, i) => { const face = i + 1; const match = dice.outcomes.find((item) => face >= item.min && face <= item.max); return h("option", { value: String(face), text: `${face} → ${match ? match.name : ""}` }); }));
  outcome.disabled = fork; outcome.title = fork ? "本章结局骰已固定，剧情分叉会延续同一结局后果" : "";
  outcome.value = c.outcome; outcome.addEventListener("change", () => { c.outcome = outcome.value; });
  const branch = h("select", { class: "vsc-select", id: "side-die-branch" }, h("option", { value: "", text: "自动" }), ...Array.from({ length: dice.options_count }, (_, i) => h("option", { value: String(i + 1), text: `分支 ${i + 1}` })));
  branch.value = c.branch; branch.addEventListener("change", () => { c.branch = branch.value; });
  wrap.appendChild(h("div", { class: "side-section", style: "margin-top:9px" },
    h("div", { class: "side-dice-grid" + (c.manual ? "" : " disabled"), id: "side-dice-grid" },
      h("label", {}, `事件类别${fork ? "（本章已定）" : ""}`, category), h("label", {}, `事件卡${fork ? "（本章已定）" : ""}`, card), h("label", {}, `结局骰 d6${fork ? "（本章已定）" : ""}`, outcome), h("label", {}, fork ? "剧情分支 · 分叉走向" : "剧情分支", branch)),
    h("p", { class: "side-hint", id: "side-dice-hint", text: manualHint() })));
  const relSection = h("div", { class: "side-section relation-manual-section" });
  relSection.appendChild(h("div", { class: "side-title-row", style: "margin-bottom:5px" },
    h("label", { class: "side-label", style: "margin:0", text: "手动关系变化（辅助生成）" }),
    h("button", { type: "button", class: "mini-btn", title: "以矩阵方式批量导入关系变化", onclick: () => openRelationMatrixModal() }, icon("grid"), "矩阵导入…")));
  const relGrid = h("div", { class: "relation-manual-grid" });
  relGrid.appendChild(h("div", { class: "relation-manual-head" }, h("span", { text: "关系对" }), h("span", { text: "信任" }), h("span", { text: "好感" }), h("span", { text: "张力" })));
  for (const row of detail.relations || []) {
    const key = `${row.a}|${row.b}`;
    const current = (c.relationDeltas || {})[key] || {};
    const rowEl = h("div", { class: "relation-manual-row" });
    rowEl.appendChild(h("span", { class: "rel-pair-label", title: `${row.a} ↔ ${row.b}｜当前 信任${row.trust} 好感${row.affinity} 张力${row.tension}`, text: `${row.a}↔${row.b}` }));
    for (const [dim, label] of [["trust", "信任"], ["affinity", "好感"], ["tension", "张力"]]) {
      const input = h("input", { type: "number", class: "vsc-input rel-delta-input", min: "-100", max: "100", step: "1", placeholder: "0", value: current[dim] ?? "", title: `${row.a} ↔ ${row.b} · ${label}变化量（-100 到 100）`, "aria-label": `${row.a}${row.b}${label}变化量` });
      input.addEventListener("input", () => {
        const map = { ...((c.relationDeltas || {})[key] || {}) };
        map[dim] = input.value;
        c.relationDeltas = { ...(c.relationDeltas || {}), [key]: map };
      });
      rowEl.appendChild(input);
    }
    relGrid.appendChild(rowEl);
  }
  relSection.appendChild(relGrid);
  relSection.appendChild(h("p", { class: "side-hint", text: "填的是本次生成希望发生的变化量（正=增加，负=减少；留空或 0=不指定）。它们会写入导演、角色与旁白提示词，要求通过具体互动自然体现；完成后系统按变化量强制写入关系记录（与模型评估叠加，标记 source=manual）。生成成功后本表清空，只作用于一次生成；可用“矩阵导入…”批量粘贴。" }));
  wrap.appendChild(relSection);
  if (queuedCount) {
    wrap.appendChild(h("p", { class: "side-hint", id: "side-queue-hint", style: "margin:4px 0 7px", text: `已排队 ${queuedCount} 次：当前任务完成后自动开始。期间仍可编辑正文/设定、使用速记/地形/模型中心或打开其他作品。` }));
  } else if (generatingNow) {
    wrap.appendChild(h("p", { class: "side-hint", id: "side-queue-hint", style: "margin:4px 0 7px", text: "生成中：可同时编辑正文/设定、使用速记/地形/模型中心、打开其他作品，或再排队一次；本轮提交时会自动合并这些修改。" }));
  }
  const genLabel = queuedCount
    ? `已排队 ${queuedCount} 次 · 等待开始`
    : (generatingNow
      ? (fork ? "排队下一次剧情分叉" : "排队下一轮生成")
      : (fork ? `生成剧情分叉 · 续入第 ${progress.number} 章` : `生成下一章（第 ${next} 章）`));
  const genBtn = h("button", { type: "button", class: "vsc-btn full" + (fork ? " fork-primary" : ""), id: "side-generate-btn", disabled: queuedCount >= 1, title: generatingNow && !queuedCount ? "当前任务完成后自动开始下一轮；最多可排队 1 次" : "", onclick: () => triggerGenerate() }, icon("play"), genLabel);
  wrap.appendChild(genBtn);
  wrap.appendChild(h("div", { class: "progress-line", id: "side-progress", text: generatingNow ? (IDE.lastProgress || "正在生成…") : (queuedCount ? "排队中：当前任务完成后自动开始…" : "") }));
  const quick = h("div", { style: "display:flex;gap:6px;margin-top:10px" },
    h("button", { type: "button", class: "vsc-btn small secondary", style: "flex:1", onclick: () => exportNovel("md") }, icon("export"), "导出 MD"),
    h("button", { type: "button", class: "vsc-btn small secondary", style: "flex:1", onclick: () => exportNovel("txt") }, icon("export"), "导出 TXT"),
    h("button", { type: "button", class: "vsc-btn small secondary", style: "flex:1", onclick: () => openImportModal({ mode: "append" }) }, icon("export"), "导入文本"));
  wrap.appendChild(quick);
  if (IDE.lastProgress && !generatingNow && !queuedCount) wrap.appendChild(h("p", { class: "side-hint", text: "上次进度：" + IDE.lastProgress }));
  wrap.appendChild(h("div", { class: "side-sep" }));
  wrap.appendChild(h("p", { class: "side-hint", text: fork
    ? `当前是第 ${progress.number} 章的剧情分叉续写：导演设计新的分叉走向，角色与旁白接着本章结尾继续写；完成后新字数继续计入第 ${progress.number} 章，写满 ${progress.target} 字后才开启第 ${next} 章。生成在后台线程中进行，可在底部“流式现场”逐 token 观看。`
    : "生成在后台线程中进行；可以切换到其他编辑器或侧栏，输出会持续在底部“流式现场”逐 token 显示。完成后最新章节会自动打开。每章未满目标字数时，下一次生成为本章内的剧情分叉续写。" }));
  return wrap;
}

function buildLibraryView() {
  const wrap = h("div");
  if (!IDE.library) { wrap.appendChild(h("div", { class: "side-hint", style: "padding:12px", text: "正在读取项目库…" })); return wrap; }
  const search = h("input", { type: "text", class: "vsc-input", id: "lib-search-input", placeholder: "搜索项目标题、简介、标签…", value: IDE.libQuery });
  search.addEventListener("input", () => { IDE.libQuery = search.value; applyFilter(); });
  wrap.appendChild(h("div", { class: "sidebar-search-box" }, search));
  const filters = h("div", { class: "lib-filter-row" });
  const filterDefs = [["all", "全部"], ["writing", "连载中"], ["empty", "待开篇"], ["favorite", "收藏"], ["archived", "归档"]];
  const listBox = h("div", { id: "lib-sidebar-list" });
  function applyFilter() {
    const active = IDE.library.projects || [];
    const archived = IDE.library.archived || [];
    const counts = { all: active.length, writing: active.filter((x) => x.rounds > 0).length, empty: active.filter((x) => x.rounds === 0).length, favorite: active.filter((x) => x.favorite).length, archived: archived.length };
    $$(".filter-chip", filters).forEach((chip) => { chip.classList.toggle("active", chip.dataset.filter === IDE.libFilter); const count = $("span", chip); if (count) count.textContent = counts[chip.dataset.filter]; });
    const query = (IDE.libQuery || "").trim().toLowerCase();
    let items = IDE.libFilter === "archived" ? archived.map((x) => ({ ...x, archived: true })) : active.filter((x) => IDE.libFilter === "all" || (IDE.libFilter === "writing" && x.rounds > 0) || (IDE.libFilter === "empty" && x.rounds === 0) || (IDE.libFilter === "favorite" && x.favorite));
    if (query) {
      const tokens = query.split(/\s+/).filter(Boolean);
      items = items.filter((item) => {
        const haystack = [item.title, item.premise, item.id, item.original_id, ...(item.tags || []), ...(item.character_names || [])].filter(Boolean).join(" ").toLowerCase();
        return tokens.every((token) => haystack.includes(token));
      });
    }
    items.sort((a, b) => new Date(b.updated_at || b.archived_at || 0).getTime() - new Date(a.updated_at || a.archived_at || 0).getTime());
    listBox.replaceChildren();
    if (!items.length) { listBox.appendChild(h("div", { class: "side-hint", style: "padding:10px 14px", text: IDE.libFilter === "archived" ? "归档区是空的。归档后的项目会出现在这里，可随时恢复。" : "没有符合条件的项目。" })); return; }
    for (const item of items) listBox.appendChild(buildLibrarySidebarItem(item, Boolean(item.archived)));
  }
  for (const [key, label] of filterDefs) {
    const chip = h("button", { type: "button", class: "filter-chip", dataset: { filter: key }, onclick: () => { IDE.libFilter = key; applyFilter(); } }, label, h("span", { style: "margin-left:3px;opacity:.7", text: "" }));
    filters.appendChild(chip);
  }
  wrap.appendChild(filters);
  wrap.appendChild(listBox);
  IDE._applyLibraryFilter = applyFilter;
  applyFilter();
  return wrap;
}

function buildLibrarySidebarItem(item, archived) {
  const status = archived ? "已归档" : (item.running ? "生成中" : (item.rounds > 0 ? "连载中" : "待开篇"));
  const statusCls = archived ? "empty" : (item.running ? "running" : (item.rounds > 0 ? "" : "empty"));
  const top = h("div", { class: "lib-item-top" },
    h("span", { class: "lib-item-title", text: `《${item.title}》`, title: `打开《${item.title}》`, onclick: () => (archived ? null : openProjectFromSidebar(item.id)) }),
    archived ? null : h("button", { type: "button", class: "icon-btn star-btn" + (item.favorite ? " active" : ""), title: item.favorite ? "取消收藏" : "收藏", "aria-label": "收藏", onclick: () => toggleFavorite(item) }, icon("star")),
    h("span", { class: "lib-status " + statusCls, text: status }));
  const meta = archived ? `原项目 ${item.original_id} · ${item.rounds} 章 · 归档于 ${formatRelative(item.archived_at)}` : `${item.rounds} 章 · ${formatCompact(item.words)} 字 · ${item.memory_chunks || 0} 记忆 · 更新于 ${formatRelative(item.updated_at)}`;
  const tags = (item.tags || []).length ? h("div", { class: "lib-item-tags" }, (item.tags || []).map((tag) => h("span", { class: "lib-tag", text: "#" + tag }))) : null;
  const actions = h("div", { class: "lib-item-actions" });
  if (archived) {
    actions.appendChild(h("button", { type: "button", class: "mini-btn", onclick: () => openRestoreModal(item) }, icon("restore"), "恢复"));
    actions.appendChild(h("button", { type: "button", class: "mini-btn danger", onclick: () => openDeleteModal(item, true), title: "从归档中永久删除" }, icon("trash"), "永久删除"));
  } else {
    actions.appendChild(h("button", { type: "button", class: "mini-btn", onclick: () => openProjectFromSidebar(item.id) }, icon("folder"), "打开"));
    actions.appendChild(h("button", { type: "button", class: "mini-btn", onclick: () => openCloneModal(item) }, icon("clone"), "克隆"));
    actions.appendChild(h("button", { type: "button", class: "mini-btn", onclick: () => openRenameModal(item) }, icon("edit"), "重命名"));
    actions.appendChild(h("button", { type: "button", class: "mini-btn", onclick: () => openArchiveModal(item) }, icon("archive"), "归档"));
    actions.appendChild(h("button", { type: "button", class: "mini-btn", onclick: () => openTagsModal(item) }, icon("tag"), "标签"));
    actions.appendChild(h("button", { type: "button", class: "mini-btn danger", onclick: () => openDeleteModal(item, false), title: "永久删除项目文件夹" }, icon("trash"), "删除"));
  }
  return h("div", { class: "lib-item" + (item.id === IDE.pid && !archived ? " current" : ""), dataset: { project: item.id } }, top, h("div", { class: "lib-item-meta", text: meta }), tags, actions);
}

function buildSearchView() {
  const wrap = h("div");
  const box = h("div", { class: "sidebar-search-box" });
  const input = h("input", { type: "text", class: "vsc-input", id: "search-input", placeholder: "在当前项目中搜索…", value: IDE.searchQuery, autocomplete: "off" });
  const resultsBox = h("div", { class: "search-results" });
  function runSearch() {
    resultsBox.replaceChildren();
    const query = (IDE.searchQuery || "").trim();
    if (!query) { resultsBox.appendChild(h("div", { class: "side-hint", style: "padding:8px 6px", text: "输入关键词搜索当前项目的章节正文、世界观与角色设定。例如：钟楼、怀表、秘密。" })); return; }
    if (!IDE.detail) { resultsBox.appendChild(h("div", { class: "side-hint", style: "padding:8px 6px", text: "未打开项目。" })); return; }
    const lower = query.toLowerCase();
    const found = [];
    for (const record of IDE.detail.rounds || []) {
      const paragraphs = String(record.prose || "").split(/\n+/).map((p) => p.trim()).filter(Boolean);
      paragraphs.forEach((text, index) => { if (text.toLowerCase().includes(lower)) found.push({ icon: "book", file: `第 ${record.number} 章`, line: `段落 ${index + 1}`, text, onOpen: () => addChapterTab(record.number, true) }); });
    }
    for (const character of IDE.detail.characters || []) {
      const fields = [["身份", character.role], ["外貌", character.appearance], ["性格", character.personality], ["说话方式", character.voice], ["目标", character.goal], ["恐惧", character.fear], ["秘密", character.secret], ["关系", character.relationships]];
      for (const [label, value] of fields) if (value && String(value).toLowerCase().includes(lower)) found.push({ icon: "json", file: "characters.json", line: `${character.name} · ${label}`, text: `${character.name} · ${label}：${value}`, onOpen: () => openFileTab("characters.json", true) });
    }
    const world = IDE.detail.world || {};
    const worldFields = [["标题", world.title], ["简介", world.premise], ["时代", world.era], ["世界与舞台", world.setting], ["基调", world.tone], ["开场", world.opening], ["地点", (world.locations || []).join("；")], ["势力", (world.factions || []).join("；")], ["规则", (world.rules || []).join("；")]];
    for (const [label, value] of worldFields) if (value && String(value).toLowerCase().includes(lower)) found.push({ icon: "json", file: "world.json", line: label, text: `${label}：${value}`, onOpen: () => openFileTab("world.json", true) });
    resultsBox.appendChild(h("div", { class: "search-summary", text: `${found.length} 个结果 · 当前项目《${IDE.detail.title}》` }));
    if (!found.length) { resultsBox.appendChild(h("div", { class: "side-hint", style: "padding:8px 6px", text: "没有匹配内容。可尝试更短的关键词。" })); return; }
    for (const hit of found.slice(0, 60)) {
      const snippet = h("div", { class: "search-result-snippet" });
      const text = hit.text.length > 150 ? `${hit.text.slice(0, 75)}…${hit.text.slice(-70)}` : hit.text;
      const idx = text.toLowerCase().indexOf(lower);
      if (idx >= 0) {
        if (idx > 0) snippet.appendChild(document.createTextNode(text.slice(0, idx)));
        snippet.appendChild(h("mark", { text: text.slice(idx, idx + query.length) }));
        if (idx + query.length < text.length) snippet.appendChild(document.createTextNode(text.slice(idx + query.length)));
      } else snippet.textContent = text;
      resultsBox.appendChild(h("div", { class: "search-result", onclick: () => { hit.onOpen(); renderTabs(); renderActiveEditor(); } },
        h("div", { class: "search-result-file" }, icon(hit.icon), h("span", { text: hit.file }), h("span", { class: "search-result-line", text: hit.line })), snippet));
    }
  }
  input.addEventListener("input", () => { IDE.searchQuery = input.value; runSearch(); });
  box.appendChild(input);
  wrap.appendChild(box);
  wrap.appendChild(resultsBox);
  runSearch();
  return wrap;
}

function buildRelationsSidebar() {
  const wrap = h("div", { class: "side-pad" });
  if (!IDE.detail) { wrap.appendChild(h("div", { class: "side-hint", text: "未打开项目。" })); return wrap; }
  const detail = IDE.detail;
  const history = detail.relation_history || [];
  wrap.appendChild(h("div", { class: "side-stat-grid" },
    h("div", { class: "side-stat" }, h("div", { class: "sv", text: String((detail.relations || []).length) }), h("div", { class: "sl", text: "人物关系对" })),
    h("div", { class: "side-stat" }, h("div", { class: "sv", text: String(history.length) }), h("div", { class: "sl", text: "累计变化记录" }))));
  wrap.appendChild(h("button", { type: "button", class: "vsc-btn full", onclick: () => { addSpecialTab("relations", true); renderTabs(); renderActiveEditor(); } }, icon("network"), "在编辑器中打开关系图"));
  wrap.appendChild(h("div", { class: "side-sep" }));
  wrap.appendChild(h("div", { class: "side-label", text: "三个维度" }));
  for (const key of ["trust", "affinity", "tension"]) wrap.appendChild(h("div", { class: "legend-row" }, h("span", { class: "legend-dot", style: `background:${DIM_META[key].color}` }), DIM_META[key].label));
  wrap.appendChild(h("p", { class: "side-hint", text: "数值范围 −100 到 100；线条越粗、越亮表示绝对值越大。每章生成后自动评估互动并写入关系变化记录；失败时退回确定性规则。" }));
  wrap.appendChild(h("div", { class: "side-sep" }));
  wrap.appendChild(h("div", { class: "side-label", text: "当前关系（按张力排序）" }));
  const rows = (detail.relations || []).slice().sort((a, b) => Math.abs(b.tension) - Math.abs(a.tension));
  for (const row of rows) wrap.appendChild(h("div", { class: "side-pair-row" }, h("span", { text: `${row.a} ↔ ${row.b}` }), h("b", { text: `信${row.trust} 亲${row.affinity} 张${row.tension}` })));
  return wrap;
}

function buildMemorySidebar() {
  const wrap = h("div", { class: "side-pad" });
  if (!IDE.detail) { wrap.appendChild(h("div", { class: "side-hint", text: "未打开项目。" })); return wrap; }
  const detail = IDE.detail;
  const stats = detail.memory.stats || {};
  wrap.appendChild(h("div", { class: "side-stat-grid" },
    h("div", { class: "side-stat" }, h("div", { class: "sv", text: String(stats.chunks || 0) }), h("div", { class: "sl", text: "向量片段" })),
    h("div", { class: "side-stat" }, h("div", { class: "sv", text: String((stats.chapters || []).length) }), h("div", { class: "sl", text: "已索引章节" })),
    h("div", { class: "side-stat" }, h("div", { class: "sv", text: String(stats.scene_chunks || 0) }), h("div", { class: "sl", text: "正文场景" })),
    h("div", { class: "side-stat" }, h("div", { class: "sv", text: String(stats.inner_chunks || 0) }), h("div", { class: "sl", text: "角色表演/心声" }))));
  wrap.appendChild(h("button", { type: "button", class: "vsc-btn full", onclick: () => { addSpecialTab("memory", true); renderTabs(); renderActiveEditor(); } }, icon("db"), "打开长期记忆与语义检索"));
  wrap.appendChild(h("div", { style: "height:6px" }));
  wrap.appendChild(h("button", { type: "button", class: "vsc-btn full secondary", onclick: () => indexMemoryFromIDE() }, icon("refresh"), "给旧章节补建索引"));
  wrap.appendChild(h("div", { class: "side-sep" }));
  wrap.appendChild(h("p", { class: "side-hint", text: "新章节生成完成后会自动切块并用 bge-m3 嵌入写入 memory_vectors.json，无需手动操作。角色入戏前只检索自己见证过的旧事，注入提示词作为长期记忆。" }));
  wrap.appendChild(h("p", { class: "side-hint", text: `模型：${stats.models?.join(", ") || detail.memory.model || "bge-m3"} · 维度：${stats.dim || "—"}。` }));
  return wrap;
}

function buildTimingSidebar() {
  const wrap = h("div", { class: "side-pad" });
  if (!IDE.detail) { wrap.appendChild(h("div", { class: "side-hint", text: "未打开项目。" })); return wrap; }
  const report = IDE.detail.timing_report || { rows: [] };
  wrap.appendChild(h("button", { type: "button", class: "vsc-btn full", onclick: () => { addSpecialTab("timing", true); renderTabs(); renderActiveEditor(); } }, icon("clock"), "在编辑器中打开时间花费"));
  wrap.appendChild(h("div", { class: "side-sep" }));
  const rows = report.rows || [];
  if (!rows.length) wrap.appendChild(h("p", { class: "side-hint", text: "暂无耗时记录。" }));
  const max = Math.max(1, ...rows.map((row) => row.wall_ms));
  for (const row of rows) {
    wrap.appendChild(h("div", { class: "side-bar-row" }, h("span", { style: "width:84px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap", text: row.label }), h("div", { class: "side-bar-track" }, h("div", { class: "side-bar-fill", style: `width:${Math.max(2, Math.round(100 * row.wall_ms / max))}%` })), h("span", { style: "width:48px;text-align:right;font-family:var(--mono);font-size:11px", text: `${(row.wall_ms / 1000).toFixed(1)}s` })));
  }
  wrap.appendChild(h("p", { class: "side-hint", text: "时间主要花在提示词预填（prefill）与输出生成，向量嵌入相对可忽略。完整表格包括 tokens、服务端 prompt_ms / predicted_ms 与每章实际墙钟耗时。" }));
  return wrap;
}

function buildSettingsSidebar() {
  const wrap = h("div");
  if (!IDE.detail) { wrap.appendChild(h("div", { class: "side-hint", style: "padding:12px", text: "未打开项目。" })); return wrap; }
  const active = activeTab();
  const rows = [];
  const add = (name, iconName, iconCls, title) => rows.push(treeRow({ label: name, iconName, iconCls, selected: active && active.id === `file:${name}`, title, onclick: () => openFileTab(name, true) }));
  add("world.json", "json", "json", "世界观、文风、事件牌堆与结局骰（可编辑）");
  add("characters.json", "json", "json", "角色卡：外貌、性格、秘密、关系与聚光权重（可编辑）");
  add("relations.json", "json", "json", "初始人物关系数值（可编辑，保存后立即更新关系图）");
  add("settings.json", "json", "json", "模型、自动启动、生成长度、记忆与功能开关（可编辑）");
  add("characters.md", "md", "md", "模型生成的角色描写（只读）");
  add("novel.md", "md", "md", "自动导出的 Markdown 正文（只读）");
  wrap.appendChild(treeGroup("settings-files", "项目文件", "json", rows, "6"));
  wrap.appendChild(h("div", { class: "side-hint", style: "padding:10px 14px", text: "在编辑器中修改后按 Ctrl+S 保存。保存前后端会完整校验 JSON、角色引用、事件牌堆、关系数值与设置；校验失败不会覆盖原文件。" }));
  return wrap;
}

/* ================================================================ 模型中心：云端 API / 角色分工 / 小模型下载 */
function providerNameLabel(name) {
  const data = IDE.modelsCenter.data;
  if (name === "auto") return "独立审查 · 自动选不同模型";
  if (name === "primary" || !name) return `本地 · ${(data && data.primary && data.primary.model) || "primary"}`;
  if (name === "utility") return "utility（第二本地模型）";
  const provider = data && (data.providers || []).find((item) => item.name === name);
  return provider ? `${provider.label}（${provider.model}）` : name;
}

function routeSelectOptions(selected, includeFollow = false, allowAuto = false) {
  const data = IDE.modelsCenter.data || {};
  const options = [];
  if (includeFollow) options.push({ value: "", label: `跟随演员默认（${providerNameLabel((data.routing || {}).actor || "primary")}）` });
  if (allowAuto) options.push({ value: "auto", label: providerNameLabel("auto") });
  options.push({ value: "primary", label: providerNameLabel("primary") });
  if (data.utility_configured) options.push({ value: "utility", label: "utility（第二本地模型）" });
  for (const provider of data.providers || []) options.push({ value: provider.name, label: `${provider.label} · ${provider.model}` });
  const select = h("select", { class: "vsc-select model-route-select" });
  for (const option of options) select.appendChild(h("option", { value: option.value, text: option.label }));
  select.value = selected || (allowAuto ? "auto" : includeFollow ? "" : "primary");
  if (select.value !== (selected || "")) select.value = allowAuto ? "auto" : includeFollow ? "" : "primary";
  return select;
}

/* ------ on-demand local llama.cpp runtime (desktop starts without loading models) ------ */
function runtimeModelState(rt) {
  if (!rt) return { text: "读取中…", cls: "" };
  const llm = rt.llm || {};
  if (llm.starting || rt.starting) return { text: "启动中…", cls: "working" };
  if (llm.ready) return llm.injected ? { text: "测试客户端", cls: "ok" } : (llm.managed ? { text: "已就绪（按需启动）", cls: "ok" } : { text: "外部运行中", cls: "ok" });
  if (llm.configured) return { text: "未启动（按需加载）", cls: "warn" };
  return { text: "未启用本地模型", cls: "warn" };
}

function buildRuntimeModelsCard() {
  const rt = IDE.runtimeModels.data;
  const card = h("div", { class: "vsc-card model-runtime-card", id: "models-runtime-card" });
  card.appendChild(h("div", { class: "model-section-head" },
    h("h4", { text: "本地模型运行状态（按需启动）" }),
    h("span", { class: "side-hint", text: "应用启动时不加载 llama.cpp / bge-m3；首次生成、模型检查或点“启动本地模型”时才加载" })));
  if (!rt) {
    card.appendChild(h("div", { class: "empty-note", text: IDE.runtimeModels.error || "正在读取本地模型运行状态…" }));
    return card;
  }
  const llm = rt.llm || {};
  const emb = rt.embedding || {};
  const st = runtimeModelState(rt);
  const actions = h("div", { class: "runtime-actions" });
  if (rt.starting || llm.starting) {
    actions.appendChild(h("button", { type: "button", class: "vsc-btn small", disabled: true, text: "正在启动本地模型…" }));
  } else if (llm.ready && llm.managed) {
    actions.appendChild(h("button", { type: "button", class: "vsc-btn small secondary", disabled: Boolean(rt.busy_generating), title: rt.busy_generating ? "正在生成章节，等本轮完成后才能停止本地模型" : "停止由本应用启动的本地 llama.cpp 服务，释放内存", onclick: () => stopLocalModels() }, icon("close"), "停止本地模型"));
  } else if (!llm.ready && llm.configured) {
    actions.appendChild(h("button", { type: "button", class: "vsc-btn small", onclick: () => startLocalModels() }, icon("play"), "启动本地模型"));
  }
  actions.appendChild(h("button", { type: "button", class: "vsc-btn small secondary", onclick: () => ensureRuntimeModels(true) }, icon("refresh"), "刷新状态"));
  const progress = (rt.progress || []).slice(-2).map((item) => item.text).filter(Boolean);
  card.appendChild(h("div", { class: "runtime-row" },
    h("div", { class: "runtime-main" },
      h("div", { class: "runtime-title" }, h("b", { text: "本地生成模型" }), h("span", { class: "model-badge " + st.cls, text: st.text }), h("span", { class: "runtime-meta", text: llm.model || "—" })),
      h("div", { class: "provider-meta", text: `${llm.base_url || "未配置接口"}${llm.pid ? " · PID " + llm.pid : ""}${llm.configured ? " · 自动启动已启用" : ""}` })),
    actions));
  if (llm.error) card.appendChild(h("div", { class: "provider-test error", text: llm.error }));
  card.appendChild(h("div", { class: "runtime-sub" },
    h("span", { text: `向量 / 记忆模型：${emb.starting ? "启动中…" : emb.ready ? "已就绪" : emb.enabled ? (emb.configured ? "未启动（随首次生成按需加载）" : "未启用自动启动") : "已禁用"}` }),
    emb.model ? h("span", { class: "runtime-meta", text: emb.model }) : null,
    emb.managed ? h("span", { class: "runtime-meta", text: "由本应用管理" }) : null));
  if (emb.error) card.appendChild(h("div", { class: "provider-test error", text: "向量模型：" + emb.error }));
  if (progress.length) card.appendChild(h("div", { class: "runtime-log", text: progress.join(" · ") }));
  if (!llm.ready && !llm.configured && !llm.injected) {
    card.appendChild(h("p", { class: "side-hint", text: "当前项目未启用本地模型自动启动（llm.auto_start=false），或使用云端/外部路由；生成时不会启动本地 llama.cpp。" }));
  } else if (llm.ready && !llm.managed && !llm.injected) {
    card.appendChild(h("p", { class: "side-hint", text: "端口上已有外部启动的 llama-server；本应用不会停止它。" }));
  }
  return card;
}

function updateRuntimeModelViews() {
  renderStatusbar();
  if (activeTab()?.kind === "models") {
    const host = document.querySelector("#models-runtime-host");
    if (host) host.replaceChildren(buildRuntimeModelsCard());
  }
  if (IDE.activeView === "models") renderSidebar();
}

async function ensureRuntimeModels(force = false) {
  if (!IDE.pid) return;
  if (IDE.runtimeModels.loading) return;
  if (IDE.runtimeModels.data && !force && !IDE.runtimeModels.error) { scheduleRuntimePoll(); return; }
  IDE.runtimeModels.loading = true;
  try {
    const data = await api(`/api/runtime/models?pid=${encodeURIComponent(IDE.pid)}`);
    IDE.runtimeModels.data = data;
    IDE.runtimeModels.error = "";
  } catch (err) {
    IDE.runtimeModels.error = err.message;
  }
  IDE.runtimeModels.loading = false;
  updateRuntimeModelViews();
  scheduleRuntimePoll();
}

function scheduleRuntimePoll() {
  if (IDE.runtimeModels.poll) clearTimeout(IDE.runtimeModels.poll);
  IDE.runtimeModels.poll = null;
  const data = IDE.runtimeModels.data;
  if (!data || !data.starting || !IDE.pid) return;
  IDE.runtimeModels.poll = setTimeout(() => { ensureRuntimeModels(true); }, 700);
}

async function startLocalModels() {
  if (!IDE.pid) return;
  try {
    const data = await api("/api/runtime/models/start", { method: "POST", body: { pid: IDE.pid, target: "all" } });
    IDE.runtimeModels.data = data;
    IDE.runtimeModels.error = "";
    toast(data.starting ? "正在按需启动本地模型（llama.cpp / bge-m3）…" : "本地模型已就绪", "success");
    updateRuntimeModelViews();
    scheduleRuntimePoll();
  } catch (err) {
    toast("启动本地模型失败：" + err.message, "error");
    await ensureRuntimeModels(true);
  }
}

async function stopLocalModels() {
  if (!IDE.pid) return;
  if (IDE.generating) { toast("正在生成章节，等本轮完成后才能停止本地模型", "error"); return; }
  try {
    const data = await api("/api/runtime/models/stop", { method: "POST", body: { pid: IDE.pid, target: "all" } });
    IDE.runtimeModels.data = data;
    IDE.runtimeModels.error = "";
    toast("已停止本地模型；下次生成或点击“启动本地模型”时重新按需加载", "success");
    updateRuntimeModelViews();
  } catch (err) {
    toast("停止本地模型失败：" + err.message, "error");
    await ensureRuntimeModels(true);
  }
}

/* ------ auto-discovered local GGUF models (scan directories, pick one as local model) ------ */
function buildLocalScanCard() {
  const state = IDE.localModels;
  const scan = state.data;
  const card = h("div", { class: "vsc-card local-scan-card", id: "models-scan-card" });
  card.appendChild(h("div", { class: "model-section-head" },
    h("h4", { text: "本地模型（自动扫描）" }),
    h("span", { class: "side-hint", text: "自动发现配置目录 / 项目 models/ / LLAMA_CCP_MODEL_DIRS 下的 .gguf，识别量化、参数与用途；点“重新扫描”可刷新" }),
    h("button", { type: "button", class: "vsc-btn small secondary", style: "margin-left:auto", disabled: state.loading, onclick: () => ensureLocalModels(true) }, icon("refresh"), state.loading ? "扫描中…" : "重新扫描本地模型")));
  if (state.error) { card.appendChild(h("div", { class: "form-error", text: "扫描本地模型失败：" + state.error })); return card; }
  if (!scan) { card.appendChild(h("div", { class: "empty-note", text: "正在扫描本地模型…" })); return card; }
  const models = scan.models || [];
  if (!models.length) {
    const hasProvider = Boolean(((IDE.modelsCenter.data || {}).providers || []).length);
    const guide = h("div", { class: "fresh-model-guide", id: "fresh-model-guide" },
      h("b", { text: "这台电脑还没有本地模型——可以先下载一个，或者直接接入云端 API。" }),
      h("p", { text: "不需要另装 Python 或推理引擎：Spinning Mist 已内置 llama.cpp，下载完 GGUF 后点“设为生成模型”就能用。首次使用建议下载 Qwen2.5 0.5B（约 469 MB）；如果想要更好的文笔，也可以配置 DeepSeek 等云端接口。" }),
      h("div", { class: "fresh-model-actions" },
        h("button", { type: "button", class: "vsc-btn small", onclick: () => { const target = document.querySelector("#models-downloads-body"); if (target) target.scrollIntoView({ behavior: "smooth", block: "start" }); } }, icon("cpu"), "下载本地模型"),
        h("button", { type: "button", class: "vsc-btn small secondary", onclick: () => { const target = document.querySelector(".provider-add-row"); if (target) target.scrollIntoView({ behavior: "smooth", block: "start" }); } }, icon("network"), hasProvider ? "查看云端 API 接口" : "配置云端 API" )),
      h("small", { text: "也可以把已有 .gguf 放进 models/ 目录后点“重新扫描本地模型”。" }));
    card.appendChild(guide);
  } else {
    card.appendChild(h("div", { class: "runtime-sub" },
      h("span", { text: `发现 ${scan.counts?.total || models.length} 个模型：生成 ${scan.counts?.llm || 0} · 向量 ${scan.counts?.embedding || 0}` }),
      h("span", { class: "runtime-meta", text: (scan.scan_dirs || []).join("  ·  ") })));
    for (const model of models) {
      const configured = model.configured_for || [];
      const roles = model.roles || [];
      const badges = [
        h("span", { class: "model-badge " + (model.kind === "embedding" ? "working" : "ok"), text: model.role_label }),
        model.quant ? h("span", { class: "model-badge", text: model.quant }) : null,
        model.params ? h("span", { class: "model-badge", text: model.params }) : null,
      ];
      if (configured.includes("llm")) badges.push(h("span", { class: "model-badge ok", text: "当前生成模型" }));
      if (configured.includes("embedding")) badges.push(h("span", { class: "model-badge ok", text: "当前向量模型" }));
      const actions = h("div", { class: "runtime-actions" });
      if (roles.includes("llm") && !configured.includes("llm")) {
        actions.appendChild(h("button", { type: "button", class: "vsc-btn small secondary", disabled: state.busy === model.id || IDE.generating, title: IDE.generating ? "正在生成章节，完成后才能切换本地模型" : "设为当前项目的本地生成模型", onclick: () => applyScannedModel(model, "llm") }, state.busy === model.id ? "应用中…" : "设为生成模型"));
      }
      if (roles.includes("embedding") && !configured.includes("embedding")) {
        actions.appendChild(h("button", { type: "button", class: "vsc-btn small secondary", disabled: state.busy === model.id || IDE.generating, title: IDE.generating ? "正在生成章节，完成后才能切换本地模型" : "设为当前项目的向量/嵌入模型", onclick: () => applyScannedModel(model, "embedding") }, state.busy === model.id ? "应用中…" : "设为向量模型"));
      }
      const metaBits = [`${model.size_gb >= 1 ? model.size_gb + " GB" : model.size_mb + " MB"}`, model.architecture || "", model.context_length ? "ctx " + model.context_length : "", model.source || ""].filter(Boolean);
      card.appendChild(h("div", { class: "local-scan-row" },
        h("div", { class: "local-scan-main" },
          h("div", { class: "runtime-title" }, h("b", { text: model.name }), ...badges),
          h("div", { class: "provider-meta", text: metaBits.join(" · ") }),
          h("div", { class: "runtime-meta local-scan-path", title: model.path, text: model.path })),
        actions));
    }
  }
  const cfg = scan.configured || {};
  card.appendChild(h("p", { class: "side-hint", text: `当前项目：生成模型 ${cfg.llm_model || "—"}（${cfg.llm || "未配置"}）· 向量模型 ${cfg.embedding_model || "—"}（${cfg.embedding || "未配置"}）。切换会自动停止旧的本地服务，下次“启动本地模型”或生成时按需加载新模型。` }));
  return card;
}

async function ensureLocalModels(force = false) {
  if (!IDE.pid) return;
  if (IDE.localModels.loading) return;
  if (IDE.localModels.data && !force && !IDE.localModels.error) { updateLocalModelsDom(); return; }
  IDE.localModels.loading = true;
  IDE.localModels.error = "";
  updateLocalModelsDom();
  try {
    const data = await api(`/api/local-models?pid=${encodeURIComponent(IDE.pid)}`);
    IDE.localModels.data = data;
    IDE.localModels.error = "";
  } catch (err) {
    IDE.localModels.error = err.message;
  }
  IDE.localModels.loading = false;
  updateLocalModelsDom();
  if (IDE.activeView === "models") renderSidebar();
}

function updateLocalModelsDom() {
  if (activeTab()?.kind === "models") {
    const host = document.querySelector("#models-scan-host");
    if (host) host.replaceChildren(buildLocalScanCard());
  }
}

async function applyScannedModel(model, role) {
  if (!IDE.pid || !model || IDE.localModels.busy) return;
  if (IDE.generating) { toast("正在生成章节，等本轮完成后才能切换本地模型", "error"); return; }
  const label = role === "llm" ? "本地生成模型" : "向量/嵌入模型";
  if (!window.confirm(`将把《${model.name}》设为当前项目的${label}。\n\n正在运行的旧本地服务会被停止；点击“启动本地模型”或下次生成时按需加载新模型。继续吗？`)) return;
  IDE.localModels.busy = model.id;
  updateLocalModelsDom();
  try {
    const result = await api("/api/models/scan/apply", { method: "POST", body: { pid: IDE.pid, path: model.path, role } });
    IDE.localModels.data = result.local_models || IDE.localModels.data;
    IDE.runtimeModels.data = result.runtime || IDE.runtimeModels.data;
    IDE.localModels.busy = null;
    IDE.localModels.error = "";
    toast(result.message || "已切换本地模型", "success");
    await ensureModelsCenter(true);
    await ensureRuntimeModels(true);
    updateLocalModelsDom();
    refreshCurrentDetail();
  } catch (err) {
    IDE.localModels.busy = null;
    IDE.localModels.error = err.message;
    updateLocalModelsDom();
    toast("切换本地模型失败：" + err.message, "error");
  }
}

async function ensureModelsCenter(force = false) {
  if (!IDE.pid) return;
  if (IDE.modelsCenter.loading) return;
  if (IDE.modelsCenter.data && !force && !IDE.modelsCenter.error) { scheduleModelsPoll(); return; }
  IDE.modelsCenter.loading = true;
  IDE.modelsCenter.error = "";
  if (activeTab() && activeTab().kind === "models") renderActiveEditor();
  try {
    const [models, downloads] = await Promise.all([
      api(`/api/projects/${encodeURIComponent(IDE.pid)}/models`),
      api("/api/models/downloads").catch(() => null),
    ]);
    IDE.modelsCenter.data = models;
    IDE.modelsCenter.downloads = downloads;
    IDE.modelsCenter.routeDraft = null;
    IDE.modelsCenter.error = "";
  } catch (err) {
    IDE.modelsCenter.error = err.message;
  }
  IDE.modelsCenter.loading = false;
  ensureRuntimeModels(true);
  ensureLocalModels(true);
  if (activeTab() && activeTab().kind === "models") renderActiveEditor();
  if (IDE.activeView === "models") renderSidebar();
  scheduleModelsPoll();
}

function scheduleModelsPoll() {
  if (IDE.modelsPoll) clearTimeout(IDE.modelsPoll);
  IDE.modelsPoll = null;
  const jobs = (IDE.modelsCenter.downloads && IDE.modelsCenter.downloads.jobs) || [];
  const active = jobs.some((job) => ["queued", "downloading", "verifying"].includes(job.status));
  if (!active || !IDE.pid) return;
  IDE.modelsPoll = setTimeout(async () => {
    try {
      const downloads = await api("/api/models/downloads");
      IDE.modelsCenter.downloads = downloads;
      if (activeTab() && activeTab().kind === "models") {
        const box = $("#models-downloads-body");
        if (box) renderDownloadsInto(box);
      }
      if (IDE.activeView === "models" && !$("#sidebar-content .models-sidebar")) renderSidebar();
    } catch (err) { /* transient poll failure */ }
    scheduleModelsPoll();
  }, 1000);
}

async function refreshModelDownloads() {
  try {
    IDE.modelsCenter.downloads = await api("/api/models/downloads");
  } catch (err) { /* keep old */ }
  if (activeTab() && activeTab().kind === "models") {
    const box = $("#models-downloads-body");
    if (box) renderDownloadsInto(box);
  }
  if (IDE.activeView === "models") renderSidebar();
  scheduleModelsPoll();
}

function renderDownloadsInto(container) {
  container.replaceChildren();
  const downloads = IDE.modelsCenter.downloads || { presets: [], jobs: [], local_models: [] };
  const localMap = {};
  for (const model of downloads.local_models || []) localMap[model.preset_id] = model;
  const roleLabel = (role) => role === "embedding" ? "嵌入 / 向量" : "生成 / LLM";
  const activeJobs = (downloads.jobs || []).filter((job) => job.status !== "completed");
  for (const job of activeJobs) {
    const pct = job.progress_pct || 0;
    const statusText = { queued: "排队中", downloading: "下载中", verifying: "校验中", error: "失败", cancelled: "已暂停" }[job.status] || job.status;
    const actions = h("div", { class: "model-job-actions" });
    if (["queued", "downloading", "verifying"].includes(job.status)) {
      actions.appendChild(h("button", { type: "button", class: "vsc-btn small secondary", onclick: () => cancelModelDownload(job.job_id) }, "暂停"));
    } else {
      actions.appendChild(h("button", { type: "button", class: "vsc-btn small", onclick: () => startModelDownload(job.preset_id) }, "继续下载"));
    }
    container.appendChild(h("div", { class: "model-job" + (job.status === "error" ? " error" : "") },
      h("div", { class: "model-job-head" }, h("b", { text: job.name }), h("span", { class: "model-badge " + (job.role === "embedding" ? "working" : "ok"), text: roleLabel(job.role) }), h("span", { text: `${statusText} · ${formatMb(job.downloaded_bytes)} / ${formatMb(job.total_bytes)}${job.status === "downloading" && job.speed_bps ? ` · ${(job.speed_bps / 1048576).toFixed(2)} MB/s` : ""}${job.eta_seconds ? ` · 约剩 ${Math.ceil(job.eta_seconds / 60)} 分钟` : ""}` })),
      h("div", { class: "chapter-progress-bar" }, h("i", { style: `width:${Math.max(2, pct)}%` })),
      job.error ? h("p", { class: "model-job-error", text: job.error }) : null,
      actions));
  }
  const renderPreset = (preset) => {
    const isEmbedding = preset.role === "embedding";
    const local = localMap[preset.id];
    const job = (downloads.jobs || []).find((item) => item.preset_id === preset.id && ["queued", "downloading", "verifying"].includes(item.status));
    const downloaded = Boolean(local && local.downloaded);
    const action = h("div", { class: "model-preset-actions" });
    if (downloaded) {
      action.appendChild(h("span", { class: "model-badge ok", text: "已下载" }));
      action.appendChild(h("button", { type: "button", class: "vsc-btn small", onclick: () => applySmallModel(preset) }, icon("save"), isEmbedding ? "设为当前项目向量模型" : "设为当前项目本地模型"));
    } else if (job) {
      action.appendChild(h("span", { class: "model-badge working", text: "下载中" }));
    } else {
      action.appendChild(h("button", { type: "button", class: "vsc-btn small", onclick: () => startModelDownload(preset.id) }, icon("export"), isEmbedding ? "下载嵌入模型" : "下载模型"));
    }
    const badges = [
      h("span", { class: "model-badge " + (isEmbedding ? "working" : "ok"), text: roleLabel(preset.role) }),
      h("span", { class: "model-badge", text: formatMb(preset.size_bytes) }),
    ];
    if (isEmbedding) {
      if (preset.embedding_dim) badges.push(h("span", { class: "model-badge", text: `${preset.embedding_dim} 维` }));
      badges.push(h("span", { class: "model-badge", text: `上下文 ${preset.ctx_size}` }));
      if (preset.pooling) badges.push(h("span", { class: "model-badge", text: `池化 ${preset.pooling}` }));
    } else {
      badges.push(h("span", { class: "model-badge", text: `上下文 ${preset.ctx_size}` }));
    }
    badges.push(h("span", { class: "model-badge", text: preset.license }));
    container.appendChild(h("div", { class: "model-preset" },
      h("div", { class: "model-preset-main" },
        h("div", { class: "model-preset-title" }, h("b", { text: preset.name }), ...badges),
        h("p", { class: "side-hint", text: preset.description }),
        h("p", { class: "side-hint", text: `来源：${preset.source} · 适用：${preset.recommended_for}` })),
      action));
  };
  const presets = downloads.presets || [];
  const groups = [
    ["生成模型（LLM / Chat）", "用于导演、演员、旁白、关系评估与前情摘要", presets.filter((preset) => (preset.role || "llm") !== "embedding")],
    ["嵌入模型（Embedding / 长期记忆）", "下载后设为当前项目向量模型；写入 embedding.model_path / model / ctx_size / pooling，重启或下次记忆/生成时按需加载", presets.filter((preset) => preset.role === "embedding")],
  ];
  for (const [title, hint, list] of groups) {
    if (!list.length) continue;
    container.appendChild(h("div", { class: "model-download-group-head" }, h("h5", { text: title }), h("span", { class: "side-hint", text: hint })));
    list.forEach(renderPreset);
  }
  container.appendChild(h("p", { class: "side-hint", text: `模型保存目录：${downloads.models_dir || "models/"}（hf-mirror 镜像 · 断点续传 · 4 连接分块 · 自动校验 GGUF）。生成模型写入 llm.*；嵌入模型写入 embedding.* 并启用向量记忆；下载/应用都不会自动拉起模型，点击“启动本地模型”或下次生成/记忆时按需加载。` }));
}
function formatMb(bytes) {
  const value = Number(bytes || 0);
  if (value >= 1073741824) return (value / 1073741824).toFixed(2) + " GB";
  return (value / 1048576).toFixed(1) + " MB";
}

async function startModelDownload(presetId) {
  try {
    await api("/api/models/downloads/start", { method: "POST", body: { preset_id: presetId } });
    await refreshModelDownloads();
    toast("已开始下载模型；可离开本页面，下载会在后台继续", "success");
  } catch (err) { toast("开始下载失败：" + err.message, "error"); }
}

async function cancelModelDownload(jobId) {
  try {
    await api("/api/models/downloads/cancel", { method: "POST", body: { job_id: jobId } });
    await refreshModelDownloads();
    toast("已暂停下载，已完成的块会保留，可随时继续");
  } catch (err) { toast("暂停下载失败：" + err.message, "error"); }
}

async function applySmallModel(preset) {
  const isEmbedding = preset.role === "embedding";
  const confirmText = isEmbedding
    ? `将把《${preset.name}》设为当前项目的本地向量/嵌入模型，并写入 embedding.model_path / model / ctx_size / pooling。\n\n若本地向量模型正在运行会先停止；点击“启动本地模型”或下次记忆/生成时按需加载新模型（不会改动当前生成模型配置）。继续吗？`
    : `将把《${preset.name}》设为当前项目的本地生成模型，并写入 llm.model_path / model / ctx_size。\n\n若本地模型正在运行会先停止；点击“启动本地模型”或下次生成时按需加载新模型（不会删除现有的 Llama 3.1 8B 配置，只是修改当前项目设置）。继续吗？`;
  if (!window.confirm(confirmText)) return;
  try {
    const result = await api(`/api/projects/${encodeURIComponent(IDE.pid)}/models/use-local`, { method: "POST", body: { preset_id: preset.id } });
    toast(result.message || "已写入当前项目设置，重新启动本地模型后生效", "success");
    ensureRuntimeModels(true);
    ensureLocalModels(true);
    await ensureModelsCenter(true);
    await refreshCurrentDetail();
  } catch (err) { toast("应用本地模型失败：" + err.message, "error"); }
}

async function testModelProvider(name) {
  IDE.modelsCenter.testResults = { ...IDE.modelsCenter.testResults, [name]: { loading: true } };
  if (activeTab()?.kind === "models") renderActiveEditor();
  try {
    const result = await api(`/api/projects/${encodeURIComponent(IDE.pid)}/models/test`, { method: "POST", body: { provider: name } });
    IDE.modelsCenter.testResults = { ...IDE.modelsCenter.testResults, [name]: { loading: false, ok: true, ...result } };
    toast(`连接成功：${result.model}（${result.latency_ms} ms）回复「${String(result.reply || "").slice(0, 30)}」`, "success");
  } catch (err) {
    IDE.modelsCenter.testResults = { ...IDE.modelsCenter.testResults, [name]: { loading: false, ok: false, error: err.message } };
    toast(err.message, "error");
  }
  if (activeTab()?.kind === "models") renderActiveEditor();
}

function buildProvidersPayload(overrideName = null, override = null) {
  const data = IDE.modelsCenter.data || { providers: [] };
  const providers = {};
  for (const provider of data.providers || []) {
    if (provider.name === overrideName) { providers[provider.name] = override; continue; }
    providers[provider.name] = {
      label: provider.label, base_url: provider.base_url, model: provider.model, mode: provider.mode,
      api_key_env: provider.api_key_env, timeout_seconds: provider.timeout_seconds,
    };
  }
  if (overrideName && override && !(overrideName in providers)) providers[overrideName] = override;
  return providers;
}

function openProviderModal(existingName, presetId) {
  const data = IDE.modelsCenter.data || { providers: [], provider_presets: [] };
  const existing = existingName ? (data.providers || []).find((item) => item.name === existingName) : null;
  const preset = (data.provider_presets || []).find((item) => item.id === (presetId || existingName)) || {};
  let defaultName = existingName || presetId || "custom_api";
  if (!existingName) {
    const used = new Set((data.providers || []).map((item) => item.name));
    if (used.has(defaultName)) { let n = 2; while (used.has(`${defaultName}_${n}`)) n += 1; defaultName = `${defaultName}_${n}`; }
  }
  const nameInput = h("input", { type: "text", id: "prov-name", value: defaultName, disabled: Boolean(existingName), autocomplete: "off" });
  const labelInput = h("input", { type: "text", id: "prov-label", value: existing ? existing.label : (preset.label || "我的模型接口"), autocomplete: "off" });
  const baseInput = h("input", { type: "text", id: "prov-base", value: existing ? existing.base_url : (preset.base_url || ""), placeholder: "https://api.example.com/v1", autocomplete: "off" });
  const modelInput = h("input", { type: "text", id: "prov-model", value: existing ? existing.model : (preset.model || ""), placeholder: "例如 deepseek-chat", autocomplete: "off" });
  const envInput = h("input", { type: "text", id: "prov-env", value: existing ? existing.api_key_env : (preset.api_key_env || "CUSTOM_LLM_API_KEY"), autocomplete: "off" });
  const keyInput = h("input", { type: "password", id: "prov-key", placeholder: existing && existing.has_api_key ? "已配置（留空保持不变）" : "粘贴 API Key（也可只填环境变量名）", autocomplete: "new-password" });
  const timeoutInput = h("input", { type: "number", id: "prov-timeout", value: existing ? existing.timeout_seconds : (preset.timeout_seconds || 180), min: "10", max: "900" });
  const clearWrap = existing && existing.key_stored_locally ? h("label", { class: "switch-row" }, h("input", { type: "checkbox", id: "prov-clear-key" }), "清除本项目中已保存的 API Key") : null;
  const errorBox = h("div", { class: "form-error hidden" });
  const submit = h("button", { type: "submit", class: "vsc-btn", text: existingName ? "保存接口" : "添加接口" });
  const form = h("form", { class: "modal-form" },
    existing ? h("div", { class: "meta-preview" }, "正在编辑接口 ", h("b", { text: existing.label }), `（${existing.name}）`) : h("div", { class: "meta-preview" }, "预设：", h("b", { text: preset.label || "自定义接口" }), "；接口必须兼容 OpenAI 的 /chat/completions。填写 API Key 后仅保存在本机当前项目的 settings.json，不会上传到其他服务器。"),
    fieldBlock("接口标识（英文/数字/下划线）*", nameInput, existing ? null : "将作为 routing 中引用的模型名称，例如 deepseek / deepseek_2 / my_gateway", "prov-name"),
    fieldBlock("显示名称", labelInput, null, "prov-label"),
    fieldBlock("Base URL *", baseInput, "例如 https://api.deepseek.com/v1（必须是 OpenAI 兼容接口）", "prov-base"),
    fieldBlock("模型名 *", modelInput, "例如 deepseek-chat / deepseek-reasoner；OpenAI 兼容服务使用其模型 ID", "prov-model"),
    h("div", { class: "form-row" },
      fieldBlock("API Key（可选，优先直接值）", keyInput, "建议直接粘贴到此处；如留空则使用环境变量", "prov-key"),
      fieldBlock("API Key 环境变量名", envInput, "例如 DEEPSEEK_API_KEY；未填写 Key 时会读取这个环境变量", "prov-env")),
    h("div", { class: "form-row" },
      fieldBlock("超时（秒）", timeoutInput, null, "prov-timeout"),
      h("div", { class: "field" }, h("span", { class: "field-label-row", text: "密钥存储" }), clearWrap || h("p", { class: "form-help", text: "API Key 仅保存在本机，应用内展示时会隐藏。" }))),
    errorBox,
    h("div", { class: "modal-actions" }, modalCancel(), submit));
  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    if (IDE.modalBusy) return;
    errorBox.classList.add("hidden");
    const name = existingName || nameInput.value.trim();
    if (!/^[A-Za-z0-9_-]{1,32}$/.test(name) || name === "primary" || name === "utility") { errorBox.textContent = "接口标识只能使用 1–32 位字母、数字、下划线或短横线，且不能是 primary / utility"; errorBox.classList.remove("hidden"); return; }
    const baseUrl = baseInput.value.trim();
    if (!/^https?:\/\//.test(baseUrl)) { errorBox.textContent = "Base URL 必须以 http:// 或 https:// 开头"; errorBox.classList.remove("hidden"); return; }
    if (!modelInput.value.trim()) { errorBox.textContent = "请填写模型名"; errorBox.classList.remove("hidden"); return; }
    const profile = {
      label: labelInput.value.trim() || name,
      base_url: baseUrl,
      model: modelInput.value.trim(),
      mode: "chat",
      api_key_env: envInput.value.trim(),
      timeout_seconds: Math.max(10, Math.min(900, parseInt(timeoutInput.value, 10) || 180)),
    };
    if (keyInput.value.trim()) profile.api_key = keyInput.value.trim();
    if ($("#prov-clear-key") && $("#prov-clear-key").checked) profile.clear_api_key = true;
    IDE.modalBusy = true; submit.disabled = true; submit.textContent = "正在保存…";
    try {
      const response = await api(`/api/projects/${encodeURIComponent(IDE.pid)}/models`, { method: "PUT", body: { providers: buildProvidersPayload(name, profile) } });
      IDE.modelsCenter.data = response.models;
      IDE.modelsCenter.routeDraft = null; IDE.modelsCenter.testResults = {};
      IDE.modalBusy = false; closeModal();
      await refreshCurrentDetail();
      renderActiveEditor();
      toast(`已保存 API 接口「${profile.label}」；可在“模型分工”里把它分配给环节，角色演员模型在资源管理器角色下方挑选`, "success");
    } catch (err) {
      IDE.modalBusy = false; submit.disabled = false; submit.textContent = existingName ? "保存接口" : "添加接口";
      errorBox.textContent = err.message; errorBox.classList.remove("hidden");
    }
  });
  openModal("MODEL PROVIDER // 模型中心", existingName ? `编辑 API 接口 · ${existing.label}` : `添加 API 接口 · ${preset.label || "自定义"}`, form);
}

async function deleteModelProvider(name) {
  const data = IDE.modelsCenter.data || { providers: [] };
  const provider = (data.providers || []).find((item) => item.name === name);
  if (!provider) return;
  if (!window.confirm(`删除 API 接口「${provider.label}」？使用它的路由会自动改回 primary（本地模型）。已保存的 API Key 也会一并移除。`)) return;
  const providers = buildProvidersPayload();
  delete providers[name];
  const routing = {};
  for (const key of ["director", "actor", "narrator", "description", "summary", "relations", "inspector"]) {
    const value = (data.routing || {})[key] || "primary";
    routing[key] = value === name ? "primary" : value;
  }
  const actors = {};
  for (const [character, route] of Object.entries((data.routing || {}).actors || {})) if (route !== name) actors[character] = route;
  routing.actors = actors;
  try {
    const response = await api(`/api/projects/${encodeURIComponent(IDE.pid)}/models`, { method: "PUT", body: { providers, routing } });
    IDE.modelsCenter.data = response.models;
    IDE.modelsCenter.routeDraft = null;
    await refreshCurrentDetail();
    renderActiveEditor();
    toast(`已删除接口「${provider.label}」，相关路由已切回本地模型`);
  } catch (err) { toast("删除接口失败：" + err.message, "error"); }
}

async function saveModelsRouting() {
  const data = IDE.modelsCenter.data || { purposes: [], characters: [] };
  const routing = {};
  for (const purpose of data.purposes || []) {
    const select = $(`#model-route-${purpose.id}`);
    routing[purpose.id] = select ? select.value : ((data.routing || {})[purpose.id] || "primary");
  }
  // Per-character actor models now live in 资源管理器 → 角色与素材; keep them untouched when saving the stage routes.
  routing.actors = { ...((data.routing || {}).actors || {}) };
  try {
    const response = await api(`/api/projects/${encodeURIComponent(IDE.pid)}/models`, { method: "PUT", body: { routing } });
    IDE.modelsCenter.data = response.models;
    if (response.detail) IDE.detail = response.detail;
    renderActiveEditor(); renderStatusbar();
    toast("模型分工已保存：下一次生成按新路由调用对应模型；角色演员模型仍按资源管理器设置", "success");
  } catch (err) { toast("保存模型分工失败：" + err.message, "error"); }
}

function buildModelsSidebar() {
  const wrap = h("div", { class: "side-pad models-sidebar" });
  if (!IDE.detail) { wrap.appendChild(h("div", { class: "side-hint", text: "未打开项目。" })); return wrap; }
  const data = IDE.modelsCenter.data;
  const downloads = IDE.modelsCenter.downloads;
  const providers = data ? data.providers || [] : [];
  const routes = data ? Object.entries((data.routing || {})).filter(([key, value]) => key !== "actors" && value !== "primary") : [];
  const lowModels = downloads ? (downloads.local_models || []).filter((item) => item.downloaded) : [];
  wrap.appendChild(h("div", { class: "side-stat-grid" },
    h("div", { class: "side-stat" }, h("div", { class: "sv", text: data ? String(providers.length) : "—" }), h("div", { class: "sl", text: "云端 API 接口" })),
    h("div", { class: "side-stat" }, h("div", { class: "sv", text: data ? String(routes.length) : "—" }), h("div", { class: "sl", text: "已改派环节" })),
    h("div", { class: "side-stat" }, h("div", { class: "sv", text: downloads ? String(lowModels.length) : "—" }), h("div", { class: "sl", text: "已下载本地模型" })),
    h("div", { class: "side-stat" }, h("div", { class: "sv", style: "font-size:12px", text: (data && data.primary.model) || "—" }), h("div", { class: "sl", text: "当前本地模型" }))));
  wrap.appendChild(h("button", { type: "button", class: "vsc-btn full", onclick: () => { addSpecialTab("models", true); renderTabs(); renderActiveEditor(); if (!IDE.modelsCenter.data) ensureModelsCenter(); } }, icon("cpu"), "打开模型中心"));
  {
    const rt = IDE.runtimeModels.data;
    if (rt) {
      const st = runtimeModelState(rt);
      wrap.appendChild(h("div", { class: "side-runtime-row" }, h("span", { class: "side-label", style: "margin:0", text: "本地模型" }), h("span", { class: "model-badge " + st.cls, text: st.text })));
      if (rt.starting || (rt.llm || {}).starting) {
        wrap.appendChild(h("p", { class: "side-hint", text: "正在按需启动本地模型…" }));
      } else if ((rt.llm || {}).ready && (rt.llm || {}).managed) {
        wrap.appendChild(h("button", { type: "button", class: "vsc-btn full secondary", disabled: Boolean(rt.busy_generating), title: rt.busy_generating ? "正在生成章节，完成后才能停止本地模型" : "释放由本应用启动的本地模型内存", onclick: () => stopLocalModels() }, icon("close"), "停止本地模型"));
      } else if ((rt.llm || {}).configured && !(rt.llm || {}).ready) {
        wrap.appendChild(h("button", { type: "button", class: "vsc-btn full", onclick: () => startLocalModels() }, icon("play"), "启动本地模型"));
      }
    }
  }
  {
    const scan = IDE.localModels.data;
    if (scan) {
      wrap.appendChild(h("div", { class: "side-runtime-row" }, h("span", { class: "side-label", style: "margin:0", text: "扫描到本地模型" }), h("span", { class: "model-badge", text: `${scan.counts?.total || 0} 个 · 生成 ${scan.counts?.llm || 0} / 向量 ${scan.counts?.embedding || 0}` })));
    }
  }
  wrap.appendChild(h("div", { style: "height:6px" }));
  wrap.appendChild(h("button", { type: "button", class: "vsc-btn full secondary", onclick: () => ensureModelsCenter(true) }, icon("refresh"), "刷新模型与下载状态"));
  wrap.appendChild(h("div", { class: "side-sep" }));
  wrap.appendChild(h("div", { class: "side-label", text: "当前模型分工" }));
  if (data) {
    for (const purpose of data.purposes || []) {
      const route = (data.routing || {})[purpose.id] || "primary";
      wrap.appendChild(h("div", { class: "side-pair-row" }, h("span", { text: purpose.label }), h("b", { style: route === "primary" ? "color:#a9a9a9;font-weight:400" : "color:#f0d9a8", text: providerNameLabel(route) })));
    }
  } else { wrap.appendChild(h("p", { class: "side-hint", text: "正在读取模型配置…" })); }
  wrap.appendChild(h("div", { class: "side-sep" }));
  wrap.appendChild(h("p", { class: "side-hint", text: "支持 DeepSeek、OpenAI、硅基流动、通义千问、Kimi、OpenRouter 等；可为每个环节分别指定模型；角色演员模型在资源管理器角色下方设置。" }));
  return wrap;
}

function buildModelsPane() {
  const pane = h("div", { class: "editor-pane active" });
  const wrap = h("div", { class: "special-pane models-pane" });
  const m = IDE.modelsCenter;
  wrap.appendChild(h("div", { class: "special-head" },
    h("div", {}, h("h2", { text: "模型中心" }), h("p", { text: "本地模型离线生成；云端 API 按环节分工；角色演员模型在资源管理器角色下方设置，密钥只保存在本机。" })),
    h("div", { style: "display:flex;gap:6px" },
      h("button", { type: "button", class: "vsc-btn small secondary", onclick: () => ensureModelsCenter(true) }, icon("refresh"), "刷新") )));
  if (m.error) {
    wrap.appendChild(h("div", { class: "form-error", text: "读取模型配置失败：" + m.error }));
    wrap.appendChild(h("button", { type: "button", class: "vsc-btn", style: "margin-top:8px", onclick: () => ensureModelsCenter(true), text: "重试" }));
    pane.appendChild(wrap); return pane;
  }
  if (!m.data) { wrap.appendChild(h("div", { class: "empty-note", text: "正在读取模型与路由配置…" })); pane.appendChild(wrap); return pane; }
  const data = m.data;
  const routeDraft = m.routeDraft || { ...(data.routing || {}) };
  // --- on-demand local model status ---
  wrap.appendChild(h("div", { id: "models-runtime-host" }, buildRuntimeModelsCard()));
  // --- auto-discovered local GGUF models ---
  wrap.appendChild(h("div", { id: "models-scan-host" }, buildLocalScanCard()));
  // --- local primary ---
  wrap.appendChild(h("div", { class: "vsc-card model-local-card" },
    h("h4", { text: "本地生成模型（primary）" }),
    h("div", { class: "model-local-grid" },
      h("div", {}, h("span", { class: "side-hint", text: "模型" }), h("b", { text: data.primary.model })),
      h("div", {}, h("span", { class: "side-hint", text: "接口" }), h("b", { text: data.primary.base_url })),
      h("div", {}, h("span", { class: "side-hint", text: "上下文 ctx_size" }), h("b", { text: String(data.primary.ctx_size || "—") })),
      h("div", { style: "grid-column:1/-1" }, h("span", { class: "side-hint", text: "权重路径" }), h("b", { style: "word-break:break-all;font-size:11px", text: data.primary.model_path || "—" }))),
    h("p", { class: "side-hint", text: "primary / utility 为本地 llama-server（按需启动）；其余为云端或自建 OpenAI 兼容接口。下载的生成模型可设为当前项目本地生成模型，嵌入模型可设为当前项目向量模型；停止/重新启动本地模型或下次按需加载后生效。" })));
  // --- providers ---
  const providerBox = h("div", { class: "vsc-card" });
  providerBox.appendChild(h("div", { class: "model-section-head" }, h("h4", { text: `云端 API 接口（${(data.providers || []).length}）` }), h("span", { class: "side-hint", text: "支持 DeepSeek / OpenAI / 硅基流动 / 通义千问 / Kimi / OpenRouter / 任意 OpenAI 兼容服务" })));
  const addRow = h("div", { class: "provider-add-row" });
  for (const preset of data.provider_presets || []) {
    const presetId = preset.id;
    const label = preset.id === "openai_compatible" ? "＋ 自定义接口" : `＋ ${preset.label}`;
    addRow.appendChild(h("button", { type: "button", class: "model-add-chip", title: preset.note || preset.label, onclick: () => openProviderModal(null, presetId) }, icon("plus"), label));
  }
  providerBox.appendChild(addRow);
  if (!(data.providers || []).length) providerBox.appendChild(h("div", { class: "empty-note", text: "还没有配置云端 API。点击上面的 DeepSeek 或自定义接口开始；不配置也能继续用本地模型。" }));
  for (const provider of data.providers || []) {
    const result = m.testResults[provider.name];
    const actions = h("div", { class: "provider-actions" },
      h("button", { type: "button", class: "vsc-btn small", disabled: Boolean(result && result.loading), onclick: () => testModelProvider(provider.name) }, icon("play"), result && result.loading ? "测试中…" : "测试连接"),
      h("button", { type: "button", class: "vsc-btn small secondary", onclick: () => openProviderModal(provider.name, null) }, icon("edit"), "编辑"),
      h("button", { type: "button", class: "vsc-btn small secondary", onclick: () => deleteModelProvider(provider.name) }, icon("close"), "删除"));
    providerBox.appendChild(h("div", { class: "provider-card" },
      h("div", { class: "provider-main" },
        h("div", { class: "provider-title" }, h("b", { text: provider.label }), h("span", { class: "model-badge", text: provider.name }), provider.has_api_key ? h("span", { class: "model-badge ok", text: provider.key_stored_locally ? "Key 已保存（本机）" : `Key 来自 $${provider.api_key_env}` }) : h("span", { class: "model-badge warn", text: "未配置 Key" })),
        h("div", { class: "provider-meta" }, `${provider.model} · ${provider.base_url} · 超时 ${provider.timeout_seconds}s`),
        provider.note ? h("p", { class: "side-hint", text: provider.note + (provider.docs_url ? ` 获取 Key：${provider.docs_url}` : "") }) : null,
        result && !result.loading ? h("div", { class: result.ok ? "provider-test ok" : "provider-test error", text: result.ok ? `连接成功：${result.model} · ${result.latency_ms} ms · 回复「${String(result.reply || "").slice(0, 40)}」` : `连接失败：${result.error}` }) : null),
      actions));
  }
  providerBox.appendChild(h("p", { class: "side-hint", text: "API Key 仅保存在本机项目 settings.json 或环境变量，不在界面回显；请求直接发往对应厂商。" }));
  wrap.appendChild(providerBox);
  // --- routing ---
  const routingBox = h("div", { class: "vsc-card" });
  routingBox.appendChild(h("div", { class: "model-section-head" }, h("h4", { text: "模型分工（谁能用哪个模型）" }), h("span", { class: "side-hint", text: "导演 / 旁白 / 关系 / 摘要 / 检查可分别指定；角色演员模型在资源管理器设置" })));
  const routeGrid = h("div", { class: "model-route-grid" });
  for (const purpose of data.purposes || []) {
    const select = routeSelectOptions(routeDraft[purpose.id] || (purpose.id === "reviewer" ? "auto" : "primary"), false, purpose.id === "reviewer");
    select.id = `model-route-${purpose.id}`;
    select.addEventListener("change", () => { routeDraft[purpose.id] = select.value; m.routeDraft = routeDraft; });
    routeGrid.appendChild(h("label", { class: "model-route-row" }, h("span", {}, h("b", { text: purpose.label }), h("small", { text: purpose.hint || "" })), select));
  }
  routingBox.appendChild(routeGrid);
  routingBox.appendChild(h("p", { class: "side-hint", style: "margin:8px 0 0", text: "角色演员模型已移到资源管理器「角色与素材」中每个角色下方，逐个挑选或跟随默认；这里只保留上面的「角色演员（默认）」。保存本页不会改动已设置的角色演员模型。" }));
  routingBox.appendChild(h("div", { class: "model-route-foot" },
    h("p", { class: "side-hint", text: "导演、旁白、关系、摘要等环节可分别指定模型；保存后下一次生成即按新路由调用。" }),
    h("button", { type: "button", class: "vsc-btn", onclick: () => saveModelsRouting() }, icon("save"), "保存模型分工")));
  wrap.appendChild(routingBox);
  // --- small models ---
  const downloadsBox = h("div", { class: "vsc-card" });
  downloadsBox.appendChild(h("div", { class: "model-section-head" }, h("h4", { text: "模型下载（本地 GGUF · 生成 / 嵌入）" }), h("span", { class: "side-hint", text: "3 个生成模型 + 4 个嵌入模型 · hf-mirror 镜像 · 可断点续传 · 4 连接分块 · 自动校验 GGUF" })));
  const downloadsBody = h("div", { id: "models-downloads-body" });
  renderDownloadsInto(downloadsBody);
  downloadsBox.appendChild(downloadsBody);
  wrap.appendChild(downloadsBox);
  pane.appendChild(wrap);
  return pane;
}

/* ================================================================ AI 漫剧工坊：小说 → 中间剧本 → 分镜/抽图提示词 → 交接包 */
function comicDownload(name, text) {
  const blob = new Blob([text], { type: "text/plain;charset=utf-8" });
  const url = URL.createObjectURL(blob);
  const a = h("a", { href: url, download: name }); document.body.appendChild(a); a.click(); a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

async function ensureComic(force = false) {
  if (!IDE.pid) return;
  const c = IDE.comic;
  if (c.loading || (c.data && !force)) return;
  c.loading = true; c.error = "";
  if (activeTab()?.kind === "comic") renderActiveEditor();
  try {
    c.data = await api(`/api/projects/${encodeURIComponent(IDE.pid)}/comic`);
    if (c.data && c.data.episode && c.data.episode.options) {
      const o = c.data.episode.options;
      if (!c.chapters && c.data.episode.source) c.chapters = (c.data.episode.source.chapters || []).join(",");
      if (o.art_style) c.artStyle = o.art_style; if (o.aspect_ratio) c.aspect = o.aspect_ratio; if (o.target_duration) c.duration = o.target_duration; if (o.creative_brief) c.brief = o.creative_brief;
    }
  } catch (err) { c.error = err.message; }
  c.loading = false;
  if (activeTab()?.kind === "comic") renderActiveEditor();
}

function openComicWorkbench() {
  if (!IDE.pid) { toast("请先打开项目", "error"); return; }
  addSpecialTab("comic", true); renderTabs(); renderActiveEditor(); ensureComic();
}

async function runComicAction(kind) {
  const c = IDE.comic;
  if (!IDE.pid || c.busy) return;
  c.busy = true; c.error = ""; renderActiveEditor();
  const ep = c.data && c.data.episode;
  const payload = { chapters: c.chapters, art_style: c.artStyle, aspect_ratio: c.aspect, target_duration: Number(c.duration) || 60, creative_brief: c.brief, handoff_dir: c.handoffDir };
  if (ep) payload.episode_id = ep.id;
  const labels = { script: "生成中间剧本", storyboard: "拆解分镜并生成抽图提示词", pipeline: "一键生成剧本→分镜→提示词→导入包" };
  toast(labels[kind] + "：模型正在工作…", "success");
  try {
    if (kind === "script") await api(`/api/projects/${encodeURIComponent(IDE.pid)}/comic/script`, { method: "POST", body: payload });
    else if (kind === "storyboard") await api(`/api/projects/${encodeURIComponent(IDE.pid)}/comic/storyboard`, { method: "POST", body: { episode_id: ep.id, handoff_dir: c.handoffDir } });
    else await api(`/api/projects/${encodeURIComponent(IDE.pid)}/comic/pipeline`, { method: "POST", body: payload });
    await ensureComic(true);
    toast(labels[kind] + "：完成", "success");
  } catch (err) { c.error = err.message; toast("AI漫剧：" + err.message, "error"); }
  c.busy = false; renderActiveEditor();
}

async function comicExport(kind) {
  const c = IDE.comic; if (!IDE.pid || c.busy) return;
  const ep = c.data && c.data.episode; if (!ep) return;
  try {
    const res = await api(`/api/projects/${encodeURIComponent(IDE.pid)}/comic/export`, { method: "POST", body: { episode_id: ep.id } });
    const files = (await api(`/api/projects/${encodeURIComponent(IDE.pid)}/comic`)).export_files || {};
    if (kind === "copy-prompt") {
      const text = (files.prompts_jimeng || "").trim(); if (!text) return toast("还没有分镜提示词", "error");
      await copyWithToast(text, "已复制全部抽图提示词，可直接粘贴到即梦/豆包");
    } else if (kind === "copy-typetale") {
      const text = files["typetale_ai_import.md"] || ""; if (!text) return toast("还没有完整分镜", "error");
      await copyWithToast(text, "已复制 TypeTale AI 导入稿");
    } else {
      const map = { "script-md": ["script.md", "script.md"], "script-json": ["script.json", "script.json"], "storyboard-csv": ["storyboard.csv", "storyboard.csv"], "typetale": ["typetale_ai_import.md", "typetale_ai_import.md"], "prompts": ["prompts_jimeng.txt", "prompts_jimeng.txt"], "prompts-csv": ["storyboard.csv", "storyboard.csv"] };
      const [key, filename] = map[kind] || [];
      if (!key || !files[key]) return toast("尚未生成该文件", "error");
      comicDownload(filename, files[key]); toast("已导出 " + filename, "success");
    }
  } catch (err) { toast("导出失败：" + err.message, "error"); }
}

function buildComicPane() {
  const pane = h("div", { class: "editor-pane active" }), wrap = h("div", { class: "special-pane comic-pane" }), c = IDE.comic;
  wrap.appendChild(h("div", { class: "special-head" },
    h("div", {}, h("h2", { text: "AI漫剧工坊" }), h("p", { text: "小说章节 → 中间剧本 → 分镜表 → AI抽图提示词 → TypeTale / 即梦 / 豆包交接包。外部出图与视频生成仍需对应平台登录和额度。" })),
    h("button", { type: "button", class: "vsc-btn small secondary", onclick: () => openComicWorkbench() }, icon("refresh"), "刷新")));
  wrap.appendChild(h("div", { class: "comic-steps" },
    h("span", { text: "① 中间剧本" }), h("i", { text: "→" }), h("span", { text: "② 分镜/台词/时值" }), h("i", { text: "→" }), h("span", { text: "③ 抽图提示词" }), h("i", { text: "→" }), h("span", { text: "④ 交接包" })));
  if (c.error) wrap.appendChild(h("div", { class: "form-error comic-error", text: c.error }));
  if (c.loading && !c.data) wrap.appendChild(h("div", { class: "empty-note", text: "正在读取 AI 漫剧剧集…" }));
  const form = h("div", { class: "vsc-card comic-form" });
  const input = (value, placeholder, update, tag = "input") => { const el = h(tag, { class: "vsc-input", placeholder, value }); el.value = value || ""; el.addEventListener("input", () => update(el.value)); return el; };
  form.appendChild(h("div", { class: "comic-form-grid" },
    h("label", {}, h("span", { class: "side-label", text: "章节（空=最新章节；可用 1 或 1-2 或 1,3）" }), input(c.chapters, "1 或 1-2", (v) => c.chapters = v)),
    h("label", {}, h("span", { class: "side-label", text: "画幅" }), (() => { const s = h("select", { class: "vsc-select" }, ...["9:16", "16:9", "1:1"].map(x => h("option", { value: x, text: x }))); s.value = c.aspect || "9:16"; s.addEventListener("change", () => c.aspect = s.value); return s; })()),
    h("label", {}, h("span", { class: "side-label", text: "成片目标时长（秒）" }), input(String(c.duration), "60", (v) => c.duration = Number(v) || 60)),
    h("label", {}, h("span", { class: "side-label", text: "画风 / 美术指导" }), input(c.artStyle, "日系动画电影感…", (v) => c.artStyle = v)),
    h("label", { class: "comic-wide" }, h("span", { class: "side-label", text: "改编要求（可选）" }), input(c.brief, "保留原文主线；更悬疑；突出某个角色的心理…", (v) => c.brief = v))));
  const handoffLabel = h("label", { class: "comic-wide" }, h("span", { class: "side-label", text: "自动交接目录（可选；空=项目 comic/inbox；可填写即梦/TypeTale 的导入文件夹）" }), input(c.handoffDir, "例如 D:\\AI动态漫\\收件箱", (v) => { c.handoffDir = v; }));
  form.querySelector(".comic-wide").after(handoffLabel);
  const ep = c.data && c.data.episode;
  form.appendChild(h("div", { class: "comic-actions" },
    h("button", { type: "button", class: "vsc-btn", disabled: c.busy, onclick: () => runComicAction("script") }, icon("edit"), "生成中间剧本"),
    h("button", { type: "button", class: "vsc-btn secondary", disabled: c.busy || !ep || !ep.script, onclick: () => runComicAction("storyboard") }, icon("cpu"), "由剧本生成分镜+抽图提示词"),
    h("button", { type: "button", class: "vsc-btn comic-primary", disabled: c.busy, onclick: () => runComicAction("pipeline") }, icon("play"), "一键全流程" + (c.busy ? "（生成中…）" : ""))));
  wrap.appendChild(form);
  if (ep) {
    wrap.appendChild(h("div", { class: "comic-meta" }, h("b", { text: `${ep.id} · ${ep.title}` }), h("span", { text: `状态 ${ep.status} · 第 ${(ep.source.chapters || []).join("、")} 章` })));
    if (ep.script) {
      const files = c.data.export_files || {};
      wrap.appendChild(h("div", { class: "comic-export-bar" },
        h("button", { type: "button", class: "vsc-btn small secondary", onclick: () => comicExport("script-md") }, icon("export"), "导出剧本 MD"),
        h("button", { type: "button", class: "vsc-btn small secondary", onclick: () => comicExport("script-json") }, icon("json"), "剧本 JSON"),
        ep.storyboard ? h("button", { type: "button", class: "vsc-btn small secondary", onclick: () => comicExport("storyboard-csv") }, icon("export"), "导出分镜 CSV") : null,
        ep.storyboard ? h("button", { type: "button", class: "vsc-btn small secondary", onclick: () => comicExport("typetale") }, icon("book"), "导出 TypeTale 导入稿") : null,
        ep.storyboard ? h("button", { type: "button", class: "vsc-btn small secondary", onclick: () => comicExport("prompts") }, icon("export"), "导出抽图提示词") : null,
        ep.storyboard ? h("button", { type: "button", class: "vsc-btn small", onclick: () => comicExport("copy-prompt") }, icon("copy"), "复制即梦/豆包提示词") : null,
        ep.storyboard ? h("button", { type: "button", class: "vsc-btn small", onclick: () => comicExport("copy-typetale") }, icon("copy"), "复制 TypeTale 导入稿") : null));
      const details = h("details", { class: "chapter-details comic-script", open: true }, h("summary", { text: "中间剧本（可导出，后续分镜只依据它）" }));
      details.appendChild(h("pre", { class: "comic-md", text: c.data.script_markdown || "" })); wrap.appendChild(details);
    }
    if (ep.storyboard) {
      const shots = ep.storyboard.shots || [];
      const board = h("div", { class: "comic-board" });
      board.appendChild(h("div", { class: "comic-board-head" }, h("h3", { text: `分镜脚本 · ${shots.length} 镜 · ${ep.storyboard.total_duration} 秒 · ${ep.storyboard.aspect_ratio}` }), h("span", { class: "side-hint", text: "每镜提示词自包含，可直接抽图；同一画风与角色锚点贯穿全集。" })));
      for (const s of shots) {
        board.appendChild(h("div", { class: "comic-shot-card" },
          h("div", { class: "comic-shot-head" }, h("b", { text: s.id }), h("span", { class: "meta-chip", text: `${s.duration}s · ${s.shot_size} · ${s.camera}` }), h("span", { class: "side-hint", text: (s.characters || []).join("、") })),
          h("div", { class: "comic-shot-action", text: s.action || "" }),
          s.dialogue ? h("div", { class: "comic-shot-line" }, h("b", { text: s.speaker || "角色" }), "：" + s.dialogue) : null,
          s.narration ? h("small", { text: "旁白：" + s.narration }) : null,
          h("div", { class: "comic-prompt" }, h("span", { text: "生图提示词" }), h("p", { text: s.image_prompt || "" }),
            h("button", { type: "button", class: "vsc-btn small secondary", onclick: () => copyWithToast(s.image_prompt || "", `${s.id} 提示词已复制`) }, icon("copy"), "复制此镜提示词")),
          h("small", { class: "side-hint", text: "负面词：" + (s.negative_prompt || "") })));
      }
      wrap.appendChild(board);
      wrap.appendChild(h("div", { class: "comic-handoff" }, h("b", { text: "交接目录：" }), h("code", { text: (ep.exports && ep.exports.handoff_dir) || c.data.handoff_dir }),
        h("button", { type: "button", class: "vsc-btn small secondary", onclick: async () => { const dir = (ep.exports && ep.exports.handoff_dir) || c.data.handoff_dir; const err = await window.desktop?.openPath?.(dir); if (err) toast("打开目录失败：" + err, "error"); } }, icon("folder"), "打开交接目录"),
        h("p", { class: "side-hint", text: "已将 script.md、storyboard.csv、typetale_ai_import.md、prompts_jimeng.txt、prompts_doubao.txt、JSON 包写入此处。TypeTale 用「AI 导入」选 typetale_ai_import.md / storyboard.csv；即梦、豆包粘贴提示词文本或上传 CSV；剪映在 TypeTale 导出草稿后继续剪辑。" })));
    } else if (ep.script) wrap.appendChild(h("p", { class: "side-hint", text: "中间剧本已生成，可先导出阅读；点「由剧本生成分镜+抽图提示词」生成可交给 TypeTale/即梦/豆包的分镜包。" }));
  } else wrap.appendChild(h("div", { class: "empty-note", text: "还没有剧集。设置章节、画幅和画风，点「生成中间剧本」或「一键全流程」。" }));
  pane.appendChild(wrap); return pane;
}

/* ================================================================ 地形 3DGS（骰子 + 上章文本） */
function terrainTargetChapter() {
  const detail = IDE.detail;
  if (!detail) return 1;
  const latest = (detail.rounds || [])[detail.rounds.length - 1];
  const progress = chapterProgress();
  if (latest && progress.isLatest && progress.needsFork) return latest.number;
  return (detail.rounds || []).length + 1;
}

async function ensureTerrain(force = false) {
  if (!IDE.pid) return;
  const target = terrainTargetChapter();
  if (IDE.terrain.data && Number(IDE.terrain.data.target_chapter) === target && !force) { scheduleTerrainDraw(); return; }
  if (IDE.terrain.loading) return;
  IDE.terrain.loading = true; IDE.terrain.error = "";
  IDE.terrain.inspection = null;
  if (activeTab()?.kind === "terrain") renderActiveEditor();
  try {
    const [terrainData, inspectionData] = await Promise.all([
      api(`/api/projects/${encodeURIComponent(IDE.pid)}/terrain/${target}`),
      api(`/api/projects/${encodeURIComponent(IDE.pid)}/terrain/${target}/inspect`).catch(() => ({ report: null })),
    ]);
    IDE.terrain.data = terrainData;
    IDE.terrain.inspection = inspectionData && inspectionData.report ? inspectionData.report : null;
    IDE.terrain.target = target;
  } catch (err) { IDE.terrain.error = err.message; }
  IDE.terrain.loading = false;
  if (activeTab()?.kind === "terrain") renderActiveEditor();
  if (IDE.activeView === "terrain") renderSidebar();
  scheduleTerrainDraw();
}

function scheduleTerrainDraw() {
  requestAnimationFrame(() => {
    const canvas = $("#terrain-canvas");
    if (canvas && IDE.terrain.data) drawTerrainPreview(canvas, IDE.terrain.data.terrain);
  });
}

async function rerollTerrain() {
  if (!IDE.detail) return;
  const target = terrainTargetChapter();
  IDE.terrain.loading = true;
  if (activeTab()?.kind === "terrain") renderActiveEditor();
  try {
    IDE.terrain.data = await api(`/api/projects/${encodeURIComponent(IDE.pid)}/terrain/${target}/roll`, { method: "POST", body: {} });
    IDE.terrain.inspection = null;
    IDE.terrain.target = target; IDE.terrain.error = "";
    toast(`已用骰子重新生成地形：《${IDE.terrain.data.terrain.name}》`, "success");
  } catch (err) { toast("重新掷地形失败：" + err.message, "error"); }
  IDE.terrain.loading = false;
  if (activeTab()?.kind === "terrain") renderActiveEditor();
  if (IDE.activeView === "terrain") renderSidebar();
  scheduleTerrainDraw();
}

async function inspectTerrain(mode = "text") {
  if (!IDE.detail || IDE.terrain.inspecting) return;
  const target = terrainTargetChapter();
  IDE.terrain.inspecting = true; IDE.terrain.inspectMode = mode;
  if (activeTab()?.kind === "terrain") renderActiveEditor();
  try {
    const result = await api(`/api/projects/${encodeURIComponent(IDE.pid)}/terrain/${target}/inspect`, { method: "POST", body: { mode } });
    IDE.terrain.inspection = result.report;
    const verdictText = result.report.verdict === "aligned" ? "模型检查通过（aligned）" : result.report.verdict === "partial" ? "模型认为部分对齐（partial）" : result.report.verdict === "mismatch" ? "模型发现不一致（mismatch）" : "模型返回未解析";
    toast(`${verdictText}${result.report.score !== null ? " · " + result.report.score + " 分" : ""}`, result.report.verdict === "aligned" ? "success" : (result.report.verdict === "unparsed" ? "error" : "info"));
  } catch (err) {
    toast("模型检查失败：" + err.message, "error");
  }
  IDE.terrain.inspecting = false;
  if (activeTab()?.kind === "terrain") renderActiveEditor();
  if (IDE.activeView === "terrain") renderSidebar();
}

async function realignTerrain() {
  if (!IDE.detail || IDE.terrain.realigning || IDE.terrain.inspecting) return;
  if (!IDE.terrain.inspection) { toast("请先用模型检查 3DGS，拿到结论后再重新对齐", "error"); return; }
  const target = terrainTargetChapter();
  IDE.terrain.realigning = true;
  if (activeTab()?.kind === "terrain") renderActiveEditor();
  try {
    const result = await api(`/api/projects/${encodeURIComponent(IDE.pid)}/terrain/${target}/realign`, { method: "POST", body: { recheck: true } });
    IDE.terrain.data.terrain = result.terrain;
    IDE.terrain.inspection = result.report;
    if (result.recheck_error) {
      toast("已按模型结论调整文字/证据，但复核调用失败：" + result.recheck_error, "error");
    } else {
      const applied = (result.actions || []).filter((a) => ["applied", "reaffirmed", "reaffirmed"].includes(a.status) || (a.items && a.items.length)).length;
      toast(`已按模型结论重新对齐 ${(result.actions || []).length} 项；复核结果：${VERDICT_LABEL[result.report.verdict] || result.report.verdict}${result.report.score !== null && result.report.score !== undefined ? " · " + result.report.score + " 分" : ""}`, result.report.verdict === "aligned" ? "success" : "info");
    }
  } catch (err) {
    toast("按模型结论重新对齐失败：" + err.message, "error");
  }
  IDE.terrain.realigning = false;
  if (activeTab()?.kind === "terrain") renderActiveEditor();
  if (IDE.activeView === "terrain") renderSidebar();
}

const VERDICT_LABEL = { aligned: "通过", partial: "部分对齐", mismatch: "不一致", unparsed: "未解析", unclear: "待确认" };

function terrainInspectionNode(report) {
  if (!report) return null;
  const box = h("div", { class: "terrain-inspect-report" });
  box.appendChild(h("div", { class: "terrain-inspect-head" },
    h("span", { class: "terrain-verdict " + report.verdict, text: `模型结论：${VERDICT_LABEL[report.verdict] || report.verdict}` }),
    report.score !== null && report.score !== undefined ? h("span", { class: "terrain-inspect-score", text: `${report.score} / 100` }) : null,
    h("span", { class: "side-hint", text: `${report.model} · ${report.mode === "vision" ? "视觉+证据" : "文字+几何证据"} · ${report.latency_ms} ms` })));
  if (report.summary) box.appendChild(h("p", { class: "terrain-inspect-summary", text: report.summary }));
  if (!report.parsed) {
    box.appendChild(h("p", { class: "form-error", text: "检查模型没有返回可解析的 JSON；以下为原始回复，可换用更强的模型（模型中心 → 模型分工 → 3DGS 检查模型）重试。" }));
  } else {
    if ((report.findings || []).length) {
      box.appendChild(h("div", { class: "terrain-inspect-findings" }, report.findings.map((item) => h("div", { class: "terrain-finding " + item.status },
        h("span", { class: "finding-mark", text: item.status === "supported" ? "✓" : item.status === "unsupported" ? "✕" : "?" }),
        h("div", {}, h("b", { text: item.claim || "（未命名声明）" }), item.evidence ? h("p", { text: item.evidence }) : null)))));
    }
    if ((report.missing_in_geometry || []).length) box.appendChild(h("p", { class: "terrain-inspect-missing", text: "文字有、几何缺：" + report.missing_in_geometry.join("；") }));
    if ((report.missing_in_text || []).length) box.appendChild(h("p", { class: "terrain-inspect-missing", text: "几何有、文字缺：" + report.missing_in_text.join("；") }));
  }
  box.appendChild(h("details", { class: "terrain-prompt-details" }, h("summary", { text: "查看检查模型原始回复" }), h("pre", { text: report.raw_reply || "" })));
  const reportCopyText = [
    `模型审查：${VERDICT_LABEL[report.verdict] || report.verdict}${report.score !== null && report.score !== undefined ? " · " + report.score + " / 100" : ""}`,
    `模型：${report.model} · 模式：${report.mode} · 延迟：${report.latency_ms} ms · ${report.inspected_at}`,
    report.summary ? `结论：${report.summary}` : "",
    ...(report.findings || []).map((item) => `[${item.status}] ${item.claim}${item.evidence ? " :: " + item.evidence : ""}`),
    ...(report.missing_in_geometry || []).map((item) => `文字有几何缺：${item}`),
    ...(report.missing_in_text || []).map((item) => `几何有文字缺：${item}`),
    "",
    "原始回复：",
    report.raw_reply || "",
  ].filter(Boolean).join("\n");
  box.appendChild(h("div", { class: "terrain-inspect-copy-row" },
    h("button", { type: "button", class: "mini-btn", title: "复制模型结论、findings 与原始回复", onclick: () => copyWithToast(reportCopyText, "模型审查报告") }, icon("copy"), "复制模型审查报告")));
  box.appendChild(h("p", { class: "side-hint", text: `检查时间 ${report.inspected_at} · 证据包指纹 ${report.packet_sha1} · 自检分数 ${report.self_alignment_score ?? "—"}（模型未读取自检分数，独立判断）` }));
  return box;
}

function terrainRealignmentNode(terrain) {
  const r = terrain && terrain.realignment;
  if (!r) return null;
  const typeLabel = {
    added_missing_structure_to_text: "补写几何已有、文字缺失的结构", missing_text_already_present: "缺失项已存在于文字（无需重复）",
    missing_text_unmatched: "缺失项无法匹配结构（跳过）", reaffirmed_geometry_evidence: "保留原声明并补充几何核对依据",
    removed_unsupported_claims: "移除无几何承载的声明", dropped_claim_without_geometry: "移除无几何承载的声明",
    missing_geometry_found: "模型称缺失但几何实际存在（保留）",
  };
  const box = h("div", { class: "terrain-realign-box" });
  box.appendChild(h("div", { class: "terrain-realign-head" }, icon("refresh"), h("b", { text: `已按模型结论重新对齐 · 第 ${r.iteration} 轮` }),
    h("span", { class: "side-hint", text: `依据 ${r.source_report.model} 上一轮 ${VERDICT_LABEL[r.source_report.verdict] || r.source_report.verdict}${r.source_report.score !== null && r.source_report.score !== undefined ? " · " + r.source_report.score + " 分" : ""}` })));
  r.actions.forEach((action) => {
    let detail = "";
    if (action.items && action.items.length) {
      if (action.type === "reaffirmed_geometry_evidence") detail = action.items.map((x) => `${x.claim} → ${x.structure}（${x.gaussians} 高斯，bbox ${x.bbox ? x.bbox.map((v) => v.toFixed(2)).join(" ") : "—"}）`).join("；");
      else detail = action.items.map((x) => typeof x === "string" ? x : (x.claim || x.label || JSON.stringify(x))).join("；");
    } else if (action.claims) detail = action.claims.join("；");
    else if (action.label || action.item) detail = `${action.label || action.item}${action.gaussians ? " · " + action.gaussians + " 高斯" : ""}`;
    box.appendChild(h("div", { class: "terrain-realign-action " + (action.status || "") },
      h("span", { class: "realign-action-mark", text: action.status === "skipped" ? "–" : (action.status === "noop" ? "·" : "✓") }),
      h("div", {}, h("b", { text: typeLabel[action.type] || action.type }), detail ? h("p", { text: detail }) : null, action.reason ? h("small", { text: action.reason }) : null)));
  });
  if (r.recheck || r.recheck_error) {
    box.appendChild(h("div", { class: "terrain-realign-recheck" + (r.recheck ? " " + r.recheck.verdict : "") },
      r.recheck ? `复核（同模型再次审查）：${VERDICT_LABEL[r.recheck.verdict] || r.recheck.verdict}${r.recheck.score !== null && r.recheck.score !== undefined ? " · " + r.recheck.score + " 分" : ""} · ${r.recheck.model}` : `复核未完成：${r.recheck_error}`));
  }
  return box;
}

function drawTerrainPreview(canvas, terrain) {
  const points = (terrain && terrain.preview) || [];
  if (!points.length) return;
  const dpr = Math.min(2, window.devicePixelRatio || 1);
  const w = Math.max(320, canvas.clientWidth || 880), h = 380;
  canvas.width = Math.round(w * dpr); canvas.height = Math.round(h * dpr);
  const ctx = canvas.getContext("2d");
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  const bg = ctx.createLinearGradient(0, 0, 0, h);
  bg.addColorStop(0, "#0b1622"); bg.addColorStop(0.55, "#142435"); bg.addColorStop(1, "#090f17");
  ctx.fillStyle = bg; ctx.fillRect(0, 0, w, h);
  // horizon glow
  const glow = ctx.createRadialGradient(w * 0.56, h * 0.42, 4, w * 0.56, h * 0.42, w * 0.42);
  glow.addColorStop(0, "rgba(120, 180, 220, .22)"); glow.addColorStop(1, "rgba(0,0,0,0)");
  ctx.fillStyle = glow; ctx.fillRect(0, 0, w, h);
  const yaw = IDE.terrain.yaw, pitch = IDE.terrain.pitch;
  const cy = Math.cos(yaw), sy = Math.sin(yaw), cp = Math.cos(pitch), sp = Math.sin(pitch);
  const scale = Math.min(w, h) * 0.43;
  const projected = points.map((p) => {
    let x = p.x * cy - p.z * sy;
    let z = p.x * sy + p.z * cy;
    let y = p.y * cp - z * sp;
    z = p.y * sp + z * cp;
    const depth = 1.18 - z * 0.26;
    return { sx: w / 2 + x * scale / depth, sy: h * 0.58 - y * scale / depth, depth: z, r: p.r, g: p.g, b: p.b, s: p.s, o: p.o };
  }).sort((a, b) => a.depth - b.depth);
  for (const p of projected) {
    const radius = Math.max(1.6, p.s * scale * 2.4 / (1.3 - p.depth * 0.25));
    const alpha = Math.max(0.08, Math.min(0.95, p.o * (1 - Math.max(0, p.depth) * 0.35)));
    const g = ctx.createRadialGradient(p.sx, p.sy, 0, p.sx, p.sy, radius * 2);
    g.addColorStop(0, `rgba(${Math.round(p.r * 255)},${Math.round(p.g * 255)},${Math.round(p.b * 255)},${alpha})`);
    g.addColorStop(0.55, `rgba(${Math.round(p.r * 255)},${Math.round(p.g * 255)},${Math.round(p.b * 255)},${alpha * 0.45})`);
    g.addColorStop(1, "rgba(0,0,0,0)");
    ctx.fillStyle = g;
    ctx.beginPath(); ctx.arc(p.sx, p.sy, radius * 2, 0, Math.PI * 2); ctx.fill();
  }
  ctx.fillStyle = "rgba(220,235,250,.65)"; ctx.font = "11px Consolas, monospace";
  ctx.fillText(`3DGS procedural preview · ${terrain.gaussians} gaussians · rollout ${terrain.rolls?.[0]?.notation || ""}=${terrain.chosen_index}`, 12, h - 12);
  ctx.fillText("拖动旋转视角", w - 92, h - 12);
}

function buildTerrainSidebar() {
  const wrap = h("div", { class: "side-pad terrain-sidebar" });
  if (!IDE.detail) { wrap.appendChild(h("div", { class: "side-hint", text: "未打开项目。" })); return wrap; }
  const data = IDE.terrain.data;
  const terrain = data && data.terrain;
  wrap.appendChild(h("button", { type: "button", class: "vsc-btn full", onclick: () => { addSpecialTab("terrain", true); renderTabs(); renderActiveEditor(); if (!IDE.terrain.data) ensureTerrain(); } }, icon("terrain"), "打开地形 3DGS 场景"));
  wrap.appendChild(h("div", { style: "height:6px" }));
  wrap.appendChild(h("button", { type: "button", class: "vsc-btn full secondary", onclick: () => ensureTerrain(true) }, icon("refresh"), "刷新地形数据"));
  wrap.appendChild(h("div", { class: "side-sep" }));
  if (terrain) {
    wrap.appendChild(h("div", { class: "side-label", text: `第 ${data.target_chapter} 章 · 已由骰子决定的地形` }));
    wrap.appendChild(h("div", { class: "terrain-side-name", text: terrain.name }));
    wrap.appendChild(h("p", { class: "side-hint", text: terrain.summary }));
    if (terrain.alignment) {
      wrap.appendChild(h("div", { class: "terrain-align-pill " + (terrain.alignment.aligned ? "ok" : "warn") },
        icon("check"), terrain.alignment.aligned ? `文字 ↔ 几何已对齐 ${terrain.alignment.passed}/${terrain.alignment.total}` : `对齐检查 ${terrain.alignment.passed}/${terrain.alignment.total}（有未对齐项）`));
    }
    if (IDE.terrain.inspection) {
      const rep = IDE.terrain.inspection;
      wrap.appendChild(h("div", { class: "terrain-inspect-pill " + rep.verdict },
        icon("check"), `模型检查：${VERDICT_LABEL[rep.verdict] || rep.verdict}${rep.score !== null ? " · " + rep.score + " 分" : ""}`));
    }
    wrap.appendChild(h("div", { class: "side-sep" }));
    wrap.appendChild(h("div", { class: "side-label", text: "可能出现的候选地形" }));
    terrain.candidates.forEach((candidate, index) => {
      wrap.appendChild(h("div", { class: "side-pair-row" + (index + 1 === terrain.chosen_index ? " chosen" : "") }, h("span", { text: `${index + 1}. ${candidate.name}` }), h("b", { text: candidate.score ? `前文命中 ${candidate.score}` : "骰子候选" })));
    });
  wrap.appendChild(h("p", { class: "side-hint", text: `${terrain.gaussians} 个高斯点 · ${terrain.ply}。地形由上一章文本与骰子（种子/章号）决定，摘要与地标会注入本章提示词。` }));
  } else {
    wrap.appendChild(h("p", { class: "side-hint", text: IDE.terrain.error || "正在用上一章文本与骰子生成地形 3DGS…" }));
  }
  return wrap;
}

function buildTerrainPane() {
  const pane = h("div", { class: "editor-pane active" });
  const wrap = h("div", { class: "special-pane terrain-pane" });
  const state = IDE.terrain;
  const data = state.data;
  const terrain = data && data.terrain;
  wrap.appendChild(h("div", { class: "special-head" },
    h("div", {}, h("h2", { text: "地形 3DGS" }), h("p", { text: "由上一章文本与骰子生成地形，并把摘要与人物锚点注入正文。" })),
    h("div", { style: "display:flex;gap:6px;flex-wrap:wrap" },
      h("button", { type: "button", class: "vsc-btn small secondary", onclick: () => ensureTerrain(true) }, icon("refresh"), "刷新"),
      h("button", { type: "button", class: "vsc-btn small secondary", disabled: state.loading, onclick: () => rerollTerrain() }, icon("play"), "重新掷地形"),
      terrain ? h("a", { class: "vsc-btn small", href: `/api/projects/${encodeURIComponent(IDE.pid)}/terrain/${data.target_chapter}/ply`, download: `terrain-chapter-${data.target_chapter}.ply` }, icon("export"), "下载 3DGS PLY") : null,
      terrain ? h("a", { class: "vsc-btn small secondary", href: `/api/projects/${encodeURIComponent(IDE.pid)}/terrain/${data.target_chapter}/render.png`, target: "_blank", rel: "noopener" }, icon("export"), "渲染图 PNG") : null)));
  if (state.error) { wrap.appendChild(h("div", { class: "form-error", text: "地形生成失败：" + state.error })); pane.appendChild(wrap); return pane; }
  if (!data || !terrain) { wrap.appendChild(h("div", { class: "empty-note", text: state.loading ? "骰子正在决定地形并生成 3DGS 点云…" : "打开“地形 3DGS”后会自动生成候选地形。" })); pane.appendChild(wrap); return pane; }
  const layout = h("div", { class: "terrain-layout" });
  const previewCard = h("div", { class: "vsc-card terrain-preview-card" });
  previewCard.appendChild(h("div", { class: "terrain-preview-head" }, h("h4", { text: `第 ${data.target_chapter} 章 · ${terrain.name}` }), h("span", { class: "model-badge", text: data.is_next_chapter ? "下一章可能出现的地形" : "当前章节地形" })));
  const canvas = h("canvas", { id: "terrain-canvas", class: "terrain-canvas", title: "拖动旋转 3DGS 预览" });
  previewCard.appendChild(canvas);
  let dragging = false, lastX = 0, lastY = 0;
  canvas.addEventListener("pointerdown", (event) => { dragging = true; lastX = event.clientX; lastY = event.clientY; try { canvas.setPointerCapture(event.pointerId); } catch (err) { /* ignore */ } });
  canvas.addEventListener("pointermove", (event) => {
    if (!dragging) return;
    IDE.terrain.yaw += (event.clientX - lastX) * 0.008;
    IDE.terrain.pitch = Math.max(-0.2, Math.min(1.25, IDE.terrain.pitch + (event.clientY - lastY) * 0.006));
    lastX = event.clientX; lastY = event.clientY;
    drawTerrainPreview(canvas, terrain);
  });
  const stopDrag = () => { dragging = false; };
  canvas.addEventListener("pointerup", stopDrag); canvas.addEventListener("pointerleave", stopDrag);
  previewCard.appendChild(h("div", { class: "terrain-preview-foot" },
    h("span", { text: `${terrain.gaussians} 个 3D 高斯 · ${(terrain.ply_bytes / 1024).toFixed(0)} KB PLY` }),
    h("span", { text: "程序化 3DGS 数据（标准 3DGS PLY 字段，可用于 3DGS 查看器；非照片训练重建）" })));
  layout.appendChild(previewCard);
  const side = h("div", { class: "terrain-side" });
  if (terrain.alignment) {
    const align = terrain.alignment;
    const alignCard = h("div", { class: "vsc-card terrain-align-card" });
    alignCard.appendChild(h("div", { class: "model-section-head" },
      h("h4", { text: "文字摘要 ↔ 3DGS 几何对齐" }),
      h("span", { class: "terrain-align-pill " + (align.aligned ? "ok" : "warn") }, icon("check"), align.aligned ? `全部对齐 ${align.passed}/${align.total}` : `部分对齐 ${align.passed}/${align.total}`)));
    alignCard.appendChild(h("div", { class: "terrain-align-bar" }, h("i", { class: align.aligned ? "full" : "", style: `width:${Math.round((align.score || 0) * 100)}%` })));
    alignCard.appendChild(h("p", { class: "side-hint", text: "同一场景计划生成几何与文字，逐条对照实测结构 / 包围盒 / 特征计数。得分 " + Math.round((align.score || 0) * 100) + "%。" }));
    alignCard.appendChild(h("div", { class: "terrain-align-checks" },
      (align.checks || []).map((check) => h("details", { class: "terrain-align-check " + (check.ok ? "ok" : "fail") },
        h("summary", {}, h("span", { class: "align-mark", text: check.ok ? "✓" : "!" }), h("b", { text: check.claim })),
        h("p", { text: check.evidence })))));
    const inspectBox = h("div", { class: "terrain-inspect-box" });
    inspectBox.appendChild(h("div", { class: "terrain-inspect-title" }, icon("cpu"), h("b", { text: "接入模型独立检查 3DGS" })));
    inspectBox.appendChild(h("p", { class: "side-hint", text: "检查模型独立阅读摘要、提示词与实测几何证据（不读取自检分数），判断缺失、矛盾与漏写；默认本地 Llama 3.1 8B，可在模型中心改成云端 API 模型；视觉模式需多模态模型。" }));
    inspectBox.appendChild(h("div", { class: "terrain-inspect-actions" },
      h("button", { type: "button", class: "vsc-btn small", disabled: IDE.terrain.inspecting, onclick: () => inspectTerrain("text") }, icon("play"), IDE.terrain.inspecting ? (IDE.terrain.inspectMode === "vision" ? "视觉模型检查中…" : "检查模型审阅中…") : (IDE.terrain.inspection ? "重新用模型检查" : "用模型检查 3DGS")),
      h("button", { type: "button", class: "vsc-btn small", disabled: IDE.terrain.inspecting || IDE.terrain.realigning || !IDE.terrain.inspection, title: "依据最近一次模型检查结论补全文字/补充几何核对依据，并再次调用检查模型复核（本地 8B 可能需数分钟）", onclick: () => realignTerrain() }, icon("refresh"), IDE.terrain.realigning ? "重新对齐并复核中…" : "按模型结论重新对齐并复核"),
      h("button", { type: "button", class: "vsc-btn small secondary", disabled: IDE.terrain.inspecting, title: "将渲染图 PNG + 证据包发给多模态 API 模型（需在模型分工中为 inspector 配置视觉模型）", onclick: () => inspectTerrain("vision") }, "视觉模型检查"),
      h("a", { class: "vsc-btn small secondary", href: `/api/projects/${encodeURIComponent(IDE.pid)}/terrain/${data.target_chapter}/render.png`, target: "_blank", rel: "noopener" }, icon("export"), "查看渲染 PNG")));
    const realignNode = terrainRealignmentNode(IDE.terrain.data.terrain);
    if (realignNode) inspectBox.appendChild(realignNode);
    const reportNode = terrainInspectionNode(IDE.terrain.inspection);
    if (reportNode) inspectBox.appendChild(reportNode);
    alignCard.appendChild(inspectBox);
    side.appendChild(alignCard);
  }
  side.appendChild(h("div", { class: "vsc-card" }, h("h4", { text: "骰子怎么决定" }),
    h("div", { class: "terrain-candidates" }, terrain.candidates.map((candidate, index) => h("div", { class: "terrain-candidate" + (index + 1 === terrain.chosen_index ? " chosen" : "") }, h("b", { text: `${index + 1}. ${candidate.name}` }), h("span", { text: candidate.score ? `前文关键词命中 ${candidate.score}` : candidate.reason }), index + 1 === terrain.chosen_index ? h("em", { text: "← 骰子选中" }) : null))),
    h("p", { class: "side-hint", text: `候选来自上一章文本关键词（${terrain.previous_text_chars} 字，指纹 ${terrain.previous_text_sha1}）与骰子补充；1d${terrain.candidates.length}=${terrain.chosen_index} 选中。` }),
    h("div", { class: "terrain-rolls" }, terrain.rolls.map((roll) => h("span", { class: "meta-chip", text: `${roll.label} ${roll.notation}=${roll.roll}` })))));
  side.appendChild(h("div", { class: "vsc-card" },
    h("div", { class: "model-section-head" }, h("h4", { text: "本章地形摘要（已注入提示词）" }),
      h("div", { class: "terrain-copy-actions" },
        h("button", { type: "button", class: "mini-btn", title: "复制地形摘要", onclick: () => copyWithToast(terrain.summary, "地形摘要") }, icon("copy"), "复制摘要"),
        h("button", { type: "button", class: "mini-btn", title: "复制注入模型的地形提示词", onclick: () => copyWithToast(terrain.prompt, "地形提示词") }, icon("copy"), "复制提示词"),
        h("button", { type: "button", class: "mini-btn", title: "复制对齐报告 JSON", onclick: () => copyWithToast(JSON.stringify({ terrain: terrain.name, summary: terrain.summary, structures: terrain.structures, alignment: terrain.alignment, anchors: terrain.anchors }, null, 2), "对齐报告") }, icon("copy"), "复制对齐 JSON"))),
    h("p", { class: "terrain-summary", text: terrain.summary }),
    h("p", { class: "side-hint", text: `地标：${terrain.features.landmark} · 时间：${terrain.features.time_of_day} · 危险：${terrain.features.hazard}` }),
    h("details", { class: "terrain-prompt-details" }, h("summary", { text: "查看注入模型的地形提示词" }), h("pre", { text: terrain.prompt }))));
  if ((terrain.structures || []).length) {
    const roleLabel = { ground: "地面", ambient: "环境物件", landmark: "地标", hazard: "危险", inherited: "上章锚点", atmosphere: "雾层" };
    const stCard = h("div", { class: "vsc-card" }, h("h4", { text: `实际生成的几何结构（${terrain.structures.length}）` }));
    stCard.appendChild(h("div", { class: "terrain-struct-list" },
      terrain.structures.map((item) => h("div", { class: "terrain-struct-row role-" + item.role },
        h("span", { class: "struct-role", text: roleLabel[item.role] || item.role }),
        h("span", { class: "struct-label", text: item.claim || item.label }),
        h("span", { class: "struct-count", text: `${item.gaussians} 高斯` }),
        h("span", { class: "struct-bbox", title: "包围盒 [minx,miny,minz,maxx,maxy,maxz]", text: `bbox ${item.bbox ? item.bbox.map((v) => v.toFixed(2)).join(" ") : "—"}` })))));
    stCard.appendChild(h("p", { class: "side-hint", text: "这些结构就是 3DGS PLY 的实际来源；摘要中的名称/数量/地标/危险与上表逐项对应。上章文本锚点会在下一节显示是否由现有地形承载或额外继承生成。" }));
    if ((terrain.anchors || []).length) {
      stCard.appendChild(h("div", { class: "terrain-anchors" }, h("span", { class: "side-label", text: "上一章文本 → 几何锚点" }), ...terrain.anchors.map((anchor) => h("span", { class: "meta-chip " + (anchor.skipped ? "dim" : "ok"), title: anchor.satisfied_by ? `几何承载：${anchor.satisfied_by}` : anchor.reason || "", text: `${anchor.word} → ${anchor.skipped ? "未纳入(超出上限)" : anchor.satisfied_by || anchor.kind}` }))));
    }
    side.appendChild(stCard);
  }
  layout.appendChild(side);
  wrap.appendChild(layout);
  pane.appendChild(wrap);
  return pane;
}

/* ================================================================ 人物速记：代号 / 关系表 / AR(1) / 地形锚点 */
function shorthandPendingLines(data) {
  return ((data && data.pending_events) || []).map((event) => event.line || "").filter(Boolean).join("\n");
}

async function ensureShorthand(force = false) {
  if (!IDE.pid) return;
  if (IDE.shorthand.loading) return;
  if (IDE.shorthand.data && !force && !IDE.shorthand.error) { renderShorthandIfActive(); return; }
  IDE.shorthand.loading = true;
  IDE.shorthand.error = "";
  if (activeTab()?.kind === "shorthand") renderActiveEditor();
  try {
    const data = await api(`/api/projects/${encodeURIComponent(IDE.pid)}/shorthand`);
    IDE.shorthand.data = data;
    IDE.shorthand.notationText = data.notation || "";
    IDE.shorthand.eventsText = shorthandPendingLines(data);
    IDE.shorthand.error = "";
  } catch (err) {
    IDE.shorthand.error = err.message;
  }
  IDE.shorthand.loading = false;
  renderShorthandIfActive();
}

function renderShorthandIfActive() {
  if (activeTab()?.kind === "shorthand") renderActiveEditor();
  if (IDE.activeView === "shorthand") renderSidebar();
}

function applyShorthandResponse(res) {
  IDE.shorthand.data = res;
  IDE.shorthand.notationText = res.notation || "";
  IDE.shorthand.eventsText = shorthandPendingLines(res);
  IDE.shorthand.error = "";
  renderShorthandIfActive();
}

async function saveShorthandNotation() {
  if (IDE.shorthand.busy || !IDE.pid) return;
  IDE.shorthand.busy = true;
  renderShorthandIfActive();
  try {
    const res = await api(`/api/projects/${encodeURIComponent(IDE.pid)}/shorthand`, { method: "PUT", body: { notation: IDE.shorthand.notationText || "" } });
    IDE.shorthand.busy = false;
    applyShorthandResponse(res);
    const n = (res.changes || []).length;
    toast(n ? `速记表已保存并应用 ${n} 项修改（${res.changes.map((c) => c.type).filter((v, i, a) => a.indexOf(v) === i).join(" / ")}）` : "速记表已保存（未检测到数值变化）", "success");
  } catch (err) {
    IDE.shorthand.busy = false;
    toast("保存速记表失败：" + err.message, "error");
    renderShorthandIfActive();
  }
}

async function saveShorthandEvents(textOverride = null) {
  if (IDE.shorthand.busy || !IDE.pid) return;
  IDE.shorthand.busy = true;
  renderShorthandIfActive();
  try {
    const res = await api(`/api/projects/${encodeURIComponent(IDE.pid)}/shorthand/events`, { method: "POST", body: { text: textOverride == null ? (IDE.shorthand.eventsText || "") : textOverride } });
    IDE.shorthand.busy = false;
    applyShorthandResponse(res);
    const n = (res.events || []).length;
    toast(n ? `已保存 ${n} 个待发生事件；下次生成时注入提示词，并在章节提交后写入速记表` : "已清空待发生事件", "success");
  } catch (err) {
    IDE.shorthand.busy = false;
    toast("保存待发生事件失败：" + err.message, "error");
    renderShorthandIfActive();
  }
}

async function rollShorthandEvent() {
  if (IDE.shorthand.busy || !IDE.pid) return;
  IDE.shorthand.busy = true;
  renderShorthandIfActive();
  try {
    const res = await api(`/api/projects/${encodeURIComponent(IDE.pid)}/shorthand/events/roll`, { method: "POST", body: {} });
    IDE.shorthand.busy = false;
    applyShorthandResponse(res);
    const event = res.event || {};
    toast(`骰子：${(event.dice || []).join("；") || event.line}；已加入待发生事件`, "success");
  } catch (err) {
    IDE.shorthand.busy = false;
    toast("掷关系事件失败：" + err.message, "error");
    renderShorthandIfActive();
  }
}

async function autoBindShorthand() {
  if (IDE.shorthand.busy || !IDE.pid) return;
  IDE.shorthand.busy = true;
  renderShorthandIfActive();
  try {
    const res = await api(`/api/projects/${encodeURIComponent(IDE.pid)}/shorthand/bindings/auto`, { method: "POST", body: {} });
    IDE.shorthand.busy = false;
    applyShorthandResponse(res);
    toast("已按当前地形 structures 自动重新绑定人物锚点（如 A @ structures/landmark/modifier）", "success");
  } catch (err) {
    IDE.shorthand.busy = false;
    toast("自动绑定失败：" + err.message, "error");
    renderShorthandIfActive();
  }
}

function shorthandCodeLabel(data, code) {
  const name = (data.by_code || {})[code];
  return name ? `${code} ${name}` : code;
}

function buildShorthandSidebar() {
  const wrap = h("div", { class: "side-pad shorthand-sidebar" });
  if (!IDE.detail) { wrap.appendChild(h("div", { class: "side-hint", text: "未打开项目。" })); return wrap; }
  const data = IDE.shorthand.data;
  if (!data) {
    wrap.appendChild(h("div", { class: "side-hint", text: IDE.shorthand.error || "正在读取人物速记表…" }));
    wrap.appendChild(h("button", { type: "button", class: "vsc-btn full", onclick: () => { addSpecialTab("shorthand", true); renderTabs(); renderActiveEditor(); ensureShorthand(); } }, icon("hash"), "打开人物速记"));
    if (!IDE.shorthand.loading) ensureShorthand();
    return wrap;
  }
  const pending = data.pending_events || [];
  const bindings = (data.bindings || {}).current || {};
  const ar = data.ar || {};
  const anchorCount = (data.available_anchors || []).length;
  wrap.appendChild(h("div", { class: "side-stat-grid" },
    h("div", { class: "side-stat" }, h("div", { class: "sv", text: String((data.roster || []).length) }), h("div", { class: "sl", text: "人物 / 代号" })),
    h("div", { class: "side-stat" }, h("div", { class: "sv", text: String(pending.length) }), h("div", { class: "sl", text: "待发生事件" })),
    h("div", { class: "side-stat" }, h("div", { class: "sv", text: String(ar.last_total_words || 0) }), h("div", { class: "sl", text: "AR 累计字数" })),
    h("div", { class: "side-stat" }, h("div", { class: "sv", text: String(Object.keys(bindings).length) }), h("div", { class: "sl", text: "地形锚点绑定" }))));
  wrap.appendChild(h("div", { class: "sh-roster-mini" }, (data.roster || []).map((item) => h("span", { class: "sh-chip", title: `${item.name} · 首字母 ${item.initial}${item.role ? " · " + item.role : ""}` }, h("b", { text: item.code }), h("span", { text: item.name })))));
  wrap.appendChild(h("button", { type: "button", class: "vsc-btn full", onclick: () => { addSpecialTab("shorthand", true); renderTabs(); renderActiveEditor(); if (!IDE.shorthand.data) ensureShorthand(); } }, icon("hash"), "打开人物速记表"));
  wrap.appendChild(h("div", { style: "display:flex;gap:5px;margin-top:6px" },
    h("button", { type: "button", class: "vsc-btn small secondary", style: "flex:1", disabled: IDE.shorthand.busy, title: "掷 1d6 抽一条关系事件加入下一轮待发生事件", onclick: () => rollShorthandEvent() }, icon("play"), "掷骰子抽事件"),
    h("button", { type: "button", class: "vsc-btn small secondary", style: "flex:1", disabled: IDE.shorthand.busy, title: "按当前地形重新分配人物与地形锚点的绑定", onclick: () => autoBindShorthand() }, icon("refresh"), "重绑地形"),));
  wrap.appendChild(h("div", { class: "side-sep" }));
  wrap.appendChild(h("div", { class: "side-label", text: `地形锚点（第 ${data.latest_chapter || "?"} 章 · ${(data.terrain || {}).name || "未生成"}）` }));
  if (Object.keys(bindings).length) {
    for (const [code, anchor] of Object.entries(bindings)) {
      wrap.appendChild(h("div", { class: "sh-side-binding" }, h("b", { text: shorthandCodeLabel(data, code) }), h("code", { text: " @ " + anchor }), h("small", { text: (data.binding_descriptions || {})[code] || "" })));
    }
  } else {
    wrap.appendChild(h("p", { class: "side-hint", text: "还没有绑定：生成一章或点“重绑地形”，即可把人物绑到 structures/landmark/modifier 等锚点。" }));
  }
  if (pending.length) {
    wrap.appendChild(h("div", { class: "side-label", text: "下一轮待发生事件" }));
    pending.forEach((event) => wrap.appendChild(h("div", { class: "sh-pending-line", title: event.explanation || "" }, h("code", { text: event.line }), h("small", { text: event.source === "dice" ? "骰子" : "手动" }))));
  }
  wrap.appendChild(h("div", { class: "side-sep" }));
  wrap.appendChild(h("p", { class: "side-hint", text: `代号取拼音首字母，冲突顺延，26 字母用完用 AA/AB…。对称 P 同行 / H 敌对 / C 疏远；有向 T 信任 / D 伤害 / K 击杀 / R 救助（0–100，K 一次性、D/R 累计）。P/H/C/T 按字数 AR(1) 衰减（tau=${ar.tau_words || 800} 字）。` }));
  wrap.appendChild(h("p", { class: "side-hint", text: "速记表保存在 shorthand.json 与 relations_short.md；待发生事件在生成成功后写入，失败不丢失。" }));
  return wrap;
}

function buildShorthandPane() {
  const pane = h("div", { class: "editor-pane active" });
  const wrap = h("div", { class: "special-pane shorthand-pane" });
  const state = IDE.shorthand;
  const data = state.data;
  wrap.appendChild(h("div", { class: "special-head" },
    h("div", {}, h("h2", { text: "人物速记" }), h("p", { text: "字母代号、对称/有向关系、待发生事件与地形锚点；速记表随字数 AR(1) 与正文更新。" })),
    h("div", { style: "display:flex;gap:6px;flex-wrap:wrap" },
      h("button", { type: "button", class: "vsc-btn small secondary", disabled: state.busy, onclick: () => ensureShorthand(true) }, icon("refresh"), "刷新"),
      h("button", { type: "button", class: "vsc-btn small secondary", disabled: state.busy, title: "掷 1d6 抽取一条关系事件，加入下一轮待发生事件", onclick: () => rollShorthandEvent() }, icon("play"), "掷骰子抽事件"),
      h("button", { type: "button", class: "vsc-btn small secondary", disabled: state.busy, title: "按当前/下一章地形 structures 重新绑定人物锚点", onclick: () => autoBindShorthand() }, icon("refresh"), "按地形重新绑定"))));
  if (state.error) { wrap.appendChild(h("div", { class: "form-error", text: "读取人物速记表失败：" + state.error })); pane.appendChild(wrap); return pane; }
  if (!data) { wrap.appendChild(h("div", { class: "empty-note", text: state.loading ? "正在读取人物速记表…" : "速记表将在打开时自动创建。" })); pane.appendChild(wrap); return pane; }
  const byCode = data.by_code || {};
  const bindings = (data.bindings || {}).current || {};
  const bindingDesc = data.binding_descriptions || {};
  const layout = h("div", { class: "shorthand-layout" });
  const left = h("div", { class: "shorthand-col" });
  const right = h("div", { class: "shorthand-col" });

  // Roster + 人名缩写表规则 (v0.6.4): rule lives with the shorthand table and is mirrored in settings.shorthand.
  const abbrev = data.name_abbreviations || {};
  const abbrevConsoleOn = data.console_uses_abbreviations !== false;
  const rosterCodes = (data.roster || []).map((item) => item.code);
  const rosterCard = h("div", { class: "vsc-card" },
    h("div", { class: "model-section-head" }, h("h4", { text: `人名缩写表规则（${(data.roster || []).length}）` }), h("span", { class: "side-hint", text: "速记表 shorthand.json · 每个作品自动创建 · 新建角色自动同步" })),
    h("div", { class: "sh-abbrev-rule" }, h("b", { text: "规则：" }), h("span", { text: abbrev.rule || data.algorithm || "姓名拼音首字母；冲突顺延到下一个未用字母；26 个单字母用完后用 AA、AB、AC…" })),
    h("div", { class: "sh-abbrev-console" + (abbrevConsoleOn ? " on" : ""), text: abbrevConsoleOn
      ? `控制台人名：使用简写（${rosterCodes.join(" / ")}） · 例：set character ${rosterCodes[0] || "L"} role 领航员，set relation ${rosterCodes[0] || "L"} ${rosterCodes[1] || "S"} tension 72`
      : "控制台人名：使用全名（settings.shorthand.use_name_abbreviations_in_console = false；可在设定或控制台开启）" }),
    h("div", { class: "sh-roster" }, (data.roster || []).map((item) => h("div", { class: "sh-roster-item" }, h("span", { class: "sh-code", text: item.code }), h("div", {}, h("b", { text: item.name }), h("small", { text: `首字母 ${item.initial}${item.role ? " · " + item.role : ""}` }))))));
  left.appendChild(rosterCard);

  // Symmetric relations
  const symCard = h("div", { class: "vsc-card" }, h("div", { class: "model-section-head" }, h("h4", { text: "对称关系（↔）" }), h("span", { class: "side-hint", text: "P 同行（绿） · H 敌对（红） · C 冷淡/疏远（灰蓝） · 0–100" })));
  const symTable = h("div", { class: "sh-sym-list" });
  for (const [key, values] of Object.entries(data.symmetric || {})) {
    const [a, b] = key.split("|");
    const row = h("div", { class: "sh-sym-row" }, h("div", { class: "sh-pair" }, h("b", { text: shorthandCodeLabel(data, a) }), h("span", { text: "↔" }), h("b", { text: shorthandCodeLabel(data, b) })));
    for (const [code, label] of [["P", "同行"], ["H", "敌对"], ["C", "冷淡/疏远"]]) {
      const value = Number(values[code] || 0);
      row.appendChild(h("div", { class: "sh-metric metric-" + code }, h("div", { class: "sh-metric-head" }, h("span", { text: `${code} ${label}` }), h("b", { text: String(value) })), h("div", { class: "sh-bar" }, h("i", { style: `width:${Math.max(0, Math.min(100, value))}%` }))));
    }
    symTable.appendChild(row);
  }
  symCard.appendChild(symTable);
  left.appendChild(symCard);

  // Directed relations
  const dirCard = h("div", { class: "vsc-card" }, h("div", { class: "model-section-head" }, h("h4", { text: "有向关系 / 事件（→）" }), h("span", { class: "side-hint", text: "T 信任/好感（有向当前值） · D 伤害累计 · K 击杀（一次性） · R 救助累计" })));
  const dirList = h("div", { class: "sh-dir-list" });
  for (const entry of Object.values(data.directed || {})) {
    const a = entry.from, b = entry.to;
    const badges = [h("span", { class: "sh-badge t", title: "信任/好感 T", text: `T ${entry.T ?? 0}` })];
    if (Number(entry.D || 0) > 0) badges.push(h("span", { class: "sh-badge d", title: "伤害累计 D", text: `D ${entry.D}` }));
    if (entry.killed) badges.push(h("span", { class: "sh-badge k", title: `击杀（一次性${entry.kill_round ? " · 第 " + entry.kill_round + " 章" : ""}）`, text: "K 已击杀" }));
    if (Number(entry.R || 0) > 0) badges.push(h("span", { class: "sh-badge r", title: "救助累计 R", text: `R ${entry.R} ×${entry.R_count || 0}` }));
    dirList.appendChild(h("div", { class: "sh-dir-row" }, h("div", { class: "sh-dir-pair" }, h("b", { text: `${a} → ${b}` }), h("small", { text: `${byCode[a] || "?"} → ${byCode[b] || "?"}` })), h("div", { class: "sh-dir-badges" }, badges)));
  }
  dirCard.appendChild(dirList);
  left.appendChild(dirCard);

  // Terrain bindings
  const bindCard = h("div", { class: "vsc-card" }, h("div", { class: "model-section-head" }, h("h4", { text: "地形锚点绑定（A @ structures/…）" }), h("span", { class: "side-hint", text: `第 ${data.latest_chapter || "?"} 章 · ${(data.terrain || {}).name || "尚无地形"} · 可用锚点 ${(data.available_anchors || []).length}` })));
  if (Object.keys(bindings).length) {
    for (const [code, anchor] of Object.entries(bindings)) {
      bindCard.appendChild(h("div", { class: "sh-binding-row" }, h("div", { class: "sh-binding-main" }, h("b", { text: shorthandCodeLabel(data, code) }), h("code", { text: " @ " + anchor })), h("small", { text: bindingDesc[code] || anchor })));
    }
  } else {
    bindCard.appendChild(h("div", { class: "empty-note", text: "尚无绑定。生成章节时会为所有人物按地形结构自动绑定（按人物顺序：第一位→landmark/modifier，第二位→hazard，第三位→landmark，其余→ambient/inherited）；也可在速记表里手写 L @ structures/landmark/modifier 后保存。" }));
  }
  if ((data.available_anchors || []).length) {
    const anchorDetails = h("details", { class: "terrain-prompt-details" },
      h("summary", { text: "查看当前地形可用锚点" }),
      h("div", { class: "sh-anchor-list" }, (data.available_anchors || []).map((item) => h("span", { class: "sh-chip", title: `${item.detail} · ${item.gaussians} 高斯`, text: `${item.anchor} · ${item.label}` + (item.role === "landmark" ? " · " + item.detail : "") }))));
    bindCard.appendChild(anchorDetails);
  }
  bindCard.appendChild(h("p", { class: "side-hint", text: "绑定会随速记块进入导演/演员/旁白提示词：要求人物行动与所绑锚点（地标修饰、危险、环境物件）发生具体关联。手动保存的绑定在下一轮生成时生效；自动绑定按当前/下一章地形结构与骰子偏移分配。" }));
  left.appendChild(bindCard);

  // AR(1)
  const ar = data.ar || {};
  const arHist = ar.history || [];
  const lastAr = arHist[arHist.length - 1];
  const arCard = h("div", { class: "vsc-card" }, h("div", { class: "model-section-head" }, h("h4", { text: "字数 AR(1) 状态更新" }), h("span", { class: "side-hint", text: `x_t = ρ·x_{t-1} + (1-ρ)·obs_t，ρ = exp(-Δ字数 / ${ar.tau_words || 800})` })));
  arCard.appendChild(h("div", { class: "sh-ar-stats" },
    h("div", {}, h("span", { text: "累计正文字数" }), h("b", { text: String(ar.last_total_words ?? 0) })),
    h("div", {}, h("span", { text: "已更新轮次" }), h("b", { text: String(ar.last_round ?? 0) })),
    h("div", {}, h("span", { text: "最近 ρ" }), h("b", { text: lastAr ? String(lastAr.rho) : "—" })),
    h("div", {}, h("span", { text: "最近 Δ字数" }), h("b", { text: lastAr ? String(lastAr.delta_words) : "—" }))));
  arCard.appendChild(h("p", { class: "side-hint", text: "用字数代替时间：每生成/分叉新增 Δ字数，P/H/C 与有向 T 先按 ρ 保留旧状态，再按比例混入本次正文关系评估得到的 obs（来自 trust/affinity/tension）；Δ字数越多旧状态衰减越多。D 累计不衰减、K 一次性、R 累计；本轮待发生事件在 AR 之后叠加。" }));
  if (lastAr) arCard.appendChild(h("p", { class: "sh-ar-last", text: `最近：第 ${lastAr.round} 章${lastAr.fork_index ? " · 分叉 " + lastAr.fork_index : ""} · Δ=${lastAr.delta_words} 字 · ρ=${lastAr.rho} · ${lastAr.words_before}→${lastAr.words_after} 字` }));
  left.appendChild(arCard);

  // Pending events editor
  const eventsCard = h("div", { class: "vsc-card" });
  eventsCard.appendChild(h("div", { class: "model-section-head" }, h("h4", { text: `本轮待发生事件（${(data.pending_events || []).length}）` }), h("span", { class: "side-hint", text: "下次生成注入提示词；章节提交成功后写入速记表；失败不丢失" })));
  const eventsArea = h("textarea", { class: "vsc-textarea sh-events-area", id: "shorthand-events", rows: "5", spellcheck: "false", placeholder: "L -D(15)-> S\nS -R-> L\nL -K-> G\nL ↔H S(70)" });
  eventsArea.value = state.eventsText || "";
  eventsArea.addEventListener("input", () => { IDE.shorthand.eventsText = eventsArea.value; });
  eventsCard.appendChild(eventsArea);
  eventsCard.appendChild(h("div", { class: "sh-actions" },
    h("button", { type: "button", class: "vsc-btn small", disabled: state.busy, onclick: () => saveShorthandEvents() }, icon("save"), "保存待发生事件"),
    h("button", { type: "button", class: "vsc-btn small secondary", disabled: state.busy, onclick: () => rollShorthandEvent() }, icon("play"), "掷骰子抽事件"),
    h("button", { type: "button", class: "vsc-btn small secondary", disabled: state.busy, onclick: () => { IDE.shorthand.eventsText = ""; saveShorthandEvents(""); } }, "清空")));
  eventsCard.appendChild(h("p", { class: "side-hint", text: "事件语义：D 伤害=累计加 value（0–100 截断）；R 救助=累计加 value（省略数值默认 50）；T=设为 value；K=一次性击杀（省略数值 100，重复 K 忽略）；对称事件 ↔P/↔H/↔C = 设为 value。每行一个事件，也支持分号分隔。" }));
  if ((data.pending_events || []).length) {
    const pendingList = h("div", { class: "sh-pending-list" });
    for (const event of data.pending_events || []) {
      const detail = (event.explanation || "") + ((event.dice || []).length ? "（" + event.dice.join("；") + "）" : "");
      pendingList.appendChild(h("div", { class: "sh-pending-item" },
        h("code", { text: event.line }),
        h("span", { class: "sh-badge " + (event.source === "dice" ? "t" : "r"), text: event.source === "dice" ? "骰子" : "手动" }),
        h("p", { text: detail })));
    }
    eventsCard.appendChild(pendingList);
  }
  right.appendChild(eventsCard);

  // Notation editor
  const notationCard = h("div", { class: "vsc-card" });
  notationCard.appendChild(h("div", { class: "model-section-head" }, h("h4", { text: "速记表全文（可直接编辑/粘贴）" }), h("span", { class: "side-hint", text: "保存后写回 shorthand.json 与 relations_short.md；[人物] 行只读，改 [对称关系]/[有向关系/事件]/[地形锚点]" })));
  const notationArea = h("textarea", { class: "vsc-textarea sh-notation-area", id: "shorthand-notation", rows: "26", spellcheck: "false", "aria-label": "人物速记表" });
  notationArea.value = state.notationText || "";
  notationArea.addEventListener("input", () => { IDE.shorthand.notationText = notationArea.value; });
  notationCard.appendChild(notationArea);
  notationCard.appendChild(h("div", { class: "sh-actions" },
    h("button", { type: "button", class: "vsc-btn small", disabled: state.busy, onclick: () => saveShorthandNotation() }, icon("save"), state.busy ? "处理中…" : "保存速记表"),
    h("button", { type: "button", class: "vsc-btn small secondary", disabled: state.busy, onclick: () => copyWithToast(IDE.shorthand.notationText || "", "速记表全文") }, icon("copy"), "复制速记表"),
    h("button", { type: "button", class: "vsc-btn small secondary", disabled: state.busy, onclick: () => ensureShorthand(true) }, "重新载入")));
  notationCard.appendChild(h("p", { class: "side-hint", text: "示例：L ↔P S(70)（同行）、L ↔H S(30)（敌对）、L ↔C S(50)（冷淡疏远）、L -D(15)-> S（伤害累计值设为15）、L -K-> G（击杀，一次性）、B -R-> L（救助累计+50）、L -T(60)-> S（信任好感设为60）、L @ structures/landmark/modifier。保存速记表修改的是“当前累计状态”；单次增减请写进上方“待发生事件”。" }));
  right.appendChild(notationCard);

  layout.appendChild(left);
  layout.appendChild(right);
  wrap.appendChild(layout);
  pane.appendChild(wrap);
  return pane;
}

/* ================================================================ activity/view switching */
async function activateView(view) {
  if (!["explorer", "write", "library", "search", "relations", "memory", "timing", "models", "terrain", "shorthand", "settings"].includes(view)) return;
  IDE.activeView = view;
  IDE.sidebarVisible = true;
  renderActivityBar();
  updateLayoutClasses();
  if (["relations", "memory", "timing", "models", "terrain", "shorthand"].includes(view)) {
    if (!IDE.detail) { toast("请先打开一个项目", "error"); return; }
    addSpecialTab(view, true);
    renderTabs(); renderSidebar(); renderActiveEditor();
    if (view === "memory") ensureMemoryListing();
    if (view === "models") { ensureModelsCenter(); ensureRuntimeModels(); ensureLocalModels(); }
    if (view === "terrain") ensureTerrain();
    if (view === "shorthand") ensureShorthand();
    return;
  }
  if (view === "settings") {
    if (!IDE.detail) { toast("请先打开一个项目", "error"); return; }
    renderSidebar();
    if (activeTab()?.kind !== "file" || !EDITABLE_FILES.includes(activeTab().file)) await openFileTab("settings.json", true);
    return;
  }
  if (view === "search") {
    renderSidebar();
    setTimeout(() => { const input = $("#search-input"); if (input) input.focus(); }, 0);
    return;
  }
  if (view === "library") {
    await refreshLibraryState();
    renderSidebar();
    return;
  }
  renderSidebar();
}

async function openProjectFromSidebar(pid) {
  if (pid === IDE.pid) {
    if (IDE.activeView !== "explorer") { IDE.activeView = "explorer"; renderSidebar(); }
    if (IDE.detail && IDE.detail.rounds.length) { addChapterTab(IDE.detail.rounds[IDE.detail.rounds.length - 1].number, true); renderTabs(); renderActiveEditor(); renderSidebar(); }
    return;
  }
  const ok = await loadProject(pid, { resetTabs: true });
  if (ok) { IDE.activeView = "explorer"; renderEverything(); }
}

async function refreshCurrentDetail() {
  if (!IDE.pid) return;
  try {
    IDE.detail = await api(`/api/projects/${encodeURIComponent(IDE.pid)}`);
    if (activeTab()?.kind === "welcome") renderActiveEditor();
    renderStatusbar();
  } catch (err) { /* project may have been archived */ }
}

async function toggleFavorite(item) {
  try {
    const response = await api(`/api/projects/${encodeURIComponent(item.id)}/meta`, { method: "PUT", body: { favorite: !item.favorite } });
    applyLibrary(response.library);
    if (IDE.activeView === "library") renderSidebar();
    toast(item.favorite ? `已取消收藏《${item.title}》` : `已收藏《${item.title}》`);
  } catch (err) { toast("更新收藏失败：" + err.message, "error"); }
}

/* ================================================================ generation & bottom panel */
function buildOverrides() {
  if (!IDE.controls.manual) return {};
  const out = {};
  // In-chapter forks keep the chapter's event/outcome; only the branch die applies.
  const map = needsChapterFork()
    ? { branch: IDE.controls.branch }
    : { event_category: IDE.controls.category, event_card: IDE.controls.card, outcome: IDE.controls.outcome, branch: IDE.controls.branch };
  for (const [key, value] of Object.entries(map)) if (value !== "" && value !== null && value !== undefined) out[key] = parseInt(value, 10);
  return out;
}

function buildRelationOverrides() {
  const result = {};
  for (const [pair, dims] of Object.entries(IDE.controls.relationDeltas || {})) {
    const clean = {};
    for (const dim of ["trust", "affinity", "tension"]) {
      const raw = dims[dim];
      if (raw === "" || raw === null || raw === undefined) continue;
      const number = parseInt(raw, 10);
      if (!Number.isNaN(number) && number !== 0) clean[dim] = Math.max(-100, Math.min(100, number));
    }
    if (Object.keys(clean).length) result[pair] = clean;
  }
  return result;
}

function relationMatrixTemplate() {
  const detail = IDE.detail;
  const names = (detail?.characters || []).map((item) => item.name);
  const lines = [
    "# 关系变化矩阵：单元格 = 信任/好感/张力（+增加 / -减少 / 0不变）",
    "# 只需填写上三角（行角色 → 列角色），对角线填 0，下三角留空；也可使用长表 from,to,trust,affinity,tension",
    "角色," + names.join(","),
  ];
  names.forEach((a, i) => {
    const cells = names.map((b, j) => (i === j ? "0" : (j > i ? "+10/0/+5" : "")));
    lines.push(a + "," + cells.join(","));
  });
  return lines.join("\n");
}

function openRelationMatrixModal() {
  const area = h("textarea", { id: "relation-matrix-text", class: "vsc-textarea", rows: "12", spellcheck: "false", style: "font-family:var(--mono);font-size:12px;white-space:pre;min-height:220px" });
  area.value = relationMatrixTemplate();
  const errorBox = h("div", { class: "form-error hidden" });
  const submit = h("button", { type: "submit", class: "vsc-btn", text: "解析并填入关系变化" });
  const form = h("form", { class: "modal-form" },
    h("div", { class: "meta-preview" }, "以矩阵方式批量导入本次生成要体现的", h("b", { text: "人工关系变化" }), "。单元格支持三值 `+10/-5/+8`（信任/好感/张力），或 `信任+10 好感-5 张力+8`；只读取上三角。也可粘贴长表：`林雾,沈砚,10,-5,8`。"),
    fieldBlock("关系变化矩阵（CSV / TSV / JSON）", area, "示例中的 +10/0/+5 只是模板占位，请改成你希望本次剧情发生的变化量（-100..100），或把不需要的行/格清零。导入后可在“手动关系变化”里继续微调。", "relation-matrix-text"),
    errorBox,
    h("div", { class: "modal-actions" }, modalCancel(), submit));
  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    if (IDE.modalBusy) return;
    errorBox.classList.add("hidden");
    IDE.modalBusy = true; submit.disabled = true; submit.textContent = "正在解析…";
    try {
      const result = await api(`/api/projects/${encodeURIComponent(IDE.pid)}/relations/parse-matrix`, { method: "POST", body: { text: area.value } });
      IDE.controls.relationDeltas = result.overrides || {};
      IDE.modalBusy = false; closeModal();
      IDE.activeView = "write"; IDE.sidebarVisible = true;
      renderSidebar();
      toast(`已导入 ${result.count} 对关系变化；点击“生成”后它们会同时进入提示词并写入关系记录`, "success");
    } catch (err) {
      IDE.modalBusy = false; submit.disabled = false; submit.textContent = "解析并填入关系变化";
      errorBox.textContent = err.message; errorBox.classList.remove("hidden");
    }
  });
  openModal("RELATION MATRIX // 人工关系变化", "以矩阵导入关系变化", form);
}

/* ------ per-project background jobs: generation, queue, reattach, deferred archive ------ */
function jobsForProject(pid) {
  return Object.values(IDE.jobs || {}).filter((job) => job.pid === pid && !job.done);
}

function syncGenerationState() {
  const jobs = jobsForProject(IDE.pid);
  const active = jobs.find((job) => !job.queued) || null;
  IDE.generating = Boolean(active);
  IDE.jobId = active ? active.id : null;
  IDE.lastProgress = active ? (active.lastProgress || "") : "";
}

async function refreshLibraryOnly() {
  try {
    const library = await api("/api/library");
    applyLibrary(library);
    if (IDE.activeView === "explorer" || IDE.activeView === "library") renderSidebar();
  } catch (err) { /* keep previous */ }
}

function registerJob(meta) {
  let job = IDE.jobs[meta.id];
  if (job && !job.done) return job;
  job = {
    id: meta.id, pid: meta.pid, url: meta.url, queued: Boolean(meta.queued), started: false, done: false,
    lastProgress: meta.queued ? "排队中…" : "", number: meta.number || null, fork: Boolean(meta.fork), es: null,
    consoleOrigin: Boolean(meta.consoleOrigin),
  };
  IDE.jobs[meta.id] = job;
  connectJobEvents(job);
  return job;
}

async function restoreGenerationJobs(pid) {
  if (!pid) return;
  try {
    const state = await api(`/api/projects/${encodeURIComponent(pid)}/generation`);
    if (IDE.pid !== pid) return;
    const metas = [];
    if (state.active) metas.push({ ...state.active, queued: false });
    for (const item of state.queued || []) metas.push({ ...item, queued: true });
    let changed = false;
    for (const meta of metas) {
      const existing = IDE.jobs[meta.id];
      if (existing && !existing.done) {
        // Reconnect the SSE replay so the stream panel is rebuilt after switching projects/pages.
        try { if (existing.es) existing.es.close(); } catch (err) { /* ignore */ }
        existing.es = null;
        connectJobEvents(existing);
      } else {
        const job = registerJob({ id: meta.id, pid, url: meta.events_url, queued: meta.queued, number: meta.number, fork: meta.fork });
        if (!meta.queued) job.lastProgress = job.lastProgress || "正在恢复生成进度…";
      }
      changed = true;
    }
    if (changed) {
      syncGenerationState();
      if (IDE.activeView === "write") renderSidebar();
      renderStatusbar();
    }
  } catch (err) { /* older backend or project archived: no jobs to restore */ }
}

async function handleDeferredArchive(pid, archiveId, doneEvent, wasCurrent) {
  try {
    if (doneEvent && doneEvent.deferred && doneEvent.deferred.library) applyLibrary(doneEvent.deferred.library);
    else await refreshLibraryState();
    addOutput(`已按归档队列完成归档：${archiveId}`);
    if (wasCurrent && IDE.pid === pid) {
      const nextProject = (IDE.projects || []).find((item) => item.id !== pid) || null;
      if (nextProject) {
        await loadProject(nextProject.id, { resetTabs: true, silent: true });
        toast(`生成完成，已按归档队列归档；已切换到《${nextProject.title}》`, "success");
      } else {
        IDE.pid = null; IDE.detail = null;
        renderNoProject();
        renderEverything();
        toast("生成完成，已按归档队列归档；暂无其他项目", "success");
      }
    } else {
      toast(`后台项目已归档：${archiveId}`, "success");
      if (IDE.activeView === "explorer" || IDE.activeView === "library") renderSidebar();
    }
  } catch (err) {
    addProblem("刷新归档后状态失败：" + err.message);
    toast("刷新归档后状态失败：" + err.message, "error");
  }
}

async function triggerGenerate() {
  if (!IDE.detail || !IDE.pid) { toast("请先打开一个项目", "error"); return; }
  const pid = IDE.pid;
  const existing = jobsForProject(pid);
  const activeJob = existing.find((job) => !job.queued) || null;
  const queuedCount = existing.filter((job) => job.queued).length;
  if (queuedCount >= 1) { toast("已有一个排队任务；可等它开始后再排队，或先处理其他内容", "error"); return; }
  IDE.activeView = "write";
  IDE.sidebarVisible = true;
  setPanelVisible(true);
  setPanelTab("stream");
  const overrides = buildOverrides();
  const relationOverrides = buildRelationOverrides();
  const progress = chapterProgress();
  const fork = progress.hasChapter && progress.isLatest && progress.needsFork;
  const manualText = Object.keys(overrides).length ? " · 手动骰子 " + JSON.stringify(overrides) : " · 骰子全自动";
  const relationText = Object.keys(relationOverrides).length ? ` · 人工关系变化 ${JSON.stringify(relationOverrides)}` : "";
  if (!activeJob) {
    IDE.activePhase = null;
    IDE.lastProgress = "";
    resetStreamLog();
    addOutput(fork
      ? `开始第 ${progress.number} 章 · 剧情分叉续写（当前 ${progress.chars}/${progress.target} 字，新字数只计入本章）${manualText}${relationText}`
      : `开始生成第 ${progress.next} 章（目标 ${progress.target} 字）${manualText}${relationText}`);
  } else {
    appendStreamSystem("<b>已排队下一次生成</b>：当前任务完成后自动开始；期间可以继续编辑、查看其他页面或切换项目。");
    addOutput("已排队下一次生成：当前任务完成后自动开始。");
  }
  syncGenerationState();
  renderSidebar();
  markDirtyState();
  try {
    const response = await api(`/api/projects/${encodeURIComponent(pid)}/generate`, {
      method: "POST",
      body: { note: IDE.controls.note.trim(), overrides, relation_overrides: relationOverrides },
    });
    registerJob({ id: response.job_id, pid, url: response.events_url, queued: Boolean(response.queued), number: response.number, fork });
    syncGenerationState();
    if (!IDE.runtimeModels.data || !(IDE.runtimeModels.data.llm || {}).ready) ensureRuntimeModels(true);
    renderSidebar();
    markDirtyState();
    if (response.queued) toast("已排队：当前生成结束后自动开始下一轮（可继续编辑或切换作品）", "success");
    renderStatusbar();
  } catch (err) {
    syncGenerationState();
    addProblem("生成请求失败：" + err.message);
    addOutput("生成请求失败：" + err.message, "error");
    appendStreamSystem("<b>出错：</b>" + escapeHtml(err.message));
    toast("生成失败：" + err.message, "error");
    renderSidebar(); markDirtyState();
  }
}

function connectJobEvents(job) {
  if (job.es) { try { job.es.close(); } catch (err) { /* ignore */ } }
  const es = new EventSource(job.url);
  job.es = es;
  es.onmessage = (event) => {
    let ev;
    try { ev = JSON.parse(event.data); } catch (err) { return; }
    handleJobEvent(ev, job);
    if (ev.type === "done" || ev.type === "error") { try { es.close(); } catch (err) { /* ignore */ } if (job.es === es) job.es = null; }
  };
  es.onerror = () => { /* EventSource retries while job is running; done/error closes above. */ };
}

function resetStreamLog() {
  const log = $("#stream-log");
  log.replaceChildren(h("div", { class: "stream-empty", text: "等待第一枚 token…（模型处理提示词时可能需要一些时间）" }));
  IDE.activePhase = null;
}

function appendStreamSystem(htmlText) {
  const log = $("#stream-log");
  const empty = $(".stream-empty", log);
  if (empty) empty.remove();
  const line = h("div", { class: "stream-system" });
  line.innerHTML = htmlText;
  log.appendChild(line);
  log.scrollTop = log.scrollHeight;
}

async function handleJobEvent(ev, job) {
  if (!job) return;
  const pid = job.pid;
  const isCurrent = pid === IDE.pid;
  const removeJob = () => {
    job.done = true; job.queued = false; job.lastProgress = "";
    try { if (job.es) job.es.close(); } catch (err) { /* ignore */ }
    delete IDE.jobs[job.id];
    syncGenerationState();
  };
  const log = $("#stream-log");
  if (ev.type === "start") {
    const wasQueued = Boolean(job.queued);
    job.started = true; job.queued = false; job.number = ev.round || job.number; job.fork = Boolean(ev.fork);
    job.lastProgress = "";
    consoleAppend(`[生成] 第 ${ev.round} 章${ev.fork ? " · 剧情分叉续写" : "（新章）"}开始${ev.note ? " · 导演指示：" + ev.note : ""}`, "system");
    if (!isCurrent) { job.lastProgress = `第 ${ev.round} 章正在生成…`; refreshLibraryOnly(); return; }
    resetStreamLog();
    IDE.activePhase = null;
    IDE.lastProgress = "";
    if (ev.fork) {
      appendStreamSystem(`<b>第 ${ev.round} 章 · 剧情分叉续写</b> 开始：本章 ${ev.chars_before}/${ev.target_chars} 字 · 新字数只计入本章${ev.note ? " · 导演指示：" + escapeHtml(ev.note) : ""}`);
    } else {
      appendStreamSystem(`<b>第 ${ev.round} 章</b> 开始生成（目标 ${ev.target_chars} 字）${ev.note ? " · 导演指示：" + escapeHtml(ev.note) : ""}`);
    }
    if (!job.consoleOrigin) { IDE.panelVisible = true; IDE.panelTab = "stream"; }
    syncGenerationState(); updateLayoutClasses(); renderPanelTabs(); renderSidebar(); renderStatusbar();
    if (!IDE.runtimeModels.data || !(IDE.runtimeModels.data.llm || {}).ready) ensureRuntimeModels(true);
    if (wasQueued) toast(`排队任务已开始：第 ${ev.round} 章`, "success");
    return;
  }
  if (ev.type === "progress") {
    job.lastProgress = ev.message || "";
    if (job.lastProgress) consoleAppend("  · " + job.lastProgress, "dim");
    if (!isCurrent) return;
    IDE.lastProgress = job.lastProgress;
    addOutput(ev.message);
    appendStreamSystem("· " + escapeHtml(ev.message));
    const side = $("#side-progress");
    if (side) side.textContent = ev.message;
    if (/模型|向量|llama|bge/i.test(ev.message || "") && (!IDE.runtimeModels.data || !(IDE.runtimeModels.data.llm || {}).ready)) ensureRuntimeModels(true);
    return;
  }
  if (ev.type === "phase_start") {
    if (!isCurrent) return;
    const empty = $(".stream-empty", log);
    if (empty) empty.remove();
    const stateNode = h("span", { class: "phase-state", text: "生成中…" });
    const body = h("div", { class: "phase-body" });
    const foot = h("div", { class: "phase-foot hidden" });
    const block = h("div", { class: "phase-block" }, h("div", { class: "phase-head" }, h("span", { text: ev.label || ev.phase }), stateNode), body, foot);
    log.appendChild(block);
    IDE.activePhase = { block, body, stateNode, foot, startedAt: performance.now(), label: ev.label || ev.phase };
    log.scrollTop = log.scrollHeight;
    return;
  }
  if (ev.type === "token") {
    if (!isCurrent) return;
    const active = IDE.activePhase;
    if (!active) return;
    active.body.textContent += ev.delta || "";
    log.scrollTop = log.scrollHeight;
    return;
  }
  if (ev.type === "phase_end") {
    if (!isCurrent) return;
    const active = IDE.activePhase;
    if (!active) return;
    const seconds = (performance.now() - active.startedAt) / 1000;
    if (typeof ev.text === "string" && ev.text.trim()) active.body.textContent = ev.text;
    active.block.classList.add("done");
    active.stateNode.textContent = "完成";
    active.foot.classList.remove("hidden");
    const m = ev.metrics || {};
    const bits = [`${seconds.toFixed(1)}s`];
    if (m.completion_tokens) bits.push(`${m.completion_tokens} tok`);
    if (m.tokens_per_second) bits.push(`${Number(m.tokens_per_second).toFixed(1)} tok/s`);
    if (m.prompt_tokens) bits.push(`输入 ${m.prompt_tokens} tok`);
    if (m.model) bits.push(m.model);
    active.foot.textContent = bits.join(" · ");
    IDE.activePhase = null;
    log.scrollTop = log.scrollHeight;
    return;
  }
  if (ev.type === "phase_error") {
    if (!isCurrent) return;
    const active = IDE.activePhase;
    if (active) { active.block.classList.add("error"); active.stateNode.textContent = "出错"; active.body.textContent += `\n[${ev.message || "阶段出错"}]`; }
    IDE.activePhase = null;
    addProblem("模型阶段出错：" + (ev.message || "未知错误"));
    return;
  }
  if (ev.type === "round_done") {
    consoleAppend(`[保存] 第 ${ev.record.number} 章正文（${String(ev.record.prose || "").replace(/\s/g, "").length} 字）已保存，正在更新关系/摘要/记忆…`, "system");
    if (!isCurrent) return;
    appendStreamSystem(`<b>第 ${ev.record.number} 章</b> 正文已保存，正在更新人物关系、前情摘要与长期记忆…`);
    addOutput(`第 ${ev.record.number} 章正文已提交（${String(ev.record.prose || "").replace(/\s/g, "").length} 字）`);
    return;
  }
  if (ev.type === "fork_done") {
    const forkAction = ev.action || {};
    consoleAppend(`[分叉] 第 ${ev.record.number} 章 · 续入 +${forkAction.chars_added || 0} 字 → 本章 ${forkAction.chars_total || "?"}/${forkAction.target_chars || "?"} 字${forkAction.complete ? "（已写满）" : ""}`, "system");
    if (!isCurrent) return;
    const action = ev.action || {};
    const complete = Boolean(action.complete);
    appendStreamSystem(`<b>第 ${ev.record.number} 章 · 剧情分叉 ${action.fork_index || ""} 已续入本章</b>：+${action.chars_added || 0} 字，本章共 ${action.chars_total || "?"}/${action.target_chars || "?"} 字${complete ? "（已写满）" : "（未满，可继续剧情分叉）"}`);
    addOutput(`第 ${ev.record.number} 章剧情分叉 ${action.fork_index || ""} 已续入 +${action.chars_added || 0} 字（本章 ${action.chars_total || "?"}/${action.target_chars || "?"} 字，不计入下一章）`);
    return;
  }
  if (ev.type === "done") {
    const archivedId = ev.deferred && ev.deferred.archive ? ev.deferred.archive : null;
    consoleAppend(`[完成] 第 ${ev.number} 章${ev.fork ? " · 剧情分叉" : ""}已保存${ev.action && ev.action.chars_total ? `（本章 ${ev.action.chars_total}/${ev.action.target_chars || "?"} 字）` : ""}${archivedId ? "；已按队列归档" : ""}。`, "success");
    removeJob();
    ensureRuntimeModels(true);
    if (!isCurrent) {
      if (archivedId) { await handleDeferredArchive(pid, archivedId, ev, false); }
      else {
        const projectTitle = ((IDE.projects || []).find((item) => item.id === pid) || {}).title || pid;
        addOutput(`后台生成完成：《${projectTitle}》第 ${ev.number} 章已保存。`);
        toast(`后台生成完成：《${projectTitle}》第 ${ev.number} 章${ev.fork ? "剧情分叉" : ""}已保存`, "success");
        await refreshLibraryOnly();
        if (IDE.activeView === "explorer" || IDE.activeView === "library" || IDE.activeView === "write") renderSidebar();
        renderStatusbar();
      }
      return;
    }
    IDE.activePhase = null;
    if (archivedId) {
      appendStreamSystem(`<b>生成完成，已按归档队列归档</b>：${escapeHtml(archivedId)}`);
      addOutput("已按归档队列完成归档：" + archivedId);
      await handleDeferredArchive(pid, archivedId, ev, true);
      return;
    }
    if (ev.fork) {
      appendStreamSystem(`<b>剧情分叉续写完成</b>：新字数已计入第 ${ev.number} 章，关系数值与向量记忆已更新${ev.action && ev.action.complete ? "；本章已写满，可生成下一章。" : "；本章尚未写满，可继续剧情分叉。"}`);
    } else {
      appendStreamSystem("<b>本轮全部完成</b>：正文、骰子记录、关系数值、向量记忆均已保存。");
    }
    if (ev.merge_report) appendStreamSystem("已合并生成期间的手工修改：章节 / 设定 / 速记 / 记忆向量 / 辅助文件。");
    addOutput("本轮生成完成。");
    IDE.lastProgress = "";
    syncGenerationState();
    renderSidebar();
    renderStatusbar();
    await refreshAfterDone(ev);
    return;
  }
  if (ev.type === "error") {
    const archivedId = ev.deferred && ev.deferred.archive ? ev.deferred.archive : null;
    consoleAppend("[失败] " + (ev.message || "生成失败"), "error");
    removeJob();
    ensureRuntimeModels(true);
    if (!isCurrent) {
      const projectTitle = ((IDE.projects || []).find((item) => item.id === pid) || {}).title || pid;
      addOutput(`后台生成失败：《${projectTitle}》${ev.message || "未知错误"}`, "error");
      toast(`后台生成失败：《${projectTitle}》${ev.message || "未知错误"}`, "error");
      await refreshLibraryOnly();
      if (archivedId) await handleDeferredArchive(pid, archivedId, ev, false);
      return;
    }
    IDE.activePhase = null;
    appendStreamSystem("<b>出错：</b>" + escapeHtml(ev.message || "生成失败"));
    addOutput("生成失败：" + (ev.message || "未知错误"), "error");
    addProblem("生成失败：" + (ev.message || "未知错误"));
    toast("生成失败：" + (ev.message || "未知错误"), "error");
    renderSidebar(); renderStatusbar(); markDirtyState();
    if (archivedId) await handleDeferredArchive(pid, archivedId, ev, true);
    else await refreshAfterDone(null);
  }
}

function escapeHtml(value) {
  return String(value ?? "").replace(/[&<>"']/g, (ch) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[ch]));
}

async function refreshAfterDone(doneEvent = null) {
  if (!IDE.pid) return;
  try {
    const prevActive = activeTab();
    const keepFile = Boolean((prevActive && prevActive.kind === "file" && prevActive.dirty) || (IDE.chapterEdit && IDE.chapterEdit.dirty));
    const [detail, library] = await Promise.all([api(`/api/projects/${encodeURIComponent(IDE.pid)}`), api("/api/library")]);
    IDE.detail = detail;
    IDE.library = library;
    IDE.projects = library.projects || [];
    const action = doneEvent && doneEvent.action ? doneEvent.action : null;
    const isFork = Boolean(doneEvent && (doneEvent.fork || (action && action.kind === "fork")));
    if (action) {
      IDE.controls.relationDeltas = {};
      IDE.shorthand.data = null;
      IDE.terrain.data = null;
      IDE.terrain.inspection = null;
      if (!keepFile && action.number) addChapterTab(action.number, true);
      const target = action.target_chars || detail.chapter_target_chars || 2000;
      if (isFork) {
        toast(
          `第 ${action.number} 章已续入 +${action.chars_added || 0} 字：本章 ${action.chars_total || 0}/${target} 字${action.complete ? "（已写满，可生成下一章）" : "（未满，可继续剧情分叉）"}`,
          "success",
        );
      } else {
        toast(
          `第 ${action.number} 章已保存：${action.chars_total || 0}/${target} 字${action.complete ? "" : "（未满，可剧情分叉续写）"}；关系与长期记忆已自动更新`,
          "success",
        );
      }
    }
    renderEverything();
    if (activeTab()?.kind === "shorthand") ensureShorthand();
    else if (activeTab()?.kind === "terrain") ensureTerrain();
  } catch (err) {
    addProblem("刷新生成结果失败：" + err.message);
    toast("刷新项目数据失败：" + err.message, "error");
  }
}

function setPanelVisible(visible) {
  IDE.panelVisible = Boolean(visible);
  updateLayoutClasses();
}

function setPanelTab(tab) {
  IDE.panelTab = tab;
  renderPanelTabs();
  if (tab === "output") renderOutput();
  if (tab === "problems") renderProblems();
  if (tab === "console") { consoleInit(); ensureConsoleSchema(); renderConsole(); setTimeout(() => { const input = $("#console-input"); if (input) { try { input.focus(); } catch (err) { /* ignore */ } } }, 0); }
}

function renderPanelTabs() {
  $$(".panel-tab").forEach((button) => button.classList.toggle("active", button.dataset.panel === IDE.panelTab));
  $$(".panel-pane").forEach((pane) => pane.classList.toggle("active", pane.id === "panel-" + IDE.panelTab));
  const badge = $("#problems-count");
  badge.textContent = String(IDE.problems.length);
  badge.style.background = IDE.problems.length ? "#8b1d13" : "#4d4d4d";
  updateLayoutClasses();
}

function addOutput(text, type = "info") {
  IDE.outputLines.push({ time: formatTime(), text: String(text ?? ""), type });
  if (IDE.outputLines.length > 600) IDE.outputLines.splice(0, IDE.outputLines.length - 600);
  renderOutput();
}

function renderOutput() {
  const box = $("#output-log");
  if (!box) return;
  box.replaceChildren();
  if (!IDE.outputLines.length) { box.appendChild(h("div", { class: "output-empty", text: "暂无输出。生成进度与系统消息会显示在这里。" })); return; }
  for (const line of IDE.outputLines) {
    box.appendChild(h("div", { class: "output-line" + (line.type === "error" ? " error" : "") }, h("span", { class: "log-time", text: `[${line.time}]` }), line.text));
  }
  box.scrollTop = box.scrollHeight;
}

function addProblem(message, type = "error") {
  IDE.problems.unshift({ time: formatTime(), message: String(message || ""), type });
  if (IDE.problems.length > 200) IDE.problems.length = 200;
  renderProblems();
}

function renderProblems() {
  const box = $("#problems-log");
  if (!box) return;
  box.replaceChildren();
  const badge = $("#problems-count");
  if (badge) { badge.textContent = String(IDE.problems.length); badge.style.background = IDE.problems.length ? "#8b1d13" : "#4d4d4d"; }
  if (!IDE.problems.length) { box.appendChild(h("div", { class: "output-empty", text: "没有问题。模型或校验的错误会汇总到这里。" })); return; }
  for (const item of IDE.problems) {
    box.appendChild(h("div", { class: "problems-item" + (item.type === "warning" ? " warning" : "") }, icon(item.type === "warning" ? "warning" : "error"), h("span", { style: "color:#8a8a8a;font-family:var(--mono);font-size:11px", text: item.time }), h("span", { style: "flex:1;word-break:break-word", text: item.message })));
  }
}

function clearActivePanel() {
  if (IDE.panelTab === "stream") {
    if (IDE.generating) { toast("正在流式生成中，请等待结束或先停止生成"); return; }
    resetStreamLog();
  } else if (IDE.panelTab === "output") { IDE.outputLines = []; renderOutput(); }
  else if (IDE.panelTab === "console") { IDE.console.lines = []; renderConsole(); }
  else { IDE.problems = []; renderProblems(); renderPanelTabs(); }
}

/* ================================================================ in-app console (v0.6.0): edit settings / run generation */
const CONSOLE_COMMAND_HINTS = ["help", "quick", "ls", "status", "projects", "open", "get", "set", "generate", "run", "export", "clear", "cls"];
const CONSOLE_ALIAS_HINTS = ["title", "premise", "tone", "era", "style", "target", "target_chars", "words", "options", "actors", "history", "temperature", "temp", "memory", "relations"];
const CONSOLE_PATH_HINTS = [
  "world.title", "world.premise", "world.tone", "world.era", "world.setting",
  "characters[0].name", "characters[0].role", "characters[0].personality",
  "settings.generation.chapter_target_chars", "settings.generation.words_per_round",
  "settings.generation.actors_per_round", "settings.generation.options_count",
  "settings.features.memory", "settings.features.relations", "settings.llm.model", "settings.llm.mode",
  "settings.embedding.model", "settings.embedding.model_path", "settings.embedding.ctx_size", "settings.embedding.pooling",
];

function consoleInit() {
  if (IDE.console.seeded) return;
  IDE.console.seeded = true;
  try {
    const saved = JSON.parse(localStorage.getItem("llama-ccp-console-history") || "[]");
    if (Array.isArray(saved)) IDE.console.history = saved.filter((item) => typeof item === "string").slice(-80);
  } catch (err) { /* ignore corrupt local history */ }
  consoleAppend("控制台就绪 · 改设定 / 运行生成", "system");
  consoleAppend("输入 help 或 quick 查看用法；角色/关系人名用速记表缩写（先 ls characters），如 set character L role 领航员", "dim");
}

async function ensureConsoleSchema(force = false) {
  if (!IDE.pid || IDE.console.schemaLoading) return;
  if (!force && IDE.console.schema && IDE.console.schemaPid === IDE.pid) return;
  const requestedPid = IDE.pid;
  IDE.console.schemaLoading = true;
  try {
    const schema = await api(`/api/console/schema?pid=${encodeURIComponent(IDE.pid)}`);
    if (IDE.pid === requestedPid) {
      IDE.console.schema = schema;
      IDE.console.schemaPid = requestedPid;
    }
  } catch (err) { /* keep static completion hints */ }
  IDE.console.schemaLoading = false;
}

function consoleAppend(text, kind = "output") {
  const parts = String(text ?? "").replace(/\r/g, "").split("\n");
  for (const part of parts) IDE.console.lines.push({ text: part, kind });
  if (IDE.console.lines.length > 900) IDE.console.lines.splice(0, IDE.console.lines.length - 900);
  if (IDE.panelVisible && IDE.panelTab === "console") renderConsole();
}

function consoleAppendLines(lines, kind = "output") {
  for (const line of (lines || [])) consoleAppend(line, kind);
}

function renderConsole() {
  const box = $("#console-log");
  if (!box) return;
  box.replaceChildren();
  if (!IDE.console.lines.length) {
    box.appendChild(h("div", { class: "console-empty", text: "输入 help 查看命令，或点上方快捷命令。" }));
    return;
  }
  for (const item of IDE.console.lines) box.appendChild(h("div", { class: "console-line " + item.kind, text: item.text }));
  box.scrollTop = box.scrollHeight;
}

function consoleFocus() {
  consoleInit();
  setPanelVisible(true);
  setPanelTab("console");
  ensureConsoleSchema();
  const input = $("#console-input");
  if (input) { try { input.focus(); } catch (err) { /* ignore */ } }
}

function consoleSaveHistory() {
  try { localStorage.setItem("llama-ccp-console-history", JSON.stringify((IDE.console.history || []).slice(-80))); } catch (err) { /* ignore */ }
}

function consoleKeydown(event) {
  const input = event.currentTarget;
  if (event.key === "ArrowUp") {
    if (!IDE.console.history.length) return;
    event.preventDefault();
    const start = IDE.console.histIndex < 0 ? IDE.console.history.length : IDE.console.histIndex;
    IDE.console.histIndex = Math.max(0, start - 1);
    input.value = IDE.console.history[IDE.console.histIndex] || "";
    setTimeout(() => { try { input.setSelectionRange(input.value.length, input.value.length); } catch (err) { /* ignore */ } }, 0);
  } else if (event.key === "ArrowDown") {
    if (IDE.console.histIndex < 0) return;
    event.preventDefault();
    IDE.console.histIndex = Math.min(IDE.console.history.length, IDE.console.histIndex + 1);
    input.value = IDE.console.histIndex >= IDE.console.history.length ? "" : (IDE.console.history[IDE.console.histIndex] || "");
  } else if (event.key === "Tab") {
    event.preventDefault();
    consoleComplete(input);
  }
}

function consoleComplete(input) {
  const value = input.value || "";
  const targetMatch = /^(get|set|ls|list|fields)\s+(\S*)$/i.exec(value);
  if (targetMatch) {
    const verb = targetMatch[1];
    const prefix = targetMatch[2];
    const schema = IDE.console.schema && IDE.console.schemaPid === IDE.pid ? IDE.console.schema : null;
    const write = /^(get|set)$/i.test(verb);
    const pool = [];
    const push = (item) => { if (item && !pool.includes(item)) pool.push(item); };
    if (write) {
      for (const alias of ((schema && schema.aliases) || CONSOLE_ALIAS_HINTS)) push(alias);
    }
    for (const item of [...((schema && schema.paths) || []), ...((schema && schema.containers) || [])]) push(item);
    if (!schema) for (const item of CONSOLE_PATH_HINTS) push(item);
    const lower = prefix.toLowerCase();
    const matches = pool.filter((item) => item.toLowerCase().startsWith(lower)).sort((a, b) => a.localeCompare(b));
    if (!matches.length) {
      consoleAppend(prefix ? `没有匹配「${prefix}」的路径；用 ls 查看可用字段` : "用 ls 查看可用字段", "dim");
      return;
    }
    if (matches.length === 1) {
      input.value = `${verb} ${matches[0]}${verb.toLowerCase() === "set" ? " " : ""}`;
      return;
    }
    let common = matches[0];
    for (const item of matches.slice(1)) {
      while (common && !item.toLowerCase().startsWith(common.toLowerCase())) common = common.slice(0, -1);
    }
    if (common.length > prefix.length) input.value = `${verb} ${common}`;
    const shown = matches.slice(0, 16).join("  ");
    consoleAppend("可补全：" + shown + (matches.length > 16 ? `  …（共 ${matches.length} 项，继续输入缩小范围）` : ""), "dim");
    return;
  }
  if (!value.includes(" ")) {
    const matches = CONSOLE_COMMAND_HINTS.filter((item) => item.startsWith(value.trim().toLowerCase()));
    if (matches.length === 1) input.value = matches[0] + " ";
    else if (matches.length > 1) consoleAppend("命令：" + matches.join("  "), "dim");
  }
}
async function runConsoleCommand(raw) {
  const line = String(raw || "").trim();
  if (!line) return;
  consoleInit();
  IDE.console.history.push(line);
  if (IDE.console.history.length > 80) IDE.console.history.splice(0, IDE.console.history.length - 80);
  IDE.console.histIndex = IDE.console.history.length;
  consoleSaveHistory();
  consoleAppend("› " + line, "input");
  const lower = line.toLowerCase();
  if (lower === "clear" || lower === "cls") { IDE.console.lines = []; renderConsole(); return; }
  if (!IDE.pid) { consoleAppend("错误：请先打开一个项目（可在项目库打开，或新建/导入一个项目）。", "error"); return; }
  if (IDE.console.busy) { consoleAppend("控制台正在执行上一条命令，请稍候…", "error"); return; }
  IDE.console.busy = true;
  try {
    const result = await api("/api/console/exec", { method: "POST", body: { pid: IDE.pid, command: line } });
    if (result.output && result.output.length) consoleAppendLines(result.output, result.kind || (result.ok ? "output" : "error"));
    if (result.action) await handleConsoleAction(result.action);
    if (result.refresh) {
      await refreshCurrentDetail();
      await refreshLibraryState();
      ensureRuntimeModels(true);
      if (/settings\b/.test(line)) ensureModelsCenter(true);
      IDE.shorthand.data = null;
      if (activeTab()?.kind === "shorthand") renderActiveEditor();
    }
    if (result.ok && /^set\b/i.test(line)) ensureConsoleSchema(true);
  } catch (err) {
    consoleAppend("错误：" + err.message, "error");
  } finally {
    IDE.console.busy = false;
    renderConsole();
    const input = $("#console-input");
    if (input && IDE.panelVisible && IDE.panelTab === "console") { try { input.focus(); } catch (err) { /* ignore */ } }
  }
}

async function handleConsoleAction(action) {
  if (!action) return;
  if (action.type === "clear") { IDE.console.lines = []; renderConsole(); return; }
  if (action.type === "generation") {
    registerJob({ id: action.job_id, pid: action.pid, url: action.url, queued: action.queued, number: action.number, fork: action.fork, consoleOrigin: true });
    syncGenerationState();
    renderSidebar();
    renderStatusbar();
    markDirtyState();
    if (!IDE.runtimeModels.data || !(IDE.runtimeModels.data.llm || {}).ready) ensureRuntimeModels(true);
    return;
  }
  if (action.type === "open_project") {
    const ok = await loadProject(action.id, { resetTabs: true, silent: true });
    if (ok) {
      IDE.activeView = "explorer";
      renderEverything();
      toast(`已打开《${IDE.detail.title}》`);
    }
    return;
  }
  if (action.type === "export") { exportNovel(action.format || "md"); return; }
}

function exportNovel(format) {
  if (!IDE.detail || !IDE.detail.rounds.length) { toast("还没有完成的章节，先生成下一章", "error"); return; }
  const link = h("a", { href: `/api/projects/${encodeURIComponent(IDE.pid)}/export?format=${format}`, download: `novel-${IDE.pid}.${format}` });
  document.body.appendChild(link);
  link.click();
  link.remove();
  toast(`已请求导出 ${format.toUpperCase()}，请在保存对话框中选择位置`, "success");
}

function renderStatusbar() {
  const detail = IDE.detail;
  const libSystem = IDE.library && IDE.library.system || {};
  const rt = IDE.runtimeModels.data;
  let modelText = libSystem.primary_model ? `LOCAL · ${libSystem.primary_model}` : "LOCAL · CPU";
  let modelTitle = "本地模型连接（点击打开模型中心）";
  if (rt && rt.llm) {
    const lm = rt.llm;
    if (lm.starting || rt.starting) { modelText = "本地模型启动中…"; modelTitle = "正在按需启动本地模型（llama.cpp）；点击打开模型中心"; }
    else if (lm.ready) {
      modelText = lm.managed || lm.injected ? `LOCAL · ${lm.model}` : `外部模型 · ${lm.model}`;
      modelTitle = lm.managed ? "本地模型已就绪（按需启动）；点击打开模型中心" : "检测到外部运行的本地模型，本应用不会停止它；点击打开模型中心";
    } else if (lm.configured) { modelText = "本地模型未启动"; modelTitle = "应用启动时不加载 llama.cpp；首次生成/检查时按需启动，或点击打开模型中心手动启动"; }
    else { modelText = "本地模型未启用"; modelTitle = "当前项目使用云端/外部路由，或未启用本地模型自动启动；点击打开模型中心"; }
  }
  $("#status-model").textContent = modelText;
  const statusLocalBtn = $("#status-local");
  if (statusLocalBtn) statusLocalBtn.title = modelTitle;
  const emb = $("#status-embedding");
  emb.textContent = libSystem.embedding_enabled === false ? "记忆：关闭" : `记忆 · ${libSystem.embedding_model || "bge-m3"}`;
  if (detail) {
    $("#status-project").textContent = `《${detail.title}》`;
    const progress = chapterProgress();
    const chaptersBtn = $("#status-chapters");
    if (chaptersBtn) chaptersBtn.title = `已完成 ${detail.rounds.length} 章${progress.hasChapter && progress.needsFork ? `；第 ${progress.number} 章 ${progress.chars}/${progress.target} 字，下次为剧情分叉` : ""}`;
    $("#status-next").textContent = progress.hasChapter && progress.needsFork
      ? `第 ${progress.number} 章 ${progress.chars}/${progress.target} 字 · 可续写`
      : `下一章 第 ${detail.rounds.length + 1} 章`;
    const runningJobs = jobsForProject(IDE.pid);
    const queuedNow = runningJobs.filter((job) => job.queued).length;
    if (runningJobs.some((job) => !job.queued)) $("#status-next").textContent += " · 生成中";
    if (queuedNow) $("#status-next").textContent += ` · 排队 ${queuedNow}`;
    const totalMs = (detail.timing_report && detail.timing_report.total_round_wall_ms) || 0;
    $("#status-time").textContent = totalMs ? `${(totalMs / 1000).toFixed(1)} s` : "暂无计时";
  } else {
    $("#status-project").textContent = "未打开项目";
    $("#status-next").textContent = "下一章：—";
    $("#status-time").textContent = "—";
  }
  const tab = activeTab();
  $("#status-dirty").classList.toggle("hidden", !(tab && tab.dirty));
}

// __PART2_END__

/* ================================================================ modals */
function openModal(kicker, title, content) {
  $("#modal-kicker").textContent = kicker;
  $("#modal-title").textContent = title;
  $("#modal-body").replaceChildren(content);
  $("#modal-backdrop").classList.remove("hidden");
  requestAnimationFrame(() => {
    const first = content.querySelector("input[type=text], input[type=number], textarea, select");
    if (first) { try { first.focus(); } catch (err) { /* ignore */ } }
  });
}

function closeModal() {
  if (IDE.modalBusy) return;
  $("#modal-backdrop").classList.add("hidden");
  $("#modal-body").replaceChildren();
}

function modalCancel(label = "取消") {
  return h("button", { type: "button", class: "vsc-btn secondary", text: label, onclick: closeModal });
}

function fieldBlock(labelText, inputNode, helpText, forId) {
  const group = h("div", { class: "field" }, h("label", { for: forId, text: labelText }), inputNode);
  if (helpText) group.appendChild(h("p", { class: "form-help", text: helpText }));
  return group;
}

/* ================================================================ external manuscript import (v0.5.0) */
function readFileAsBase64(file) {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onerror = () => reject(new Error("读取文件失败，请重试"));
    reader.onload = () => {
      const bytes = new Uint8Array(reader.result);
      let binary = "";
      const chunk = 0x8000;
      for (let i = 0; i < bytes.length; i += chunk) binary += String.fromCharCode.apply(null, bytes.subarray(i, i + chunk));
      try { resolve(btoa(binary)); } catch (err) { reject(new Error("文件过大，无法编码")); }
    };
    reader.readAsArrayBuffer(file);
  });
}

function openImportModal(opts = {}) {
  if (!IDE.library) return;
  const hasCurrent = Boolean(IDE.pid && IDE.detail);
  const templates = IDE.library.templates || [];
  const series = nextSpinningMistDefaults();
  const seriesTitleFor = (suggested) => {
    const value = String(suggested || "").trim();
    if (!value) return "";
    if (/^Spinning Mist\b/i.test(value)) return value.slice(0, 80);
    return `${series.prefix} · ${value}`.slice(0, 80);
  };
  const ui = { file: null, fileBase64: "", preview: null, previewing: false, busy: false, titleTouched: false, autoFilledTitle: "", seq: 0, timer: null };
  const errorBox = h("div", { class: "form-error hidden", id: "import-error" });
  const showError = (message) => { errorBox.textContent = message; errorBox.classList.remove("hidden"); };
  const hideError = () => errorBox.classList.add("hidden");

  const modeSelect = h("select", { class: "vsc-select", id: "import-mode" },
    hasCurrent ? h("option", { value: "append", text: `追加到当前项目《${IDE.detail.title}》` }) : null,
    h("option", { value: "new", text: "导入为新项目（Spinning Mist 系列）" }));
  modeSelect.value = opts.mode === "append" && hasCurrent ? "append" : "new";
  const titleInput = h("input", { type: "text", id: "import-title", maxlength: "80", placeholder: `例如：${series.prefix} · 新作`, autocomplete: "off" });
  titleInput.addEventListener("input", () => { ui.titleTouched = Boolean(titleInput.value.trim()) && titleInput.value !== ui.autoFilledTitle; });
  const nameInput = h("input", { type: "text", id: "import-name", maxlength: "48", value: series.name, autocomplete: "off" });
  const templateSelect = h("select", { class: "vsc-select", id: "import-template" }, ...templates.map((tpl) => h("option", { value: tpl.id, text: `${tpl.name} · ${tpl.badge || ""}`.replace(/ · $/, "") })));
  if (templates.some((tpl) => tpl.id === "blank")) templateSelect.value = "blank";
  const targetFields = h("div", { class: "import-target-fields", id: "import-target-fields" },
    fieldBlock("新项目书名 *", titleInput, "留空时自动采用原稿标题（《书名》/ Markdown 一级标题 / 文件名），可修改；建议继续 Spinning Mist 系列命名", "import-title"),
    fieldBlock("项目目录名 *", nameInput, "默认使用 Spinning Mist 系列下一个编号目录；可改成任意合法目录名", "import-name"),
    fieldBlock("沿用模板（角色与世界观）", templateSelect, "导入只追加正文，不覆盖模板里的角色与设定；导入后可继续在设定里调整", "import-template"));

  const fileInput = h("input", { type: "file", id: "import-file", class: "import-file-input", accept: ".txt,.md,.markdown,.text,.html,.htm,.docx" });
  const fileInfo = h("div", { class: "import-file-info", id: "import-file-info", text: "未选择文件 · 支持 TXT / Markdown / HTML / DOCX（最大 12 MB），也可以直接粘贴正文" });
  const dropZone = h("label", { class: "import-drop", for: "import-file" },
    icon("export"), h("b", { text: "选择外部文本文件" }), h("span", { text: " 或拖到这里 · TXT / MD / HTML / DOCX" }), fileInput);
  const pasteArea = h("textarea", { id: "import-paste", class: "import-paste", rows: "4", placeholder: "或直接粘贴已经写好的文本（自动按“第X章 / Chapter N / Markdown 标题 / 分隔线”分章）…" });
  const splitSelect = h("select", { class: "vsc-select", id: "import-split" },
    h("option", { value: "auto", text: "自动识别章节（Markdown 标题 / 第X章 / 序章 / 分隔线）" }),
    h("option", { value: "single", text: "整篇作为一章" }));
  const previewBox = h("div", { class: "import-preview", id: "import-preview" }, h("span", { class: "side-hint", text: "选择文件或粘贴文本后，会先预览识别到的章节；确认后再写入项目，不会改动原文件。" }));
  const submit = h("button", { type: "submit", class: "vsc-btn", text: "开始导入" });

  const form = h("form", { class: "modal-form import-form", id: "import-form" },
    h("div", { class: "import-scroll" },
      h("div", { class: "meta-preview" }, "从外部导入已经写好的文本：支持 ", h("b", { text: "TXT / Markdown / HTML / DOCX" }), " 文件或直接粘贴。导入内容按原样作为已完成章节保存（不调用模型/骰子）；追加导入会从当前最后一章之后编号；导入后下次生成从新章节开始。"),
      fieldBlock("导入到哪里", modeSelect, null, "import-mode"),
      targetFields,
      h("div", { class: "field" },
        h("label", { text: "外部文本来源 *" }),
        dropZone, fileInfo,
        h("div", { class: "import-or", text: "—— 或直接粘贴文本 ——" }),
        pasteArea,
        fieldBlock("分章方式", splitSelect, null, "import-split")),
      previewBox, errorBox),
    h("div", { class: "modal-actions" }, modalCancel("取消"), submit));

  function currentPayload() {
    const split = splitSelect.value;
    if (ui.file && ui.fileBase64) return { file_name: ui.file.name, file_base64: ui.fileBase64, split };
    const text = pasteArea.value;
    if (text.trim()) return { file_name: "粘贴文本", text, split };
    return null;
  }

  function resetPreview(message) {
    ui.preview = null;
    previewBox.replaceChildren(h("span", { class: "side-hint", text: message || "选择文件或粘贴文本后，会先预览识别到的章节。" }));
  }

  function renderPreview(data) {
    const parts = [h("div", { class: "import-preview-head" },
      h("b", { text: `识别到 ${data.count} 章 · 共 ${formatNumber(data.total_chars)} 字` }),
      data.suggested_title ? h("span", { class: "side-hint", text: `建议书名：《${data.suggested_title}》` }) : null)];
    for (const warning of data.warnings || []) parts.push(h("p", { class: "import-warning", text: "提示：" + warning }));
    const list = h("div", { class: "import-chapter-list" });
    (data.chapters || []).slice(0, 12).forEach((chapter) => {
      list.appendChild(h("div", { class: "import-chapter-row" },
        h("div", { class: "import-ch-head" }, h("b", { text: `第 ${chapter.index} 章` }), chapter.title ? h("span", { class: "import-ch-title", text: ` · ${chapter.title}` }) : null, h("span", { class: "import-ch-chars", text: `${chapter.chars} 字` })),
        h("div", { class: "import-ch-preview", text: chapter.preview || "" })));
    });
    parts.push(list);
    if (data.count > 12) parts.push(h("p", { class: "side-hint", text: `…还有 ${data.count - 12} 章未展开；导入时会全部写入。` }));
    previewBox.replaceChildren(...parts);
    try { previewBox.scrollIntoView({ block: "nearest" }); } catch (err) { /* ignore */ }
  }

  async function refreshPreview() {
    hideError();
    const payload = currentPayload();
    if (!payload) { resetPreview("选择文件或粘贴文本后，会先预览识别到的章节。"); return; }
    const seq = ++ui.seq;
    ui.previewing = true;
    previewBox.replaceChildren(h("span", { class: "side-hint", text: "正在识别文本与章节…" }));
    try {
      const data = await api("/api/import/preview", { method: "POST", body: payload });
      if (seq !== ui.seq) return;
      ui.previewing = false;
      ui.preview = data;
      if (modeSelect.value === "new" && !ui.titleTouched && data.suggested_title && (!titleInput.value.trim() || titleInput.value === ui.autoFilledTitle)) {
        const autoTitle = seriesTitleFor(data.suggested_title);
        titleInput.value = autoTitle;
        ui.autoFilledTitle = autoTitle;
      }
      renderPreview(data);
    } catch (err) {
      if (seq !== ui.seq) return;
      ui.previewing = false;
      ui.preview = null;
      previewBox.replaceChildren(h("div", { class: "form-error", text: "识别失败：" + err.message }));
    }
  }

  async function clearFileSelection() {
    ui.file = null;
    ui.fileBase64 = "";
    try { fileInput.value = ""; } catch (err) { /* ignore */ }
    fileInfo.textContent = "未选择文件 · 支持 TXT / Markdown / HTML / DOCX（最大 12 MB），也可以直接粘贴正文";
  }

  async function setFile(file) {
    if (!file) return;
    hideError();
    if (file.size > 12 * 1024 * 1024) { showError(`文件过大（${(file.size / 1024 / 1024).toFixed(1)} MB）；单次最多 12 MB，请拆分后导入`); await clearFileSelection(); return; }
    try {
      const encoded = await readFileAsBase64(file);
      ui.file = file;
      ui.fileBase64 = encoded;
      pasteArea.value = "";
      fileInfo.textContent = `已选择：${file.name} · ${(file.size / 1024 / 1024).toFixed(2)} MB`;
      await refreshPreview();
    } catch (err) {
      showError(err.message || "读取文件失败");
      await clearFileSelection();
    }
  }

  fileInput.addEventListener("change", () => { const file = fileInput.files && fileInput.files[0]; if (file) setFile(file); });
  dropZone.addEventListener("dragover", (event) => { event.preventDefault(); dropZone.classList.add("drag"); });
  dropZone.addEventListener("dragleave", () => dropZone.classList.remove("drag"));
  dropZone.addEventListener("drop", (event) => { event.preventDefault(); dropZone.classList.remove("drag"); const file = event.dataTransfer && event.dataTransfer.files && event.dataTransfer.files[0]; if (file) setFile(file); });
  pasteArea.addEventListener("input", () => {
    if (ui.file) { clearFileSelection(); }
    clearTimeout(ui.timer);
    ui.timer = setTimeout(refreshPreview, 420);
  });
  splitSelect.addEventListener("change", refreshPreview);
  modeSelect.addEventListener("change", () => {
    targetFields.classList.toggle("hidden", modeSelect.value !== "new");
    if (modeSelect.value === "new" && ui.preview && ui.preview.suggested_title && !ui.titleTouched && (!titleInput.value.trim() || titleInput.value === ui.autoFilledTitle)) {
      const autoTitle = seriesTitleFor(ui.preview.suggested_title);
      titleInput.value = autoTitle;
      ui.autoFilledTitle = autoTitle;
    }
  });
  targetFields.classList.toggle("hidden", modeSelect.value !== "new");

  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    if (ui.busy) return;
    hideError();
    const payload = currentPayload();
    if (!payload) { showError("请选择要导入的文件，或粘贴已经写好的正文"); return; }
    const mode = modeSelect.value;
    if (mode === "new") {
      if (!titleInput.value.trim()) { titleInput.focus(); showError("请填写新项目书名"); return; }
      if (!nameInput.value.trim()) { nameInput.focus(); showError("请填写项目目录名"); return; }
      payload.mode = "new"; payload.title = titleInput.value.trim(); payload.name = nameInput.value.trim(); payload.template = templateSelect.value;
    } else {
      payload.mode = "append"; payload.pid = IDE.pid;
    }
    const dirtyCount = IDE.tabs.filter((tab) => tab.dirty).length + (IDE.chapterEdit && IDE.chapterEdit.dirty ? 1 : 0);
    if (dirtyCount && !window.confirm(`有 ${dirtyCount} 处未保存的修改，导入会刷新项目数据；继续吗？`)) return;
    if (dirtyCount) { IDE.tabs.forEach((tab) => { tab.dirty = false; }); if (IDE.chapterEdit) IDE.chapterEdit.dirty = false; }
    ui.busy = true; IDE.modalBusy = true; submit.disabled = true; submit.textContent = "正在导入…";
    try {
      const result = await api("/api/import/apply", { method: "POST", body: payload });
      IDE.modalBusy = false; ui.busy = false; closeModal();
      if (result.library) applyLibrary(result.library);
      if (mode === "new" || result.id !== IDE.pid || !IDE.detail) {
        await loadProject(result.id, { resetTabs: true, silent: true });
        IDE.activeView = "explorer";
        renderEverything();
      } else {
        IDE.detail = result.detail;
        IDE.activeView = IDE.activeView || "explorer";
        renderEverything();
        if (result.imported && result.imported.last_round) {
          addChapterTab(result.imported.last_round, true);
          renderTabs(); renderActiveEditor(); renderSidebar();
        }
      }
      toast(result.message || "已导入外部文本", "success");
    } catch (err) {
      IDE.modalBusy = false; ui.busy = false; submit.disabled = false; submit.textContent = "开始导入";
      showError(err.message || "导入失败");
    }
  });

  openModal("IMPORT // EXTERNAL TEXT", "从外部导入已有文本", form);
  setTimeout(() => { try { titleInput.focus(); } catch (err) { /* ignore */ } }, 50);
}

function openCreateModal() {
  if (!IDE.library) return;
  const templates = IDE.library.templates || [];
  const series = nextSpinningMistDefaults();
  const defaultName = series.name;
  const titleInput = h("input", { type: "text", name: "title", id: "create-title", maxlength: "80", placeholder: `例如：${series.prefix} · 雾港钟声`, autocomplete: "off" });
  const nameInput = h("input", { type: "text", name: "name", id: "create-name", maxlength: "48", value: defaultName, autocomplete: "off" });
  const premiseInput = h("textarea", { name: "premise", id: "create-premise", rows: "2", placeholder: "可选：一句话钩子；留空沿用模板简介" });
  const tagsInput = h("input", { type: "text", name: "tags", id: "create-tags", placeholder: "如：悬疑, 港城, 群像", autocomplete: "off" });
  const seedInput = h("input", { type: "number", name: "seed", id: "create-seed", placeholder: "留空沿用模板种子" });
  const templateGrid = h("div", { class: "template-grid" });
  templates.forEach((tpl, index) => {
    const radio = h("input", { type: "radio", name: "template", value: tpl.id, checked: index === 0 });
    templateGrid.appendChild(h("label", { class: "template-option" }, radio,
      h("span", { class: "template-card" },
        h("span", { class: "tname" }, tpl.name, h("span", { class: "tbadge", text: tpl.badge || "模板" })),
        h("span", { class: "tdesc", text: tpl.description || "" }))));
  });
  const errorBox = h("div", { class: "form-error hidden" });
  const submit = h("button", { type: "submit", class: "vsc-btn", text: "创建项目" });
  const form = h("form", { class: "modal-form" },
    fieldBlock("作品标题 *", titleInput, `Spinning Mist 系列命名建议：${series.prefix} · 副标题`, "create-title"),
    fieldBlock("项目目录名 *", nameInput, "保存到 projects/<目录名>；可用中文、字母、数字、下划线、短横线，1–48 字符，不能以点或下划线开头。", "create-name"),
    h("div", { class: "field" }, h("span", { class: "field-label-row", text: "起始模板" }), templateGrid),
    fieldBlock("一句话简介（可选）", premiseInput, null, "create-premise"),
    h("div", { class: "form-row" },
      fieldBlock("标签（可选）", tagsInput, "最多 8 个，用逗号或空格分隔", "create-tags"),
      fieldBlock("随机种子（可选）", seedInput, "整数；留空沿用模板种子", "create-seed")),
    errorBox,
    h("div", { class: "modal-actions" }, modalCancel(), submit));
  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    if (IDE.modalBusy) return;
    errorBox.classList.add("hidden");
    IDE.modalBusy = true; submit.disabled = true; submit.textContent = "正在创建…";
    const checked = form.querySelector("input[name=template]:checked");
    const payload = { name: nameInput.value.trim(), title: titleInput.value.trim(), template: checked ? checked.value : (templates[0] ? templates[0].id : "blank"), premise: premiseInput.value.trim(), tags: parseTags(tagsInput.value) };
    if (seedInput.value.trim() !== "") payload.seed = seedInput.value.trim();
    try {
      const result = await api("/api/library/create", { method: "POST", body: payload });
      IDE.library = result.library; IDE.projects = result.library.projects || [];
      IDE.modalBusy = false;
      closeModal();
      await loadProject(result.id, { resetTabs: true, silent: true });
      IDE.activeView = "write"; IDE.sidebarVisible = true; IDE.panelVisible = false;
      renderEverything();
      toast(`已创建《${result.summary.title}》，在左侧“创作控制”点击生成下一章`, "success");
    } catch (err) {
      IDE.modalBusy = false; submit.disabled = false; submit.textContent = "创建项目";
      errorBox.textContent = err.message; errorBox.classList.remove("hidden");
    }
  });
  openModal("NEW PROJECT // 项目库", "新建小说项目", form);
}

function openCloneModal(item) {
  const series = nextSpinningMistDefaults();
  const defaultName = series.name;
  const baseTitle = String(item.title || "").replace(/^Spinning Mist\s+\d+\s*[·:：-]\s*/i, "") || item.title;
  const titleInput = h("input", { type: "text", id: "clone-title", maxlength: "80", value: `${series.prefix} · ${baseTitle} · 副本`, autocomplete: "off" });
  const nameInput = h("input", { type: "text", id: "clone-name", maxlength: "48", value: defaultName, autocomplete: "off" });
  const tagsInput = h("input", { type: "text", id: "clone-tags", value: (item.tags || []).join("，"), autocomplete: "off" });
  const preview = h("div", { class: "meta-preview" }, "源项目 ", h("b", { text: `《${item.title}》` }), ` · ${item.rounds} 章 / ${formatNumber(item.words)} 字 · ${item.characters || 0} 个角色`, h("br"), "只复制设定文件，不复制旧章节、关系历史、计时与向量库（全新开篇）。");
  const errorBox = h("div", { class: "form-error hidden" });
  const submit = h("button", { type: "submit", class: "vsc-btn", text: "克隆为新项目" });
  const form = h("form", { class: "modal-form" },
    preview,
    fieldBlock("新项目标题 *", titleInput, null, "clone-title"),
    fieldBlock("新项目目录名 *", nameInput, "设定文件会复制到新目录 projects/<目录名>；归档与旧进度不会复制。", "clone-name"),
    fieldBlock("标签", tagsInput, "可修改；留空表示没有标签", "clone-tags"),
    errorBox,
    h("div", { class: "modal-actions" }, modalCancel(), submit));
  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    if (IDE.modalBusy) return;
    errorBox.classList.add("hidden");
    IDE.modalBusy = true; submit.disabled = true; submit.textContent = "正在克隆…";
    try {
      const result = await api("/api/library/clone", { method: "POST", body: { source_id: item.id, name: nameInput.value.trim(), title: titleInput.value.trim(), tags: parseTags(tagsInput.value) } });
      IDE.library = result.library; IDE.projects = result.library.projects || [];
      IDE.modalBusy = false; closeModal();
      if (IDE.activeView === "library") renderSidebar();
      if (activeTab() && activeTab().kind === "welcome") renderActiveEditor();
      renderStatusbar();
      toast(`已克隆为《${result.summary.title}》（新项目 ${result.id}）`, "success");
    } catch (err) {
      IDE.modalBusy = false; submit.disabled = false; submit.textContent = "克隆为新项目";
      errorBox.textContent = err.message; errorBox.classList.remove("hidden");
    }
  });
  openModal("CLONE PROJECT // 项目库", "克隆项目", form);
}

function openTagsModal(item) {
  const input = h("input", { type: "text", id: "tags-input", value: (item.tags || []).join("，"), placeholder: "如：悬疑, 港城, 群像", autocomplete: "off" });
  const errorBox = h("div", { class: "form-error hidden" });
  const submit = h("button", { type: "submit", class: "vsc-btn", text: "保存标签" });
  const preview = h("div", { class: "lib-item-tags", style: "margin-top:2px" });
  const renderPreview = () => {
    preview.replaceChildren();
    const tags = parseTags(input.value);
    if (!tags.length) { preview.appendChild(h("span", { class: "side-hint", text: "暂无标签" })); return; }
    for (const tag of tags) preview.appendChild(h("span", { class: "lib-tag", text: "#" + tag }));
  };
  input.addEventListener("input", renderPreview);
  renderPreview();
  const form = h("form", { class: "modal-form" },
    fieldBlock("标签", input, "最多 8 个，用逗号、空格或顿号分隔；单个标签不超过 16 个字符。标签会显示在项目库侧栏，并参与搜索。", "tags-input"),
    preview, errorBox,
    h("div", { class: "modal-actions" }, modalCancel(), submit));
  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    if (IDE.modalBusy) return;
    errorBox.classList.add("hidden");
    IDE.modalBusy = true; submit.disabled = true;
    try {
      const response = await api(`/api/projects/${encodeURIComponent(item.id)}/meta`, { method: "PUT", body: { tags: parseTags(input.value) } });
      applyLibrary(response.library);
      IDE.modalBusy = false; closeModal();
      if (IDE.activeView === "library") renderSidebar();
      if (activeTab() && activeTab().kind === "welcome") renderActiveEditor();
      toast(`已更新《${item.title}》的标签`);
    } catch (err) { IDE.modalBusy = false; submit.disabled = false; errorBox.textContent = err.message; errorBox.classList.remove("hidden"); }
  });
  openModal("PROJECT TAGS // 项目库", `编辑标签 · 《${item.title}》`, form);
}

function openRenameModal(item) {
  const titleInput = h("input", { type: "text", id: "rename-title", maxlength: "80", value: item.title || "", autocomplete: "off" });
  const nameInput = h("input", { type: "text", id: "rename-name", maxlength: "48", value: item.id || "", autocomplete: "off" });
  const errorBox = h("div", { class: "form-error hidden" });
  const submit = h("button", { type: "submit", class: "vsc-btn", text: "保存重命名" });
  const form = h("form", { class: "modal-form" },
    h("div", { class: "meta-preview" }, "当前：", h("b", { text: `《${item.title}》` }), ` · projects/${item.id}`),
    fieldBlock("作品标题 *", titleInput, "写入 world.json / shorthand.json，并重写 novel.md 书名页", "rename-title"),
    fieldBlock("项目目录名 *", nameInput, "重命名整个 projects/<目录名> 文件夹；章节、关系、向量记忆、速记、地形与标签全部保留。正在生成时需等本轮完成。", "rename-name"),
    h("p", { class: "form-help", text: "Spinning Mist 系列命名建议：Spinning Mist NN · 副标题；目录名 spinning_mist_NN。" }),
    errorBox,
    h("div", { class: "modal-actions" }, modalCancel("取消"), submit));
  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    if (IDE.modalBusy) return;
    errorBox.classList.add("hidden");
    const title = titleInput.value.trim();
    const name = nameInput.value.trim();
    if (!title) { errorBox.textContent = "作品标题不能为空"; errorBox.classList.remove("hidden"); return; }
    if (!name) { errorBox.textContent = "目录名不能为空"; errorBox.classList.remove("hidden"); return; }
    if (title === item.title && name === item.id) { errorBox.textContent = "标题与目录名都没有变化"; errorBox.classList.remove("hidden"); return; }
    IDE.modalBusy = true; submit.disabled = true; submit.textContent = "正在重命名…";
    try {
      const response = await api(`/api/projects/${encodeURIComponent(item.id)}/rename`, { method: "POST", body: { title, name } });
      IDE.modalBusy = false; closeModal();
      IDE.library = response.library; IDE.projects = (response.library && response.library.projects) || [];
      if (IDE.pid === item.id) {
        if (response.id !== item.id) await loadProject(response.id, { resetTabs: true, silent: true });
        else { IDE.detail = response.detail; renderEverything(); }
        IDE.activeView = "library"; renderEverything();
      } else {
        if (IDE.activeView === "library" || IDE.activeView === "explorer") renderSidebar();
        if (activeTab()?.kind === "welcome") renderActiveEditor();
        renderStatusbar();
      }
      toast(response.message || `已重命名为《${response.title}》`, "success");
    } catch (err) {
      IDE.modalBusy = false; submit.disabled = false; submit.textContent = "保存重命名";
      errorBox.textContent = err.message; errorBox.classList.remove("hidden");
    }
  });
  openModal("RENAME // 项目库", "重命名作品与目录", form);
}

function openArchiveModal(item) {
  const submit = h("button", { type: "submit", class: "vsc-btn danger", text: "确认归档" });
  const errorBox = h("div", { class: "form-error hidden" });
  const form = h("form", { class: "modal-form" },
    h("div", { class: "meta-preview" }, "将归档 ", h("b", { text: `《${item.title}》` }), `（${item.rounds} 章 · ${formatNumber(item.words)} 字）`),
    h("p", { class: "form-help", text: "项目整个文件夹会移动到 projects/_archive/，章节、设定、关系、向量记忆、计时记录都会完整保留，随时可以恢复。归档后不再出现在默认项目列表中；若项目正在生成，归档会排队到本轮及已排队生成全部结束后自动执行，期间仍可继续编辑。" }),
    errorBox,
    h("div", { class: "modal-actions" }, modalCancel("取消"), submit));
  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    if (IDE.modalBusy) return;
    errorBox.classList.add("hidden");
    IDE.modalBusy = true; submit.disabled = true; submit.textContent = "正在归档…";
    try {
      const wasCurrent = IDE.pid === item.id;
      const response = await api(`/api/projects/${encodeURIComponent(item.id)}/archive`, { method: "POST", body: {} });
      IDE.library = response.library; IDE.projects = response.library.projects || [];
      IDE.modalBusy = false; closeModal();
      if (response.queued) {
        // Generation is running on an isolated snapshot: keep the live project usable and archive when the queue drains.
        if (IDE.activeView === "library" || IDE.activeView === "explorer") renderSidebar();
        renderStatusbar();
        toast(response.message || `《${item.title}》已加入归档队列：生成结束后自动归档`, "success");
        return;
      }
      if (wasCurrent) {
        if (IDE.projects.length) await loadProject(IDE.projects[0].id, { resetTabs: true, silent: true });
        else { IDE.pid = null; IDE.detail = null; IDE.tabs = []; IDE.activeTabId = null; renderNoProject(); }
        IDE.activeView = "library"; renderEverything();
      } else {
        if (IDE.activeView === "library") renderSidebar();
        renderStatusbar();
      }
      toast(`《${item.title}》已归档，可在项目库“归档”筛选里恢复`, "success");
    } catch (err) { IDE.modalBusy = false; submit.disabled = false; submit.textContent = "确认归档"; errorBox.textContent = err.message; errorBox.classList.remove("hidden"); }
  });
  openModal("ARCHIVE PROJECT // 项目库", "归档项目", form);
}

function openRestoreModal(item) {
  const submit = h("button", { type: "submit", class: "vsc-btn", text: "恢复到项目库" });
  const errorBox = h("div", { class: "form-error hidden" });
  const form = h("form", { class: "modal-form" },
    h("div", { class: "meta-preview" }, "将恢复 ", h("b", { text: `《${item.title}》` }), ` · 原项目 ${item.original_id || item.id}`),
    h("p", { class: "form-help", text: `恢复到 projects/${item.original_id || "restored"}；如果目录名已被占用，会自动加 -restored 后缀。原有章节、关系、向量记忆、收藏与标签都会保留。` }),
    errorBox,
    h("div", { class: "modal-actions" }, modalCancel(), submit));
  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    if (IDE.modalBusy) return;
    errorBox.classList.add("hidden");
    IDE.modalBusy = true; submit.disabled = true; submit.textContent = "正在恢复…";
    try {
      const result = await api("/api/library/restore", { method: "POST", body: { archive_id: item.archive_id } });
      IDE.library = result.library; IDE.projects = result.library.projects || [];
      IDE.modalBusy = false; closeModal();
      if (IDE.activeView === "library") renderSidebar();
      if (activeTab() && activeTab().kind === "welcome") renderActiveEditor();
      renderStatusbar();
      toast(`已恢复《${result.summary.title}》为项目 ${result.id}，可在项目库侧栏“打开”`, "success");
    } catch (err) { IDE.modalBusy = false; submit.disabled = false; submit.textContent = "恢复到项目库"; errorBox.textContent = err.message; errorBox.classList.remove("hidden"); }
  });
  openModal("RESTORE ARCHIVE // 项目库", "恢复归档项目", form);
}

function openDeleteModal(item, archived = false) {
  const targetTitle = String(item.title || "");
  const submit = h("button", { type: "submit", class: "vsc-btn danger", text: "永久删除", disabled: true });
  const errorBox = h("div", { class: "form-error hidden" });
  const input = h("input", { type: "text", class: "vsc-input", id: "delete-confirm-input", autocomplete: "off", spellcheck: "false", placeholder: `输入完整标题：${targetTitle}` });
  input.addEventListener("input", () => { submit.disabled = input.value.trim() !== targetTitle; });
  const detail = archived
    ? `归档目录 projects/_archive/${item.archive_id}/ 会被整个删除，包括其中的章节、设定、角色单卡、关系、向量记忆与归档备份。`
    : `项目目录 projects/${item.id}/ 会被整个删除，包括其中的章节、设定、角色单卡、关系、向量记忆与全部运行记录。`;
  const form = h("form", { class: "modal-form" },
    h("div", { class: "delete-warning" },
      h("b", { text: "这是永久删除，不会进入归档区。" }),
      h("span", { text: "删除后无法在应用内恢复，请确认已不再需要这个项目。" })),
    h("div", { class: "meta-preview" }, archived ? "将永久删除归档 " : "将永久删除 ", h("b", { text: `《${item.title}》` }), ` · ${item.rounds} 章 · ${formatNumber(item.words || 0)} 字`),
    h("p", { class: "form-help", text: detail }),
    h("label", { class: "side-label", for: "delete-confirm-input", text: `请输入完整项目标题「${targetTitle}」以确认` }),
    input,
    errorBox,
    h("div", { class: "modal-actions" }, modalCancel("取消"), submit));
  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    if (IDE.modalBusy || submit.disabled) return;
    errorBox.classList.add("hidden");
    IDE.modalBusy = true; submit.disabled = true; submit.textContent = "正在永久删除…";
    try {
      const wasCurrent = !archived && IDE.pid === item.id;
      const result = archived
        ? await api("/api/library/delete_archived", { method: "POST", body: { archive_id: item.archive_id, confirm: input.value.trim() } })
        : await api(`/api/projects/${encodeURIComponent(item.id)}/delete`, { method: "POST", body: { confirm: input.value.trim() } });
      IDE.library = result.library; IDE.projects = result.library.projects || [];
      IDE.modalBusy = false; closeModal();
      if (wasCurrent) {
        if (IDE.projects.length) await loadProject(IDE.projects[0].id, { resetTabs: true, silent: true });
        else { IDE.pid = null; IDE.detail = null; IDE.tabs = []; IDE.activeTabId = null; renderNoProject(); }
        IDE.activeView = "library"; renderEverything();
      } else {
        if (IDE.activeView === "library") renderSidebar();
        if (activeTab() && activeTab().kind === "welcome") renderActiveEditor();
        renderStatusbar();
      }
      toast(`已永久删除《${result.title}》`, "success");
    } catch (err) {
      IDE.modalBusy = false; submit.textContent = "永久删除"; submit.disabled = input.value.trim() !== targetTitle;
      errorBox.textContent = err.message; errorBox.classList.remove("hidden");
    }
  });
  openModal("DELETE FOREVER // 项目库", "永久删除项目", form);
  setTimeout(() => input.focus(), 0);
}

async function openAboutModal() {
  let info = {};
  try { info = (await window.desktop?.getInfo?.()) || {}; } catch (err) { info = {}; }
  const detail = IDE.detail;
  const content = h("div", {},
    h("p", { style: "color:#cccccc;font-size:13px;line-height:1.75;margin:10px 0 0", text: "Spinning Mist（llama-ccp）是面向本地 llama.cpp 的桌面小说工作台：你在世界观与人设里定下规则，骰子决定随机事件与分支，本地模型扮演角色并写成正文，生成文本自动进入角色长期记忆向量库。" }),
    h("dl", { class: "about-grid" },
      h("dt", { text: "应用版本" }), h("dd", { text: "0.3.0 Desktop" }),
      h("dt", { text: "运行环境" }), h("dd", { text: `${info.platform || navigator.platform} · ${info.arch || ""} · Electron ${info.electron || "浏览器预览"}` }),
      h("dt", { text: "生成模型" }), h("dd", { text: detail ? `${detail.models.primary}（${detail.models.primary_mode}）@ ${detail.models.primary_base_url}` : "未打开项目" }),
      h("dt", { text: "向量模型" }), h("dd", { text: detail ? `${detail.memory.model} @ ${IDE.library?.system?.embedding_base_url || "local"}` : "bge-m3（本地 CPU）" }),
      h("dt", { text: "后端目录" }), h("dd", { text: info.backendDir || "浏览器预览模式" }),
      h("dt", { text: "当前项目" }), h("dd", { text: detail ? `projects/${IDE.pid}（《${detail.title}》）` : "—" })),
    h("div", { class: "modal-actions" }, modalCancel("关闭")));
  openModal("ABOUT // SPINNING MIST · LLAMA-CCP", "关于 Spinning Mist", content);
}

function showReadmeModal() {
  const content = h("div", {},
    h("div", { class: "help-content" },
      h("h4", { text: "布局" }),
      h("p", { text: "左侧活动栏：资源管理器（章节与设定文件）、创作控制、项目库、搜索、关系图、长期记忆、时间花费、设定。中间是编辑器标签页，底部是流式现场 / 输出 / 问题面板，最下方状态栏显示模型、项目与计时。" }),
      h("h4", { text: "写作" }),
      h("p", { text: "打开“创作控制”，填写导演指示（可选），需要时开启手动骰子并指定事件类别、事件卡、结局骰、分支点数，点击“生成下一章”。底部“流式现场”会逐 token 实时显示导演、角色、旁白、关系评估的输出；完成后最新章节自动打开，关系与向量记忆同步更新。" }),
      h("h4", { text: "快捷键" }),
      h("ul", {},
        h("li", {}, h("code", { text: "Ctrl+Shift+P" }), " / ", h("code", { text: "F1" }), " 命令面板"),
        h("li", {}, h("code", { text: "Ctrl+S" }), " 保存当前设定文件；", h("code", { text: "Ctrl+W" }), " 关闭编辑器标签"),
        h("li", {}, h("code", { text: "Ctrl+B" }), " 切换侧边栏；", h("code", { text: "Ctrl+`" }), " 切换底部面板"),
        h("li", {}, h("code", { text: "Ctrl+Shift+G" }), " 创作控制；", h("code", { text: "Ctrl+Shift+F" }), " 搜索；", h("code", { text: "Ctrl+Shift+R" }), " 关系图"),
        h("li", {}, h("code", { text: "Ctrl+Enter" }), " 生成下一章；", h("code", { text: "Ctrl+N" }), " 新建项目")),
      h("h4", { text: "项目库" }),
    h("p", { text: "左侧项目库可搜索、按状态筛选、收藏、编辑标签、重命名标题与目录、克隆世界观、安全归档与恢复。新建项目可选 Spinning Mist 01 示例或空白模板，默认按 Spinning Mist 系列命名。" }),
      h("h4", { text: "注意" }),
      h("p", { text: "本机 GPU Vulkan 后端不可用、Qwen2.5-14B 未完成部署，当前桌面版实际使用本地 CPU 的 Llama 3.1 8B 与 bge-m3。生成时间主要花在提示词预填和输出生成；详见工作区 TIME_REPORT.md。" })),
    h("div", { class: "modal-actions" }, modalCancel("关闭")));
  openModal("HELP // SPINNING MIST · LLAMA-CCP", "Spinning Mist 使用说明", content);
}

/* ================================================================ commands & palette */
const COMMANDS = [
  { id: "new-project", title: "项目库: 新建项目…", detail: "Ctrl+N", icon: "plus" },
  { id: "import-text", title: "项目库: 导入已有文本…", detail: "TXT / MD / HTML / DOCX", icon: "export" },
  { id: "new-character", title: "角色: 新建角色…", detail: "随人物创建演员模型", icon: "person" },
  { id: "view-library", title: "项目库: 打开项目库", detail: "Ctrl+Shift+E", icon: "grid" },
  { id: "generate", title: "创作: 生成下一章", detail: "Ctrl+Enter", icon: "play" },
  { id: "focus-write", title: "创作: 打开创作控制", detail: "Ctrl+Shift+G", icon: "edit" },
  { id: "show-welcome", title: "帮助: 显示欢迎页", icon: "home" },
  { id: "show-readme", title: "帮助: 使用说明与快捷键", icon: "book" },
  { id: "about", title: "帮助: 关于 Spinning Mist", icon: "bell" },
  { id: "open-world", title: "打开文件: world.json", icon: "json" },
  { id: "open-characters", title: "打开文件: characters.json", icon: "json" },
  { id: "open-relations-file", title: "打开文件: relations.json", icon: "json" },
  { id: "open-settings", title: "打开文件: settings.json", icon: "json" },
  { id: "open-relations", title: "视图: 多人关系数值图", detail: "Ctrl+Shift+R", icon: "network" },
  { id: "open-memory", title: "视图: 长期记忆与语义检索", icon: "db" },
  { id: "open-timing", title: "视图: 时间花费", icon: "clock" },
  { id: "open-comic", title: "视图: AI漫剧工坊（剧本→分镜→抽图提示词）", icon: "terrain" },
  { id: "focus-explorer", title: "视图: 资源管理器", icon: "files" },
  { id: "focus-search", title: "视图: 搜索", detail: "Ctrl+Shift+F", icon: "search" },
  { id: "toggle-sidebar", title: "查看: 切换侧边栏", detail: "Ctrl+B", icon: "sidebar" },
  { id: "toggle-panel", title: "查看: 切换底部面板", detail: "Ctrl+`", icon: "panel" },
  { id: "show-stream", title: "面板: 显示流式现场", icon: "terminal" },
  { id: "show-console", title: "面板: 显示控制台（改设定 / 运行生成）", detail: "Ctrl+Shift+`", icon: "terminal" },
  { id: "show-output", title: "面板: 显示输出", icon: "terminal" },
  { id: "save", title: "文件: 保存当前文件", detail: "Ctrl+S", icon: "save" },
  { id: "save-all", title: "文件: 全部保存", icon: "save" },
  { id: "close-editor", title: "文件: 关闭当前编辑器", detail: "Ctrl+W", icon: "close" },
  { id: "export-md", title: "导出: 当前项目 Markdown", icon: "export" },
  { id: "export-txt", title: "导出: 当前项目纯文本 TXT", icon: "export" },
  { id: "quit", title: "应用: 退出 Spinning Mist", icon: "close" },
];

function openCommandPalette() {
  const input = $("#command-input");
  input.value = "";
  IDE.palette.items = COMMANDS.slice();
  IDE.palette.index = 0;
  $("#command-palette").classList.remove("hidden");
  renderPalette();
  setTimeout(() => input.focus(), 0);
}

function closeCommandPalette() {
  $("#command-palette").classList.add("hidden");
}

function renderPalette() {
  const list = $("#command-list");
  list.replaceChildren();
  const items = IDE.palette.items;
  if (!items.length) { list.appendChild(h("div", { class: "palette-empty", text: "没有匹配的命令" })); return; }
  if (IDE.palette.index >= items.length) IDE.palette.index = 0;
  items.forEach((cmd, index) => {
    list.appendChild(h("div", { class: "palette-item" + (index === IDE.palette.index ? " active" : ""), dataset: { index: String(index) },
      onclick: () => { closeCommandPalette(); executeCommand(cmd.id); },
      onmouseenter: () => { IDE.palette.index = index; $$(".palette-item", list).forEach((node, i) => node.classList.toggle("active", i === index)); } },
      icon(cmd.icon || "terminal"), h("span", { text: cmd.title }), cmd.detail ? h("span", { class: "pdetail", text: cmd.detail }) : null));
  });
  const activeNode = $(".palette-item.active", list);
  if (activeNode) activeNode.scrollIntoView({ block: "nearest" });
}

function filterPalette() {
  const raw = $("#command-input").value.trim().toLowerCase();
  const tokens = raw.split(/\s+/).filter(Boolean);
  IDE.palette.items = COMMANDS.filter((cmd) => tokens.every((token) => `${cmd.title} ${cmd.detail || ""}`.toLowerCase().includes(token)));
  IDE.palette.index = 0;
  renderPalette();
}

function runPaletteSelection() {
  const cmd = IDE.palette.items[IDE.palette.index];
  if (!cmd) return;
  closeCommandPalette();
  executeCommand(cmd.id);
}

async function executeCommand(cmd) {
  closeMenus();
  const detail = IDE.detail;
  switch (cmd) {
    case "new-project": openCreateModal(); break;
    case "import-text": openImportModal(); break;
    case "new-character": openCharacterModal(); break;
    case "view-library": await activateView("library"); break;
    case "generate": await triggerGenerate(); break;
    case "focus-write": await activateView("write"); break;
    case "show-welcome": addWelcomeTab(true); renderTabs(); renderActiveEditor(); break;
    case "show-readme": showReadmeModal(); break;
    case "about": await openAboutModal(); break;
    case "open-world": await openFileTab("world.json", true); break;
    case "open-characters": await openFileTab("characters.json", true); break;
    case "open-relations-file": await openFileTab("relations.json", true); break;
    case "open-settings": await openFileTab("settings.json", true); break;
    case "open-relations": await activateView("relations"); break;
    case "open-memory": await activateView("memory"); break;
    case "open-timing": await activateView("timing"); break;
    case "open-comic": openComicWorkbench(); break;
    case "focus-explorer": await activateView("explorer"); break;
    case "focus-search": await activateView("search"); const s = $("#search-input"); if (s) s.focus(); break;
    case "toggle-sidebar": toggleSidebar(); break;
    case "toggle-panel": togglePanel(); break;
    case "show-stream": setPanelVisible(true); setPanelTab("stream"); break;
    case "show-console": consoleFocus(); break;
    case "show-output": setPanelVisible(true); setPanelTab("output"); break;
    case "clear-output": IDE.outputLines = []; renderOutput(); break;
    case "save": if (IDE.chapterEdit) await saveChapterEdit(); else await saveActiveFile(); break;
    case "save-all": await saveAllFiles(); break;
    case "close-editor": await closeActiveTab(); break;
    case "export-md": exportNovel("md"); break;
    case "export-txt": exportNovel("txt"); break;
    case "undo": document.execCommand("undo"); break;
    case "redo": document.execCommand("redo"); break;
    case "cut": await commandCut(); break;
    case "copy": await commandCopy(); break;
    case "paste": await commandPaste(); break;
    case "select-all": commandSelectAll(); break;
    case "command-palette": openCommandPalette(); break;
    case "quit": if (window.desktop?.quit) window.desktop.quit(); else window.close(); break;
    default: break;
  }
}

function toggleSidebar() {
  IDE.sidebarVisible = !IDE.sidebarVisible;
  updateLayoutClasses();
  renderSidebar();
}

function togglePanel() {
  setPanelVisible(!IDE.panelVisible);
  if (IDE.panelVisible) renderPanelTabs();
}

function closeMenus() {
  $$(".menu-root.open").forEach((node) => node.classList.remove("open"));
}

/* ================================================================ global events */
function bindStaticEvents() {
  // title bar menus
  $$(".menu-trigger").forEach((button) => button.addEventListener("click", (event) => {
    event.stopPropagation();
    const root = button.closest(".menu-root");
    const wasOpen = root.classList.contains("open");
    closeMenus();
    if (!wasOpen) root.classList.add("open");
  }));
  $$(".menu-dropdown button").forEach((button) => button.addEventListener("click", (event) => {
    event.stopPropagation();
    closeMenus();
    executeCommand(button.dataset.cmd);
  }));
  document.addEventListener("click", (event) => { if (!event.target.closest(".menu-root")) closeMenus(); });

  $$(".activity-btn").forEach((button) => button.addEventListener("click", () => activateView(button.dataset.view)));
  $("#tabs-actions").addEventListener("click", (event) => {
    const button = event.target.closest("button");
    if (!button) return;
    if (button.id === "btn-new-project-tab") openCreateModal();
    else if (button.id === "btn-split") activateView("library");
  });
  $("#tabs").addEventListener("auxclick", (event) => { const tab = event.target.closest(".tab"); if (tab && event.button === 1) { event.preventDefault(); closeTab(tab.dataset.tab); } });
  $$(".panel-tab").forEach((button) => button.addEventListener("click", () => setPanelTab(button.dataset.panel)));
  $("#panel-close-btn").addEventListener("click", () => setPanelVisible(false));
  $("#panel-clear-btn").addEventListener("click", clearActivePanel);
  consoleInit();
  $("#console-form").addEventListener("submit", (event) => {
    event.preventDefault();
    const input = $("#console-input");
    const value = input.value;
    input.value = "";
    runConsoleCommand(value);
  });
  $("#console-input").addEventListener("keydown", consoleKeydown);
  $$("#panel-console .console-chips [data-console-cmd]").forEach((button) => button.addEventListener("click", () => runConsoleCommand(button.dataset.consoleCmd)));

  $("#status-local").addEventListener("click", () => {
    if (!IDE.detail) { openAboutModal(); return; }
    addSpecialTab("models", true);
    renderTabs(); renderSidebar(); renderActiveEditor();
    ensureModelsCenter(); ensureRuntimeModels(true);
  });
  $("#status-embedding").addEventListener("click", () => activateView("memory"));
  $("#status-chapters").addEventListener("click", () => activateView("write"));
  $("#status-timing").addEventListener("click", () => activateView("timing"));

  // command palette
  $("#command-input").addEventListener("input", filterPalette);
  $("#command-input").addEventListener("keydown", (event) => {
    if (event.key === "ArrowDown") { event.preventDefault(); if (IDE.palette.items.length) { IDE.palette.index = (IDE.palette.index + 1) % IDE.palette.items.length; renderPalette(); } }
    else if (event.key === "ArrowUp") { event.preventDefault(); if (IDE.palette.items.length) { IDE.palette.index = (IDE.palette.index - 1 + IDE.palette.items.length) % IDE.palette.items.length; renderPalette(); } }
    else if (event.key === "Enter") { event.preventDefault(); runPaletteSelection(); }
    else if (event.key === "Escape") { event.preventDefault(); closeCommandPalette(); }
  });
  $("#command-palette").addEventListener("mousedown", (event) => { if (event.target === event.currentTarget) closeCommandPalette(); });

  // modal
  $("#modal-close").addEventListener("click", closeModal);
  $("#modal-backdrop").addEventListener("mousedown", (event) => { if (event.target === event.currentTarget && !IDE.modalBusy) closeModal(); });

  // sidebar resizer
  $("#sidebar-resizer").addEventListener("mousedown", (event) => {
    event.preventDefault();
    const startX = event.clientX, startW = $("#sidebar").getBoundingClientRect().width;
    const resizer = $("#sidebar-resizer"); resizer.classList.add("dragging");
    const move = (e) => { const width = Math.max(220, Math.min(540, startW + e.clientX - startX)); document.documentElement.style.setProperty("--sidebar-width", width + "px"); };
    const up = () => { resizer.classList.remove("dragging"); document.removeEventListener("mousemove", move); document.removeEventListener("mouseup", up); };
    document.addEventListener("mousemove", move); document.addEventListener("mouseup", up);
  });
  // panel resizer
  $("#panel-resizer").addEventListener("mousedown", (event) => {
    event.preventDefault();
    const startY = event.clientY, startH = $("#panel").getBoundingClientRect().height;
    const resizer = $("#panel-resizer"); resizer.classList.add("dragging");
    const move = (e) => { const height = Math.max(120, Math.min(window.innerHeight * 0.65, startH + startY - e.clientY)); document.documentElement.style.setProperty("--panel-height", height + "px"); };
    const up = () => { resizer.classList.remove("dragging"); document.removeEventListener("mousemove", move); document.removeEventListener("mouseup", up); };
    document.addEventListener("mousemove", move); document.addEventListener("mouseup", up);
  });

  // global shortcuts
  document.addEventListener("keydown", (event) => {
    const ctrl = event.ctrlKey || event.metaKey;
    const key = event.key.toLowerCase();
    const paletteOpen = !$("#command-palette").classList.contains("hidden");
    const modalOpen = !$("#modal-backdrop").classList.contains("hidden");
    if (event.key === "Escape") {
      if (paletteOpen) { closeCommandPalette(); return; }
      if (modalOpen) { closeModal(); return; }
      if ($(".menu-root.open")) { closeMenus(); return; }
      return;
    }
    if (paletteOpen || modalOpen) return;
    if (event.key === "F1" || (ctrl && event.shiftKey && key === "p")) { event.preventDefault(); openCommandPalette(); return; }
    if (ctrl && !event.shiftKey && key === "s") { event.preventDefault(); if (IDE.chapterEdit) saveChapterEdit(); else saveActiveFile(); return; }
    if (ctrl && !event.shiftKey && key === "b") { event.preventDefault(); toggleSidebar(); return; }
    if (ctrl && event.shiftKey && (event.key === "`" || event.key === "~")) { event.preventDefault(); consoleFocus(); return; }
    if (ctrl && !event.shiftKey && (event.key === "`" || event.key === "~")) { event.preventDefault(); togglePanel(); return; }
    if (ctrl && !event.shiftKey && event.key === "Enter") { event.preventDefault(); triggerGenerate(); return; }
    if (ctrl && event.shiftKey && key === "e") { event.preventDefault(); activateView("library"); return; }
    if (ctrl && event.shiftKey && key === "g") { event.preventDefault(); activateView("write"); return; }
    if (ctrl && event.shiftKey && key === "f") { event.preventDefault(); activateView("search"); const input = $("#search-input"); if (input) input.focus(); return; }
    if (ctrl && event.shiftKey && key === "r") { event.preventDefault(); activateView("relations"); return; }
    if (ctrl && !event.shiftKey && key === "w") { event.preventDefault(); closeActiveTab(); return; }
    if (ctrl && !event.shiftKey && key === "n") { event.preventDefault(); openCreateModal(); return; }
  });

  // native window menu bridge
  window.desktop?.onMenuAction?.((cmd) => executeCommand(cmd));
  window.desktop?.onOpenProject?.((pid) => openProjectFromSidebar(pid));
}

document.addEventListener("DOMContentLoaded", init);
