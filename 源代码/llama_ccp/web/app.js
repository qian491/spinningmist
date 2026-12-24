/* llama-ccp workbench frontend: vanilla JS, no external dependencies. */
"use strict";

const $ = (selector, root = document) => root.querySelector(selector);
const $$ = (selector, root = document) => Array.from(root.querySelectorAll(selector));

const app = {
  projects: [],
  pid: null,
  detail: null,
  tab: "library",
  library: null,
  libraryFilter: "all",
  librarySort: "updated",
  libraryView: "grid",
  libraryQuery: "",
  libraryJustCreated: null,
  dim: "trust",
  editorName: "world.json",
  editorDirty: false,
  generating: false,
  es: null,
  activePhase: null,
  jobId: null,
};

const DIM_META = {
  trust: { label: "信任", color: "#4ade80", cls: "v-trust", letter: "信" },
  affinity: { label: "好感 / 亲近", color: "#60a5fa", cls: "v-affinity", letter: "亲" },
  tension: { label: "张力 / 对抗", color: "#fb7185", cls: "v-tension", letter: "张" },
};

function h(tag, attrs = {}, ...children) {
  const node = document.createElement(tag);
  for (const [key, value] of Object.entries(attrs || {})) {
    if (value === undefined || value === null || value === false) continue;
    if (key === "class") node.className = value;
    else if (key === "text") node.textContent = value;
    else if (key === "dataset") Object.assign(node.dataset, value);
    else if (key === "style") node.style.cssText = value;
    else if (key.startsWith("on") && typeof value === "function") node.addEventListener(key.slice(2), value);
    else if (key === "value") node.value = value;
    else if (value === true) node.setAttribute(key, "");
    else node.setAttribute(key, value);
  }
  for (const child of children.flat()) {
    if (child === undefined || child === null || child === false) continue;
    node.appendChild(child instanceof Node ? child : document.createTextNode(String(child)));
  }
  return node;
}

function svgEl(tag, attrs = {}, ...children) {
  const node = document.createElementNS("http://www.w3.org/2000/svg", tag);
  for (const [key, value] of Object.entries(attrs || {})) {
    if (value !== undefined && value !== null) node.setAttribute(key, value);
  }
  for (const child of children.flat()) {
    if (child === undefined || child === null || child === false) continue;
    node.appendChild(child instanceof Node ? child : document.createTextNode(String(child)));
  }
  return node;
}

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
    } catch (err) { /* keep HTTP message */ }
    throw new Error(message);
  }
  const contentType = response.headers.get("Content-Type") || "";
  return contentType.includes("application/json") ? response.json() : response.text();
}

let toastTimer = null;
function showToast(message) {
  const node = $("#toast");
  node.textContent = message;
  node.classList.remove("hidden");
  if (toastTimer) clearTimeout(toastTimer);
  toastTimer = setTimeout(() => node.classList.add("hidden"), 2600);
}

function showError(message) {
  const box = $("#error-box");
  if (!message) { box.classList.add("hidden"); box.textContent = ""; return; }
  box.textContent = message;
  box.classList.remove("hidden");
}

function setStreamStatus(text, mode = "idle") {
  const pill = $("#stream-status");
  pill.textContent = text;
  pill.className = "status-pill " + mode;
}

function setGenerating(value) {
  app.generating = value;
  const button = $("#generate-btn");
  button.disabled = value;
  updateGenerateButtonLabel();
  const picker = $("#project-select");
  if (picker) picker.disabled = value;
  $$("#editor-save, #memory-index-btn, #memory-search-btn").forEach((el) => { el.disabled = value; });
}

/* ================================================================ PROJECT NEXUS LIBRARY */
let modalBusy = false;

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
  const time = new Date(iso).getTime();
  if (!Number.isFinite(time)) return String(iso);
  const diff = Math.max(0, Date.now() - time);
  const minutes = Math.floor(diff / 60000);
  if (minutes < 1) return "刚刚";
  if (minutes < 60) return `${minutes} 分钟前`;
  const hours = Math.floor(minutes / 60);
  if (hours < 24) return `${hours} 小时前`;
  const days = Math.floor(hours / 24);
  if (days < 30) return `${days} 天前`;
  const d = new Date(time);
  return `${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
}

function formatFullTime(iso) {
  if (!iso) return "—";
  const d = new Date(iso);
  if (!Number.isFinite(d.getTime())) return String(iso);
  const pad = (n) => String(n).padStart(2, "0");
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())} ${pad(d.getHours())}:${pad(d.getMinutes())}`;
}

function shortNodeCode(id) {
  let hash = 2166136261;
  for (const ch of String(id)) {
    hash ^= ch.codePointAt(0);
    hash = Math.imul(hash, 16777619) >>> 0;
  }
  return "NODE_" + hash.toString(16).toUpperCase().padStart(6, "0").slice(-6);
}

function parseTags(value) {
  return String(value || "").split(/[,，、\s]+/).map((tag) => tag.trim().replace(/^#+/, "")).filter(Boolean);
}

function uniqueFolderName(base) {
  const taken = new Set();
  if (app.library) {
    for (const item of app.library.projects || []) taken.add(String(item.id).toLowerCase());
    for (const item of app.library.archived || []) {
      taken.add(String(item.original_id || "").toLowerCase());
      taken.add(String(item.archive_id || "").toLowerCase());
    }
  }
  if (app.projects) for (const item of app.projects) taken.add(String(item.id).toLowerCase());
  let candidate = base;
  let index = 2;
  while (taken.has(candidate.toLowerCase())) {
    candidate = `${base}_${index}`;
    index += 1;
  }
  return candidate;
}

async function loadLibrary(showBusy = false) {
  const refreshBtn = $("#library-refresh-btn");
  if (showBusy && refreshBtn) {
    refreshBtn.disabled = true;
    refreshBtn.textContent = "↻ 扫描中…";
  }
  try {
    app.library = await api("/api/library");
    renderLibrary();
  } catch (err) {
    const grid = $("#library-grid");
    grid.replaceChildren(h("div", { class: "library-empty" }, h("div", { class: "empty-glyph", text: "ERR" }), h("h3", { text: "项目库扫描失败" }), h("p", { text: err.message })));
    $("#library-empty").classList.add("hidden");
  } finally {
    if (refreshBtn) {
      refreshBtn.disabled = false;
      refreshBtn.textContent = "↻ 重新扫描";
    }
  }
}

function renderLibraryStats(lib) {
  const stats = lib.stats || {};
  const tiles = [
    { k: "PROJECTS // 项目总数", v: stats.projects || 0, u: "部", s: `收藏 ${stats.favorites || 0} · 归档 ${stats.archived || 0}`, accent: "#22d3ee" },
    { k: "CHAPTERS // 累计章节", v: formatCompact(stats.chapters || 0), u: "章", s: `${stats.completed_projects || 0} 部连载中 · ${stats.draft_projects || 0} 部待开篇`, accent: "#818cf8" },
    { k: "WORDS // 累计正文", v: formatCompact(stats.words || 0), u: "字", s: "只统计已生成并保存的正文", accent: "#2dd4bf" },
    { k: "VECTORS // 记忆片段", v: formatCompact(stats.memory_chunks || 0), u: "条", s: `${stats.characters || 0} 个角色 · bge-m3 自动入库`, accent: "#f472b6" },
  ];
  const wrap = $("#lib-stats");
  wrap.replaceChildren();
  for (const tile of tiles) {
    wrap.appendChild(h("div", { class: "stat-tile", style: `--tile-accent:${tile.accent}` },
      h("div", { class: "k", text: tile.k }),
      h("div", { class: "v" }, String(tile.v), h("span", { class: "u", text: tile.u })),
      h("div", { class: "s", text: tile.s })));
  }
  const system = lib.system || {};
  $("#lib-primary-model").textContent = system.primary_model || "—";
  $("#lib-embedding-model").textContent = system.embedding_enabled === false ? "DISABLED" : (system.embedding_model || "—");
  $("#lib-scan-time").textContent = formatFullTime(lib.updated_at).slice(11);
}

function projectMatchesQuery(item, query) {
  if (!query) return true;
  const haystack = [item.title, item.premise, item.id, item.original_id, ...(item.tags || []), ...(item.character_names || [])]
    .filter(Boolean).join(" ").toLowerCase();
  return query.toLowerCase().split(/\s+/).filter(Boolean).every((token) => haystack.includes(token));
}

function sortLibraryItems(items, sortKey) {
  const byNumberDesc = (key) => (a, b) => Number(b[key] || 0) - Number(a[key] || 0);
  const byTimeDesc = (key) => (a, b) => new Date(b[key] || 0).getTime() - new Date(a[key] || 0).getTime();
  const sorted = items.slice();
  if (sortKey === "rounds") sorted.sort(byNumberDesc("rounds"));
  else if (sortKey === "words") sorted.sort(byNumberDesc("words"));
  else if (sortKey === "created") sorted.sort(byTimeDesc("created_at"));
  else if (sortKey === "title") sorted.sort((a, b) => String(a.title || "").localeCompare(String(b.title || ""), "zh-CN"));
  else sorted.sort(byTimeDesc("updated_at"));
  return sorted;
}

function renderLibrary() {
  const lib = app.library;
  if (!lib) return;
  renderLibraryStats(lib);
  const active = lib.projects || [];
  const archived = lib.archived || [];
  const counts = {
    all: active.length,
    writing: active.filter((item) => item.rounds > 0).length,
    empty: active.filter((item) => item.rounds === 0).length,
    favorite: active.filter((item) => item.favorite).length,
    archived: archived.length,
  };
  for (const key of Object.keys(counts)) {
    const node = $(`#count-${key}`);
    if (node) node.textContent = counts[key];
  }
  const validFilters = ["all", "writing", "empty", "favorite", "archived"];
  if (!validFilters.includes(app.libraryFilter)) app.libraryFilter = "all";
  $$("#library-filters .chip").forEach((button) => button.classList.toggle("active", button.dataset.filter === app.libraryFilter));
  let items;
  if (app.libraryFilter === "archived") {
    items = archived.map((item) => ({ ...item, archived: true }));
  } else {
    items = active.filter((item) => {
      if (app.libraryFilter === "writing") return item.rounds > 0;
      if (app.libraryFilter === "empty") return item.rounds === 0;
      if (app.libraryFilter === "favorite") return item.favorite;
      return true;
    });
  }
  items = sortLibraryItems(items.filter((item) => projectMatchesQuery(item, app.libraryQuery)), app.librarySort);
  const grid = $("#library-grid");
  grid.classList.toggle("list-view", app.libraryView === "list");
  grid.replaceChildren();
  const emptyBox = $("#library-empty");
  if (!items.length) {
    emptyBox.classList.remove("hidden");
    let heading = "没有符合条件的项目";
    let text = "换一个关键词，或切换上方的筛选条件。";
    let glyph = "∅";
    if (app.libraryFilter === "archived") { heading = "归档区是空的"; text = "在项目卡片上点击“归档”，项目会安全地移到 projects/_archive，可随时在这里恢复。"; glyph = "◇"; }
    else if (!active.length) { heading = "项目库还是空的"; text = "点击右上角“+ 新建项目”，从示例模板开始，或从空白世界创建第一步。"; glyph = "＋"; }
    else if (app.libraryFilter === "favorite") { heading = "还没有收藏的项目"; text = "点击卡片封面右上角的星标，把正在写的作品收藏起来。"; glyph = "☆"; }
    emptyBox.replaceChildren(
      h("div", { class: "empty-glyph", text: glyph }), h("h3", { text: heading }), h("p", { text })
    );
  } else {
    emptyBox.classList.add("hidden");
    for (const item of items) grid.appendChild(buildProjectCard(item, Boolean(item.archived)));
  }
}

function buildProjectCard(item, archived) {
  const accent = item.accent || "#22d3ee";
  const statusClass = archived ? "archived" : (item.running ? "running" : (item.rounds > 0 ? "" : "empty"));
  const statusText = archived ? "ARCHIVED // 已归档" : (item.running ? "GENERATING // 生成中" : (item.rounds > 0 ? "IN PROGRESS // 连载中" : "STANDBY // 待开篇"));
  const card = h("article", {
    class: "project-card" + (archived ? " archived" : "") + (app.libraryJustCreated === item.id ? " just-created" : ""),
    "data-project": item.id,
    style: `--accent:${accent}`,
  });
  const topline = h("div", { class: "card-topline" }, h("span", { class: "status-badge " + statusClass, text: statusText }));
  if (!archived) {
    topline.appendChild(h("button", {
      type: "button", class: "card-fav" + (item.favorite ? " active" : ""), title: item.favorite ? "取消收藏" : "收藏此项目",
      "aria-label": item.favorite ? "取消收藏" : "收藏此项目",
      text: item.favorite ? "★" : "☆",
      onclick: (event) => { event.stopPropagation(); toggleFavorite(item, !item.favorite); },
    }));
  }
  const cover = h("div", { class: "card-cover" },
    topline,
    h("div", { class: "cover-code", text: `${shortNodeCode(item.id)}${item.seed !== undefined ? " · SEED " + item.seed : ""}` }),
    h("div", { class: "cover-title", text: item.title || item.id }),
    h("div", { class: "cover-initial", text: Array.from(String(item.title || item.id))[0] || "N" }));
  const tagsWrap = h("div", { class: "card-tags" });
  for (const tag of item.tags || []) tagsWrap.appendChild(h("span", { class: "tag", text: "#" + tag }));
  if (!archived) {
    tagsWrap.appendChild(h("button", {
      type: "button", class: "tag tag-add", text: (item.tags && item.tags.length) ? "＋ 标签" : "＋ 添加标签",
      title: "编辑标签", onclick: (event) => { event.stopPropagation(); openTagsModal(item); },
    }));
  }
  if (!(item.tags && item.tags.length) && archived) tagsWrap.appendChild(h("span", { class: "tag", text: "未添加标签" }));
  const premise = h("p", { class: "card-premise", text: item.premise || "还没有填写一句话简介。" });
  const metrics = h("div", { class: "card-metrics" },
    h("div", { class: "metric" }, h("div", { class: "mv" }, String(item.rounds ?? 0), h("small", { text: "章" })), h("div", { class: "ml", text: "已生成" })),
    h("div", { class: "metric" }, h("div", { class: "mv", text: formatCompact(item.words ?? 0) }), h("div", { class: "ml", text: "正文字数" })),
    h("div", { class: "metric" }, h("div", { class: "mv" }, String(item.memory_chunks ?? 0), h("small", { text: "条" })), h("div", { class: "ml", text: "记忆片段" })),
    h("div", { class: "metric" }, h("div", { class: "mv" }, String(item.characters ?? 0), h("small", { text: "人" })), h("div", { class: "ml", text: "角色" })),
  );
  const footLeft = archived ? `原项目 ${item.original_id || item.id}` : `${shortNodeCode(item.id)} · ${item.events_cards ? item.events_cards + " 张事件卡" : "本地项目"}`;
  const footRight = archived ? `归档于 ${formatRelative(item.archived_at)}` : `更新于 ${formatRelative(item.updated_at)}`;
  const foot = h("div", { class: "card-foot", title: archived ? `归档时间：${formatFullTime(item.archived_at)}` : `创建：${formatFullTime(item.created_at)} · 更新：${formatFullTime(item.updated_at)}` },
    h("span", { class: "mono", text: footLeft }), h("span", { class: "mono", text: footRight }));
  const actions = h("div", { class: "card-actions" });
  if (archived) {
    actions.appendChild(h("button", { type: "button", class: "card-btn restore-btn", text: "↺ 恢复到项目库", onclick: () => openRestoreModal(item) }));
  } else {
  actions.appendChild(h("button", { type: "button", class: "card-btn open-btn", text: "进入写作 →", onclick: () => openProjectFromLibrary(item.id) }));
    actions.appendChild(h("button", { type: "button", class: "card-btn", text: "克隆", title: "复制设定文件为一个新项目", onclick: () => openCloneModal(item) }));
    actions.appendChild(h("button", { type: "button", class: "card-btn danger", text: "归档", title: "移入归档区，可恢复", onclick: () => openArchiveModal(item) }));
  }
  const body = h("div", { class: "card-body" }, premise, tagsWrap, metrics, foot);
  const main = h("div", { class: "card-main" }, body, actions);
  card.appendChild(cover);
  card.appendChild(main);
  return card;
}

async function refreshProjectPickerOnly(selectId) {
  const data = await api("/api/projects");
  app.projects = data.projects || [];
  const picker = $("#project-select");
  const previous = selectId || picker.value;
  picker.replaceChildren();
  for (const project of app.projects) picker.appendChild(h("option", { value: project.id, text: `${project.title} · ${project.rounds} 章` }));
  if (previous && app.projects.some((project) => project.id === previous)) picker.value = previous;
  else if (app.projects.length) picker.value = app.projects[0].id;
}

function renderNoActiveProject() {
  $("#project-select").replaceChildren();
  $("#book-title").textContent = "暂无进行中的项目";
  $("#book-stats").textContent = "可以在“项目库”里新建或恢复一个项目。";
  $("#premise").textContent = "";
  $("#premise").style.display = "none";
  $("#model-badge").textContent = "本地模型 · 等待项目";
  $("#next-round-badge").textContent = "";
  const empty = h("div", { class: "empty" }, h("p", { text: "项目库是空的。" }), h("p", { text: "双击启动器后，在“项目库”页签点击“+ 新建项目”开始；也可以恢复归档项目。" }));
  $("#reader").replaceChildren(empty);
  $("#relation-graph").replaceChildren();
  $("#relation-table-wrap").replaceChildren();
  $("#memory-results").replaceChildren();
  $("#timing-body").replaceChildren();
  $("#chapter-time").replaceChildren();
  $("#round-wall").replaceChildren();
  $("#generate-btn").disabled = true;
  $("#export-md").disabled = true;
  $("#export-txt").disabled = true;
}

async function syncLibrarySelection(preferredPid = null) {
  await refreshProjectPickerOnly(preferredPid);
  let target = preferredPid && app.projects.some((project) => project.id === preferredPid) ? preferredPid : null;
  if (!target) target = app.pid && app.projects.some((project) => project.id === app.pid) ? app.pid : null;
  if (!target && app.projects.length) target = app.projects[0].id;
  if (target) {
    await loadProject(target);
    const picker = $("#project-select");
    if (picker) picker.value = target;
    const disabled = app.generating || app.pid !== target;
    $("#generate-btn").disabled = disabled;
    $("#export-md").disabled = false;
    $("#export-txt").disabled = false;
  } else {
    app.pid = null;
    app.detail = null;
    renderNoActiveProject();
  }
  if (app.tab === "library") {
    $$(".tab-btn").forEach((button) => button.classList.toggle("active", button.dataset.tab === "library"));
    $$(".tab-panel").forEach((panel) => panel.classList.toggle("active", panel.id === "tab-library"));
  }
  renderLibrary();
}

async function openProjectFromLibrary(id) {
  if (app.generating) { showToast("正在生成章节，请等待本轮完成后再切换项目"); return; }
  try {
    app.editorDirty = false;
    await loadProject(id);
    switchTab("write");
    showToast(`已打开《${app.detail.title}》`);
    window.scrollTo({ top: 0, behavior: "smooth" });
  } catch (err) { showToast("打开失败：" + err.message); }
}

async function toggleFavorite(item, nextValue) {
  try {
    const response = await api(`/api/projects/${encodeURIComponent(item.id)}/meta`, { method: "PUT", body: { favorite: nextValue } });
    app.library = response.library;
    renderLibrary();
    showToast(nextValue ? `已收藏《${item.title}》` : `已取消收藏《${item.title}》`);
  } catch (err) { showToast("更新收藏失败：" + err.message); }
}

/* ---- modals ---- */
function openModal(eyebrow, title, content) {
  $("#modal-eyebrow").textContent = eyebrow;
  $("#modal-title").textContent = title;
  $("#modal-body").replaceChildren(content);
  $("#modal-backdrop").classList.remove("hidden");
  document.body.style.overflow = "hidden";
  requestAnimationFrame(() => {
    const first = content.querySelector("input[type=text]:not(:disabled), textarea, select");
    if (first) { try { first.focus(); } catch (err) { /* ignore */ } }
  });
}

function closeModal() {
  if (modalBusy) return;
  $("#modal-backdrop").classList.add("hidden");
  $("#modal-body").replaceChildren();
  document.body.style.overflow = "";
}

function modalCancelButton(label = "取消") {
  return h("button", { type: "button", class: "ghost-btn", text: label, onclick: closeModal });
}

function fieldBlock(labelText, inputNode, helpText, forId) {
  const group = h("div", { class: "field" }, h("label", { for: forId, text: labelText }), inputNode);
  if (helpText) group.appendChild(h("p", { class: "form-help", text: helpText }));
  return group;
}

function openCreateModal() {
  if (!app.library) return;
  const templates = app.library.templates || [];
  const defaultName = uniqueFolderName("new_novel");
  const titleInput = h("input", { type: "text", name: "title", id: "create-title", maxlength: "80", placeholder: "例如：星海遗卷、长夜列车…", autocomplete: "off" });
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
  const submit = h("button", { type: "submit", class: "primary-btn", text: "创建项目" });
  const form = h("form", { class: "modal-form" },
    fieldBlock("作品标题 *", titleInput, null, "create-title"),
    fieldBlock("项目目录名 *", nameInput, "保存到 projects/<目录名>；可用中文、字母、数字、下划线、短横线，1–48 字符，不能以 . 或 _ 开头。", "create-name"),
    h("div", { class: "field" }, h("span", { class: "field-label-row", text: "起始模板" }), templateGrid),
    fieldBlock("一句话简介（可选）", premiseInput, null, "create-premise"),
    h("div", { class: "form-row" },
      fieldBlock("标签（可选）", tagsInput, "最多 8 个，用逗号或空格分隔", "create-tags"),
      fieldBlock("随机种子（可选）", seedInput, "整数；留空沿用模板种子", "create-seed")),
    errorBox,
    h("div", { class: "modal-actions" }, modalCancelButton(), submit));
  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    if (modalBusy) return;
    errorBox.classList.add("hidden");
    modalBusy = true;
    submit.disabled = true;
    submit.textContent = "正在创建…";
    const checked = form.querySelector("input[name=template]:checked");
    const payload = {
      name: nameInput.value.trim(), title: titleInput.value.trim(),
      template: checked ? checked.value : (templates[0] ? templates[0].id : "blank"),
      premise: premiseInput.value.trim(), tags: parseTags(tagsInput.value),
    };
    if (seedInput.value.trim() !== "") payload.seed = seedInput.value.trim();
    try {
      const result = await api("/api/library/create", { method: "POST", body: payload });
      app.library = result.library;
      app.libraryJustCreated = result.id;
      app.libraryFilter = "all";
      app.libraryQuery = "";
      $("#library-search").value = "";
      modalBusy = false;
      closeModal();
      await syncLibrarySelection(result.id);
    showToast(`已创建《${result.summary.title}》，点击卡片“进入写作”开始写作`);
      setTimeout(() => { if (app.libraryJustCreated === result.id) app.libraryJustCreated = null; }, 3000);
    } catch (err) {
      modalBusy = false;
      submit.disabled = false;
      submit.textContent = "创建项目";
      errorBox.textContent = err.message;
      errorBox.classList.remove("hidden");
    }
  });
  openModal("NEW PROJECT // CREATE", "新建小说项目", form);
}

function openCloneModal(item) {
  const defaultName = uniqueFolderName(`${item.id}_copy`);
  const titleInput = h("input", { type: "text", id: "clone-title", maxlength: "80", value: `${item.title} · 副本`, autocomplete: "off" });
  const nameInput = h("input", { type: "text", id: "clone-name", maxlength: "48", value: defaultName, autocomplete: "off" });
  const tagsInput = h("input", { type: "text", id: "clone-tags", value: (item.tags || []).join("，"), autocomplete: "off" });
  const preview = h("div", { class: "meta-preview" },
    h("span", {}, "源项目 ", h("b", { text: `《${item.title}》` })),
    h("span", { text: `· ${item.rounds} 章 / ${formatNumber(item.words)} 字` }),
    h("span", { text: `· ${item.characters || 0} 个角色` }),
    h("span", { text: "· 只复制设定文件，不复制旧章节与向量库（全新开篇）" }));
  const errorBox = h("div", { class: "form-error hidden" });
  const submit = h("button", { type: "submit", class: "primary-btn", text: "克隆为新项目" });
  const form = h("form", { class: "modal-form" },
    preview,
    fieldBlock("新项目标题 *", titleInput, null, "clone-title"),
    fieldBlock("新项目目录名 *", nameInput, "设定文件（world / characters / relations / settings）会复制到新目录，归档与旧进度不会复制。", "clone-name"),
    fieldBlock("标签", tagsInput, "可修改；留空表示没有标签", "clone-tags"),
    errorBox,
    h("div", { class: "modal-actions" }, modalCancelButton(), submit));
  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    if (modalBusy) return;
    errorBox.classList.add("hidden");
    modalBusy = true;
    submit.disabled = true;
    submit.textContent = "正在克隆…";
    try {
      const result = await api("/api/library/clone", {
        method: "POST",
        body: { source_id: item.id, name: nameInput.value.trim(), title: titleInput.value.trim(), tags: parseTags(tagsInput.value) },
      });
      app.library = result.library;
      app.libraryJustCreated = result.id;
      modalBusy = false;
      closeModal();
      await syncLibrarySelection(null);
      showToast(`已克隆为《${result.summary.title}》（新项目 ${result.id}）`);
      setTimeout(() => { if (app.libraryJustCreated === result.id) app.libraryJustCreated = null; }, 3000);
    } catch (err) {
      modalBusy = false;
      submit.disabled = false;
      submit.textContent = "克隆为新项目";
      errorBox.textContent = err.message;
      errorBox.classList.remove("hidden");
    }
  });
  openModal("CLONE WORLD // 克隆设定", "克隆项目", form);
}

function openTagsModal(item) {
  const input = h("input", { type: "text", id: "tags-input", value: (item.tags || []).join("，"), placeholder: "如：悬疑, 港城, 群像", autocomplete: "off" });
  const errorBox = h("div", { class: "form-error hidden" });
  const submit = h("button", { type: "submit", class: "primary-btn", text: "保存标签" });
  const preview = h("div", { class: "card-tags" });
  const renderPreview = () => {
    preview.replaceChildren();
    const tags = parseTags(input.value);
    if (!tags.length) { preview.appendChild(h("span", { class: "tag", text: "暂无标签" })); return; }
    for (const tag of tags) preview.appendChild(h("span", { class: "tag", text: "#" + tag }));
  };
  input.addEventListener("input", renderPreview);
  renderPreview();
  const form = h("form", { class: "modal-form" },
    fieldBlock("标签", input, "最多 8 个，用逗号、空格或顿号分隔；单个标签不超过 16 个字符。标签会显示在项目卡片上，并立即参与搜索。", "tags-input"),
    preview, errorBox,
    h("div", { class: "modal-actions" }, modalCancelButton(), submit));
  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    if (modalBusy) return;
    errorBox.classList.add("hidden");
    modalBusy = true;
    submit.disabled = true;
    try {
      const response = await api(`/api/projects/${encodeURIComponent(item.id)}/meta`, { method: "PUT", body: { tags: parseTags(input.value) } });
      app.library = response.library;
      modalBusy = false;
      closeModal();
      renderLibrary();
      showToast(`已更新《${item.title}》的标签`);
    } catch (err) {
      modalBusy = false;
      submit.disabled = false;
      errorBox.textContent = err.message;
      errorBox.classList.remove("hidden");
    }
  });
  openModal("PROJECT TAGS // 分类", `编辑标签 · 《${item.title}》`, form);
}

function openArchiveModal(item) {
  const submit = h("button", { type: "submit", class: "primary-btn danger-primary", text: "确认归档" });
  const errorBox = h("div", { class: "form-error hidden" });
  const form = h("form", { class: "modal-form" },
    h("div", { class: "meta-preview" }, h("span", {}, "将归档 ", h("b", { text: `《${item.title}》` }), "（" + item.rounds + " 章 · " + formatNumber(item.words) + " 字）")),
    h("p", { class: "form-help", text: "项目整个文件夹会移动到 projects/_archive/，章节、设定、关系、向量记忆、计时记录都会完整保留，随时可以恢复。归档后不再出现在默认项目列表中。" }),
    errorBox,
    h("div", { class: "modal-actions" }, modalCancelButton("先不归档"), submit));
  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    if (modalBusy) return;
    errorBox.classList.add("hidden");
    modalBusy = true;
    submit.disabled = true;
    submit.textContent = "正在归档…";
    try {
      const response = await api(`/api/projects/${encodeURIComponent(item.id)}/archive`, { method: "POST", body: {} });
      app.library = response.library;
      modalBusy = false;
      closeModal();
      await syncLibrarySelection(null);
      showToast(`《${item.title}》已归档，可在“归档”筛选里恢复`);
    } catch (err) {
      modalBusy = false;
      submit.disabled = false;
      submit.textContent = "确认归档";
      errorBox.textContent = err.message;
      errorBox.classList.remove("hidden");
    }
  });
  openModal("ARCHIVE PROJECT // 安全归档", "归档项目", form);
}

function openRestoreModal(item) {
  const submit = h("button", { type: "submit", class: "primary-btn", text: "恢复到项目库" });
  const errorBox = h("div", { class: "form-error hidden" });
  const form = h("form", { class: "modal-form" },
    h("div", { class: "meta-preview" }, h("span", {}, "将恢复 ", h("b", { text: `《${item.title}》` }), " · 原项目 " + (item.original_id || item.id))),
    h("p", { class: "form-help", text: `恢复到 projects/${item.original_id || "restored"}；如果目录名已被占用，会自动加 -restored 后缀。原有章节、关系、向量记忆与收藏标签都会保留。` }),
    errorBox,
    h("div", { class: "modal-actions" }, modalCancelButton(), submit));
  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    if (modalBusy) return;
    errorBox.classList.add("hidden");
    modalBusy = true;
    submit.disabled = true;
    submit.textContent = "正在恢复…";
    try {
      const result = await api("/api/library/restore", { method: "POST", body: { archive_id: item.archive_id } });
      app.library = result.library;
      app.libraryJustCreated = result.id;
      modalBusy = false;
      closeModal();
      await syncLibrarySelection(result.id);
      showToast(`已恢复《${result.summary.title}》为项目 ${result.id}`);
      setTimeout(() => { if (app.libraryJustCreated === result.id) app.libraryJustCreated = null; }, 3000);
    } catch (err) {
      modalBusy = false;
      submit.disabled = false;
      submit.textContent = "恢复到项目库";
      errorBox.textContent = err.message;
      errorBox.classList.remove("hidden");
    }
  });
  openModal("RESTORE ARCHIVE // 恢复项目", "恢复归档项目", form);
}

function setLibraryView(view) {
  app.libraryView = view === "list" ? "list" : "grid";
  $("#library-view-grid").classList.toggle("active", app.libraryView === "grid");
  $("#library-view-list").classList.toggle("active", app.libraryView === "list");
  renderLibrary();
}

/* ---------------------------------------------------------------- loading */
async function loadProjects() {
  const data = await api("/api/projects");
  app.projects = data.projects || [];
  const picker = $("#project-select");
  picker.replaceChildren();
  if (!app.projects.length) {
    $("#reader").replaceChildren(h("div", { class: "empty", text: "还没有项目。先在终端运行：python novel.py new my_novel --from examples/mist_harbor" }));
    switchTab("library");
    await loadLibrary();
    return;
  }
  let wanted = null;
  try { wanted = localStorage.getItem("llama-ccp-pid"); } catch (err) { /* ignore */ }
  if (!wanted || !app.projects.some((p) => p.id === wanted)) wanted = app.projects[0].id;
  for (const project of app.projects) {
    picker.appendChild(h("option", { value: project.id, text: `${project.title} · ${project.rounds} 章` }));
  }
  picker.value = wanted;
  await loadProject(wanted);
  const hashTab = (location.hash || "").replace(/^#/, "");
  if (["library", "write", "relations", "memory", "timing", "settings"].includes(hashTab)) switchTab(hashTab);
  else switchTab("library");
}

async function loadProject(pid) {
  const detail = await api(`/api/projects/${encodeURIComponent(pid)}`);
  app.pid = pid;
  app.detail = detail;
  try { localStorage.setItem("llama-ccp-pid", pid); } catch (err) { /* ignore */ }
  const picker = $("#project-select");
  if (picker) picker.value = pid;
  renderAll();
  if (app.tab === "memory") await loadMemoryList();
  if (app.tab === "settings" && !app.editorDirty) await loadEditor(app.editorName);
}

function renderAll() {
  if (!app.detail) return;
  document.title = `${app.detail.title} · Spinning Mist`;
  $("#generate-btn").disabled = app.generating || !app.detail;
  $("#export-md").disabled = false;
  $("#export-txt").disabled = false;
  renderHeader();
  renderReader();
  renderDiceControls();
  renderWriteProgress();
  renderRelations();
  renderTiming();
  renderMemoryStats();
}

function renderHeader() {
  const d = app.detail;
  $("#book-title").textContent = `《${d.title}》`;
  const totalChars = d.rounds.reduce((sum, r) => sum + (r.prose || "").replace(/\s/g, "").length, 0);
  $("#book-stats").textContent = `已完成 ${d.rounds.length} 章 · 正文约 ${totalChars} 字 · 随机种子 ${d.seed} · ${d.models.primary}`;
  const premise = $("#premise");
  premise.textContent = d.premise || "";
  premise.style.display = d.premise ? "" : "none";
  $("#model-badge").textContent = `本地模型 · ${d.models.primary}`;
  $("#model-badge").title = `${d.models.primary_base_url}（${d.models.primary_mode}）`;
  $("#next-round-badge").textContent = `下一章：第 ${d.next_round} 章`;
}

/* ---------------------------------------------------------------- 2000-char target / 剧情分叉 */
function webChapterProgress(record = null) {
  const d = app.detail;
  if (!d) return { hasChapter: false, number: 1, chars: 0, target: 0, remaining: 0, needsFork: false, forks: 0, pct: 0 };
  const target = Number(d.chapter_target_chars || (d.dice && d.dice.chapter_target_chars) || 0);
  const rounds = d.rounds || [];
  const latest = rounds.length ? rounds[rounds.length - 1] : null;
  const rec = record || latest;
  if (!rec) return { hasChapter: false, number: 1, chars: 0, target, remaining: target, needsFork: false, forks: 0, pct: 0 };
  const chars = String(rec.prose || "").replace(/\s/g, "").length;
  return {
    hasChapter: true, number: rec.number, chars, target,
    remaining: Math.max(0, target - chars),
    needsFork: target > 0 && chars < target,
    forks: (rec.forks || []).length,
    pct: target > 0 ? Math.min(100, Math.round((chars / target) * 1000) / 10) : 100,
  };
}

function isForkMode() {
  const progress = webChapterProgress();
  return Boolean(progress.hasChapter && progress.needsFork);
}

function updateGenerateButtonLabel() {
  const button = $("#generate-btn");
  if (!button) return;
  const progress = webChapterProgress();
  const fork = progress.hasChapter && progress.needsFork;
  if (app.generating) button.textContent = fork ? "正在生成剧情分叉…" : "正在生成第 " + (app.detail ? app.detail.next_round : "?") + " 章…";
  else button.textContent = fork ? `生成剧情分叉 · 续入第 ${progress.number} 章` : "生成下一章";
}

function renderWriteProgress() {
  const d = app.detail;
  if (!d) return;
  const progress = webChapterProgress();
  const fork = progress.hasChapter && progress.needsFork;
  const box = $("#chapter-progress-box");
  const title = $("#write-panel-title");
  if (title) title.textContent = fork ? `第 ${progress.number} 章 · 剧情分叉续写` : "推进下一章";
  $("#next-round-badge").textContent = fork
    ? `未满 ${progress.chars}/${progress.target} 字`
    : `下一章：第 ${d.next_round} 章`;
  if (box) {
    box.classList.toggle("hidden", !progress.hasChapter || !progress.target);
    box.replaceChildren();
    if (progress.hasChapter && progress.target) {
      box.appendChild(h("div", { class: "chapter-progress-head" },
        h("b", { text: `第 ${progress.number} 章进度 ${progress.chars}/${progress.target} 字` }),
        h("span", { class: fork ? "fork-tag" : "done-tag", text: fork ? `剧情分叉待续 · 还差 ${progress.remaining} 字` : "已写满" })));
      box.appendChild(h("div", { class: "chapter-progress-track" }, h("i", { class: fork ? "" : "full", style: `width:${progress.pct}%` })));
      box.appendChild(h("p", { text: fork
        ? `本章未满 ${progress.target} 字，本次生成会作为本章内的剧情分叉续写（已分叉 ${progress.forks} 次）；新字数只计入第 ${progress.number} 章，不会计入下一章。写满后才开启第 ${d.next_round} 章。`
        : `第 ${progress.number} 章已写满（${progress.forks} 次剧情分叉）；下一次生成开启第 ${d.next_round} 章。` }));
    }
  }
  const disabledForFork = fork;
  ["#dice-category", "#dice-card", "#dice-outcome"].forEach((selector) => { const el = $(selector); if (el) el.disabled = disabledForFork; });
  updateDicePanelState();
  if (!app.generating) $("#generate-btn").disabled = !app.detail;
  updateGenerateButtonLabel();
}

/* ---------------------------------------------------------------- reader */
function rollChip(label, value, tone = "") {
  return h("span", { class: "rng-chip " + tone }, h("b", { text: label + " " }), value);
}

function renderReader() {
  const reader = $("#reader");
  const d = app.detail;
  reader.replaceChildren();
  if (!d.rounds.length) {
    reader.appendChild(h("div", { class: "empty" }, h("p", { text: "故事还没有开始。" }), h("p", { text: "在右侧写一句导演指示（或留空），点击“生成下一章”。骰子会抽出事件、结局、出镜角色与剧情分支。" })));
    return;
  }
  for (const record of d.rounds) {
    const article = h("article", { class: "chapter", "data-round": record.number });
    const head = h("div", { class: "chapter-head" },
      h("h3", { text: `第 ${record.number} 章` }),
      h("span", { class: "chapter-meta", text: `事件：${record.event.category} · 结局：${record.outcome.name} · 出镜：${record.cast.join("、")}` })
    );
    article.appendChild(head);
    const chips = h("div", { class: "rng-strip" });
    const manual = record.manual_dice && Object.keys(record.manual_dice).length ? "（含手动骰子）" : "";
    chips.appendChild(rollChip("事件", `${record.event.category} · 第 ${record.event.text.slice(0, 24)}${record.event.text.length > 24 ? "…" : ""}`));
    chips.appendChild(rollChip("结局", `d6=${record.outcome.roll} → ${record.outcome.name}${manual}`));
    chips.appendChild(rollChip("出镜", record.cast.join("、")));
    chips.appendChild(rollChip("分支", `d${record.options.length} = ${record.chosen_index}`));
    article.appendChild(chips);
    const body = h("div", { class: "chapter-body" });
    const paragraphs = (record.prose || "").split(/\n+/).map((p) => p.trim()).filter(Boolean);
    for (const paragraph of paragraphs) body.appendChild(h("p", { text: paragraph }));
    article.appendChild(body);
    article.appendChild(renderRoundDetails(record));
    reader.appendChild(article);
  }
  requestAnimationFrame(() => { reader.scrollTop = reader.scrollHeight; });
}

function renderRoundDetails(record) {
  const details = h("details", { class: "round-details" });
  details.appendChild(h("summary", { text: "查看骰子记录、候选分支与角色排练素材" }));
  const box = h("div", { class: "details-inner" });
  const rolls = h("div");
  for (const roll of record.rolls || []) {
    const value = roll.kind === "cast"
      ? `${roll.result}${roll.forced ? "（事件卡点名）" : `（加权票 ${roll.roll} / 总权重 ${roll.total_weight}）`}`
      : `${roll.roll} → ${roll.result}`;
    rolls.appendChild(h("p", {}, h("span", { class: "label", text: `${roll.label}${roll.manual ? "（手动）" : ""}：` }), value));
  }
  box.appendChild(rolls);
  if (record.user_note) box.appendChild(h("p", {}, h("span", { class: "label", text: "作者指示：" }), record.user_note));
  box.appendChild(h("p", {}, h("span", { class: "label", text: "全部候选走向：" })));
  record.options.forEach((option, index) => {
    box.appendChild(h("p", { text: `${index + 1}. ${option}${index + 1 === record.chosen_index ? "  ← 抽中" : ""}` }));
  });
  for (const line of record.dialogue || []) {
    box.appendChild(h("p", {}, h("span", { class: "label", text: `${line.character} 的表演素材：` })));
    box.appendChild(h("p", { text: line.text }));
  }
  for (const fork of record.forks || []) {
    box.appendChild(h("p", { class: "fork-record-title", text: `剧情分叉 ${fork.index}（续入本章 +${fork.words_added} 字；累计 ${fork.words_total} 字）` }));
    box.appendChild(h("p", {}, h("span", { class: "label", text: `走向 ${fork.chosen_index}/${fork.options.length}：` }), fork.direction));
    (fork.options || []).forEach((option, index) => box.appendChild(h("p", { text: `${index + 1}. ${option}${index + 1 === fork.chosen_index ? "  ← 抽中" : ""}` })));
    for (const line of fork.dialogue || []) {
      box.appendChild(h("p", {}, h("span", { class: "label", text: `剧情分叉 ${fork.index} · ${line.character} 的表演素材：` })));
      box.appendChild(h("p", { text: line.text }));
    }
  }
  details.appendChild(box);
  return details;
}

/* ---------------------------------------------------------------- dice */
function renderDiceControls() {
  const dice = app.detail.dice;
  const category = $("#dice-category");
  const card = $("#dice-card");
  const outcome = $("#dice-outcome");
  const branch = $("#dice-branch");
  const previous = { category: category.value, card: card.value, outcome: outcome.value, branch: branch.value };
  category.replaceChildren(h("option", { value: "", text: "自动（1d" + dice.categories.length + "）" }));
  dice.categories.forEach((item, index) => category.appendChild(h("option", { value: String(index + 1), text: `${index + 1}. ${item.name}（${item.count} 张）` })));
  const maxCards = Math.max(...dice.categories.map((item) => item.count));
  card.replaceChildren(h("option", { value: "", text: "自动" }));
  for (let index = 1; index <= maxCards; index += 1) card.appendChild(h("option", { value: String(index), text: `第 ${index} 张` }));
  outcome.replaceChildren(h("option", { value: "", text: "自动（1d6）" }));
  for (let face = 1; face <= 6; face += 1) {
    const match = dice.outcomes.find((item) => face >= item.min && face <= item.max);
    outcome.appendChild(h("option", { value: String(face), text: `${face} → ${match ? match.name : ""}` }));
  }
  branch.replaceChildren(h("option", { value: "", text: "自动（1d" + dice.options_count + "）" }));
  for (let index = 1; index <= dice.options_count; index += 1) branch.appendChild(h("option", { value: String(index), text: `分支 ${index}` }));
  category.value = previous.category;
  card.value = previous.card;
  outcome.value = previous.outcome;
  branch.value = previous.branch;
  updateDicePanelState();
}

function updateDicePanelState() {
  const manual = $("#manual-dice-toggle").checked;
  const fork = isForkMode();
  $("#dice-panel").classList.toggle("disabled", !manual);
  $("#dice-hint").textContent = manual
    ? (fork
      ? "当前为本章剧情分叉：仅“剧情分支”可手动指定；事件类别、事件卡与结局骰已在开章时固定，不能更改。"
      : "手动骰子已开启：选中的骰子直接采用你指定的点数，未选的仍自动掷出；记录会标记“手动”。")
    : (fork
      ? "当前为本章剧情分叉：沿用本章事件、结局与出镜角色；打开开关后仅可手动指定“剧情分支”点数。"
      : "关闭开关时全部由随机数决定；打开后仅覆盖你选中的骰子，其余仍自动掷出，并在记录中标记“手动”。");
}

function collectOverrides() {
  if (!$("#manual-dice-toggle").checked) return {};
  const overrides = {};
  const pairs = isForkMode()
    ? [["#dice-branch", "branch"]]
    : [["#dice-category", "event_category"], ["#dice-card", "event_card"], ["#dice-outcome", "outcome"], ["#dice-branch", "branch"]];
  for (const [selector, key] of pairs) {
    const value = $(selector).value;
    if (value !== "") overrides[key] = parseInt(value, 10);
  }
  return overrides;
}

/* ---------------------------------------------------------------- relations */
function renderRelations() {
  const d = app.detail;
  const wrap = $("#relation-graph");
  const legend = $("#relation-legend");
  const tableWrap = $("#relation-table-wrap");
  wrap.replaceChildren();
  legend.replaceChildren();
  tableWrap.replaceChildren();
  const chars = d.characters;
  const rows = d.relations || [];
  if (!chars.length) { wrap.appendChild(h("div", { class: "empty", text: "还没有角色。" })); return; }
  const W = 640, H = 470, cx = W / 2, cy = H / 2, radius = chars.length <= 2 ? 170 : 165;
  const positions = {};
  chars.forEach((character, index) => {
    const angle = -Math.PI / 2 + (2 * Math.PI * index) / chars.length;
    positions[character.name] = { x: cx + radius * Math.cos(angle), y: cy + radius * Math.sin(angle), character };
  });
  const dim = app.dim;
  const color = dim === "overview" ? "#67e8f9" : DIM_META[dim].color;
  const svg = svgEl("svg", { viewBox: `0 0 ${W} ${H}`, role: "img", "aria-label": "人物关系图" });
  const defs = svgEl("defs");
  defs.appendChild(svgEl("radialGradient", { id: "nodeFill", cx: "35%", cy: "25%", r: "85%" },
    svgEl("stop", { offset: "0%", "stop-color": "#123a55" }), svgEl("stop", { offset: "100%", "stop-color": "#071a2c" })));
  svg.appendChild(defs);
  // faint decorative rings
  svg.appendChild(svgEl("circle", { cx, cy, r: radius + 46, fill: "none", stroke: "#16364f", "stroke-width": 1, "stroke-dasharray": "3 9" }));
  rows.forEach((row, rowIndex) => {
    const pa = positions[row.a], pb = positions[row.b];
    if (!pa || !pb) return;
    const dx = pb.x - pa.x, dy = pb.y - pa.y;
    const len = Math.hypot(dx, dy) || 1;
    let width, opacity, dash = "";
    if (dim === "overview") {
      const strength = (Math.abs(row.trust) + Math.abs(row.affinity) + Math.abs(row.tension)) / 3;
      width = 1.5 + (strength / 100) * 6;
      opacity = 0.35 + (strength / 100) * 0.5;
    } else {
      const value = Number(row[dim]) || 0;
      width = value === 0 ? 1.2 : 1.5 + (Math.min(100, Math.abs(value)) / 100) * 9;
      opacity = 0.3 + (Math.min(100, Math.abs(value)) / 100) * 0.65;
      if (value === 0) dash = "6 7";
    }
    const line = svgEl("line", {
      x1: pa.x, y1: pa.y, x2: pb.x, y2: pb.y, stroke: color, "stroke-width": width.toFixed(2),
      "stroke-opacity": opacity.toFixed(2), "stroke-linecap": "round", "stroke-dasharray": dash,
    });
    line.appendChild(svgEl("title", {}, `${row.a} ↔ ${row.b}\n信任 ${row.trust} · 好感 ${row.affinity} · 张力 ${row.tension}\n${row.note || ""}`));
    svg.appendChild(line);
    // label near midpoint, nudged along the perpendicular to avoid stacking at the centre
    const sign = rowIndex % 2 === 0 ? 1 : -1;
    const offset = sign * (14 + (rowIndex % 3) * 5);
    const lx = (pa.x + pb.x) / 2 + (-dy / len) * offset;
    const ly = (pa.y + pb.y) / 2 + (dx / len) * offset;
    const label = dim === "overview"
      ? `信${row.trust} 亲${row.affinity} 张${row.tension}`
      : `${row[dim] > 0 ? "+" : ""}${row[dim]}`;
    svg.appendChild(svgEl("text", {
      x: lx, y: ly, fill: color, "font-size": dim === "overview" ? "11" : "14", "font-weight": "700",
      "text-anchor": "middle", "dominant-baseline": "middle", stroke: "#040d19", "stroke-width": "4", "paint-order": "stroke",
    }, label));
  });
  for (const character of chars) {
    const p = positions[character.name];
    const g = svgEl("g");
    g.appendChild(svgEl("circle", { cx: p.x, cy: p.y, r: 31, fill: "url(#nodeFill)", stroke: "#22d3ee", "stroke-width": 2 }));
    g.appendChild(svgEl("circle", { cx: p.x, cy: p.y, r: 37, fill: "none", stroke: "#22d3ee", "stroke-opacity": 0.18, "stroke-width": 1 }));
    g.appendChild(svgEl("text", { x: p.x, y: p.y + 1, fill: "#e8fbff", "font-size": character.name.length > 3 ? "12" : "15", "font-weight": "700", "text-anchor": "middle", "dominant-baseline": "middle", "font-family": "Microsoft YaHei, sans-serif" }, character.name));
    const role = (character.role || "").slice(0, 9);
    g.appendChild(svgEl("text", { x: p.x, y: p.y + 52, fill: "#7f9ab5", "font-size": "11", "text-anchor": "middle" }, role));
    g.appendChild(svgEl("title", {}, `${character.name} · ${character.role}`));
    svg.appendChild(g);
  }
  wrap.appendChild(svg);

  // legend
  legend.appendChild(h("h3", { text: dim === "overview" ? "三值总览" : `当前维度：${DIM_META[dim].label}` }));
  legend.appendChild(h("div", { class: "legend-big", text: dim === "overview" ? "信 · 亲 · 张" : DIM_META[dim].label }));
  for (const key of ["trust", "affinity", "tension"]) {
    const meta = DIM_META[key];
    const active = dim === key;
    legend.appendChild(h("div", { class: "legend-row", style: active ? "color:#f4e3c2;font-weight:650;" : "" },
      h("span", { class: "legend-dot", style: `background:${meta.color}` }), `${meta.label}${active ? "（当前线条）" : ""}`));
  }
  legend.appendChild(h("div", { class: "legend-note" }, "线条越粗、越亮，表示该维度绝对值越大；虚线表示 0 或接近中立。",
    h("br"), "每章完成后由模型评估变化并累加到当前值（失败时退回确定性规则）；可在“设定”里编辑 relations.json 初始值。"));
  const hist = d.relation_history || [];
  if (hist.length) {
    const latestRound = Math.max(...hist.map((item) => item.round));
    legend.appendChild(h("div", { class: "legend-note" }, `最近一次更新：第 ${latestRound} 章，共 ${hist.filter((x) => x.round === latestRound).length} 对关系发生变化。`));
  } else {
    legend.appendChild(h("div", { class: "legend-note" }, "还没有关系变化记录：生成下一章后，系统会评估人物互动并更新数值。"));
  }

  // table
  const table = h("table");
  const thead = h("thead", {}, h("tr", {}, ["角色对", "信任 trust", "好感 affinity", "张力 tension", "最近变化", "备注"].map((t) => h("th", { text: t }))));
  const tbody = h("tbody");
  const latestByKey = {};
  for (const item of hist) latestByKey[item.key] = item;
  for (const row of rows) {
    const key = `${row.a}|${row.b}`;
    const last = latestByKey[key];
    const deltaBits = last ? Object.entries(last.deltas || {}).map(([k, v]) => `${DIM_META[k] ? DIM_META[k].letter : k} ${v > 0 ? "+" : ""}${v}`) : [];
    const changeCell = last
      ? h("div", {}, h("div", { text: `第 ${last.round} 章 · ${last.source === "model" ? "模型评估" : "规则回退"}` }), h("div", { class: "delta", style: "margin-left:0", text: deltaBits.join(" · ") || "无变化" }), last.reason ? h("div", { class: "hint", style: "margin:3px 0 0", text: last.reason }) : null)
      : h("span", { class: "muted", text: "—" });
    const tds = [
      h("td", {}, h("strong", { text: `${row.a} ↔ ${row.b}` })),
      ...["trust", "affinity", "tension"].map((dimKey) => {
        const meta = DIM_META[dimKey];
        const value = Number(row[dimKey]) || 0;
        const bar = h("span", { class: "mini-bar" }, h("i", { style: `width:${Math.min(100, Math.abs(value))}%;background:${meta.color}` }));
        return h("td", { class: "num " + meta.cls }, `${value > 0 ? "+" : ""}${value}`, bar);
      }),
      h("td", {}, changeCell),
      h("td", { class: "note", text: row.note || "—" }),
    ];
    tbody.appendChild(h("tr", {}, tds));
  }
  table.appendChild(thead);
  table.appendChild(tbody);
  tableWrap.appendChild(table);
}

/* ---------------------------------------------------------------- memory */
function renderMemoryStats() {
  const d = app.detail;
  const stats = (d.memory && d.memory.stats) || { chunks: 0, chapters: [] };
  const badge = $("#memory-stats");
  badge.textContent = `${stats.chunks || 0} 个片段 · 已索引 ${stats.chapters && stats.chapters.length ? "第 " + stats.chapters.join("、") + " 章" : "0 章"} · ${d.memory.model || "无模型"}`;
  const select = $("#memory-character");
  const previous = select.value;
  select.replaceChildren(h("option", { value: "", text: "全部角色视角（作者检索）" }));
  for (const character of d.characters) select.appendChild(h("option", { value: character.name, text: `只看 ${character.name} 见证的记忆` }));
  if (d.characters.some((c) => c.name === previous)) select.value = previous;
  $("#memory-index-btn").disabled = !(d.memory && d.memory.enabled);
  $("#memory-search-btn").disabled = !(d.memory && d.memory.enabled);
  if (!d.memory || !d.memory.enabled) {
    $("#memory-note").textContent = "长期记忆向量库当前未启用：请检查 settings.json 的 embedding.enabled 与 features.memory，且向量服务可用。";
  } else if (!d.memory.stats.chunks) {
    $("#memory-note").textContent = "向量库还是空的。生成第一章后会自动写入；如果是旧项目，可点击“给旧章节补建索引”。";
  }
}

function memoryCard(item, withScore) {
  const kindLabel = item.kind === "inner" ? "角色表演 / 心声" : "正文场景";
  const head = h("div", { class: "memory-card-head" },
    h("span", { class: "chapter-tag", text: `第 ${item.chapter} 章` }),
    h("span", { class: "kind", text: kindLabel }),
    h("span", { text: "见证者：" + (item.witnesses || []).join("、") }),
    withScore ? h("span", { class: "score", text: `相似度 ${Number(item.score).toFixed(4)}` }) : null
  );
  return h("div", { class: "memory-card" }, head, h("p", { text: item.text || "" }));
}

async function loadMemoryList() {
  if (!app.pid) return;
  const note = $("#memory-note");
  try {
    const listing = await api(`/api/projects/${encodeURIComponent(app.pid)}/memory`);
    const results = $("#memory-results");
    results.replaceChildren();
    const stats = listing.stats || {};
    if (listing.enabled) {
    note.textContent = `${listing.enabled ? "向量库可用" : "向量库未启用"}：新章节生成完成后会自动写入向量库。当前共 ${stats.chunks || 0} 个片段（正文场景 ${stats.scene_chunks || 0}、角色表演 ${stats.inner_chunks || 0}），模型 ${(stats.models || []).join(", ") || "尚未写入"}，维度 ${stats.dim || "-"}。下面按章节列出全部片段；在上方输入问题可按语义检索。`;
    }
    const chunks = listing.chunks || [];
    if (!chunks.length) {
      results.appendChild(h("div", { class: "empty", text: "还没有记忆片段。" }));
    } else {
      for (const chunk of chunks.slice().reverse()) results.appendChild(memoryCard(chunk, false));
    }
  } catch (err) {
    note.textContent = "读取长期记忆失败：" + err.message;
  }
}

async function searchMemory() {
  if (!app.pid) return;
  const query = $("#memory-query").value.trim();
  if (!query) { await loadMemoryList(); return; }
  const note = $("#memory-note");
  const results = $("#memory-results");
  const character = $("#memory-character").value;
  const topK = $("#memory-topk").value;
  note.textContent = "正在把问题嵌入向量并做余弦相似度检索…";
  const button = $("#memory-search-btn");
  button.disabled = true;
  try {
    const params = new URLSearchParams({ q: query, top_k: topK });
    if (character) params.set("character", character);
    const data = await api(`/api/projects/${encodeURIComponent(app.pid)}/memory/search?${params.toString()}`);
    results.replaceChildren();
    note.textContent = `语义检索“${query}” · ${character ? "角色视角：" + character + "（只返回该角色见证过的片段）" : "作者视角：全部片段"} · 返回 ${data.results.length} 条`;
    if (!data.results.length) {
      results.appendChild(h("div", { class: "empty", text: "没有找到匹配片段。可以给旧章节补建索引，或换一个问法。" }));
    } else {
      for (const item of data.results) results.appendChild(memoryCard(item, true));
    }
    app.detail.memory.stats = data.stats;
    renderMemoryStats();
  } catch (err) {
    note.textContent = "检索失败：" + err.message;
  } finally {
    button.disabled = false;
  }
}

async function indexMemory() {
  if (!app.pid) return;
  const button = $("#memory-index-btn");
  const note = $("#memory-note");
  button.disabled = true;
  button.textContent = "正在写入向量…";
  note.textContent = "正在调用本地 bge-m3 为尚未索引的章节生成向量，请稍候…";
  try {
    const data = await api(`/api/projects/${encodeURIComponent(app.pid)}/memory/index`, { method: "POST", body: {} });
    const stats = data.stats || {};
    showToast(`索引完成：新增 ${data.indexed_rounds ?? stats.indexed_rounds ?? 0} 章，共 ${stats.chunks || 0} 个片段`);
    app.detail = await api(`/api/projects/${encodeURIComponent(app.pid)}`);
    renderMemoryStats();
    await loadMemoryList();
  } catch (err) {
    note.textContent = "补建索引失败：" + err.message;
  } finally {
    button.disabled = false;
    button.textContent = "给旧章节补建索引";
  }
}

/* ---------------------------------------------------------------- timing */
function renderTiming() {
  const report = app.detail.timing_report || { rows: [], total_wall_ms: 0, total_calls: 0, round_wall: [] };
  const rows = report.rows || [];
  $("#timing-summary").textContent = rows.length ? `${report.total_calls} 次调用 · 累计 ${(report.total_wall_ms / 1000).toFixed(1)} 秒` : "暂无计时";
  const cards = $("#chapter-time");
  cards.replaceChildren();
  if (rows.length) {
    const sorted = rows.slice().sort((a, b) => b.wall_ms - a.wall_ms);
    const top = sorted[0];
    cards.appendChild(h("div", { class: "stat-card" }, h("div", { class: "k", text: "模型 / 向量调用累计" }), h("div", { class: "v", text: `${(report.total_wall_ms / 1000).toFixed(1)} s` }), h("div", { class: "s", text: `${report.total_calls} 次调用，占总墙钟 ${report.total_round_wall_ms ? ((100 * report.total_wall_ms / Math.max(1, report.total_round_wall_ms))).toFixed(0) + "%" : "（未记录章节总时长）"}` })));
    cards.appendChild(h("div", { class: "stat-card" }, h("div", { class: "k", text: "最大耗时阶段" }), h("div", { class: "v", text: top.label }), h("div", { class: "s", text: `${(top.wall_ms / 1000).toFixed(1)} s · 占调用时间 ${top.share_pct}%` })));
    cards.appendChild(h("div", { class: "stat-card" }, h("div", { class: "k", text: "章节实际墙钟累计" }), h("div", { class: "v", text: `${(report.total_round_wall_ms / 1000).toFixed(1)} s` }), h("div", { class: "s", text: `${(report.round_wall || []).length} 章（含后处理与本地开销）` })));
  } else {
    cards.appendChild(h("div", { class: "hint", text: "还没有调用记录。生成章节、做一次记忆检索或生成角色描写后，这里会出现分阶段耗时。" }));
  }
  const tbody = $("#timing-body");
  tbody.replaceChildren();
  const num = (value, digits = 1) => (value ? Number(value).toFixed(digits) : "—");
  for (const row of rows) {
    tbody.appendChild(h("tr", {},
      h("td", { class: "phase" }, row.label, h("div", { class: "share-bar" }, h("i", { style: `width:${Math.min(100, row.share_pct)}%` }))),
      h("td", { text: row.calls }),
      h("td", { text: (row.wall_ms / 1000).toFixed(1) }),
      h("td", { text: `${row.share_pct.toFixed(1)}%` }),
      h("td", { text: (row.avg_ms / 1000).toFixed(1) }),
      h("td", { text: row.prompt_tokens || "—" }),
      h("td", { text: row.completion_tokens || "—" }),
      h("td", { text: row.has_server_timings ? (row.prompt_ms / 1000).toFixed(1) : "—" }),
      h("td", { text: row.has_server_timings ? (row.predicted_ms / 1000).toFixed(1) : "—" }),
      h("td", { text: (row.other_ms / 1000).toFixed(1) }),
      h("td", { text: (row.models || []).join(", ") || "—" })
    ));
  }
  if (rows.length) {
    tbody.appendChild(h("tr", {},
      h("td", { class: "phase", text: "合计" }), h("td", { text: report.total_calls }), h("td", { text: (report.total_wall_ms / 1000).toFixed(1) }), h("td", { text: "100.0%" }),
      h("td", { text: "—" }), h("td", { text: rows.reduce((s, r) => s + (r.prompt_tokens || 0), 0) || "—" }), h("td", { text: rows.reduce((s, r) => s + (r.completion_tokens || 0), 0) || "—" }),
      h("td", { text: rows.reduce((s, r) => s + r.prompt_ms, 0) ? (rows.reduce((s, r) => s + r.prompt_ms, 0) / 1000).toFixed(1) : "—" }),
      h("td", { text: rows.reduce((s, r) => s + r.predicted_ms, 0) ? (rows.reduce((s, r) => s + r.predicted_ms, 0) / 1000).toFixed(1) : "—" }),
      h("td", { text: (rows.reduce((s, r) => s + r.other_ms, 0) / 1000).toFixed(1) }), h("td", { text: "—" })
    ));
  }
  const wall = $("#round-wall");
  wall.replaceChildren();
  const roundWall = report.round_wall || [];
  if (!roundWall.length) wall.appendChild(h("div", { class: "hint", text: "暂无按章节的实际墙钟记录（旧版本生成的章节不含）。" }));
  for (const item of roundWall.slice().reverse()) {
    wall.appendChild(h("div", { class: "stat-card" },
      h("div", { class: "k", text: `第 ${item.round} 章 · 实际墙钟` }), h("div", { class: "v", text: `${(item.wall_ms / 1000).toFixed(1)} s` }),
      h("div", { class: "s", text: `模型/向量 ${(item.llm_ms / 1000).toFixed(1)} s · 本地其他 ${(item.overhead_ms / 1000).toFixed(1)} s` })));
  }
}

/* ---------------------------------------------------------------- stream */
function resetStreamLog() {
  const log = $("#stream-log");
  log.replaceChildren();
  app.activePhase = null;
  log.appendChild(h("div", { class: "stream-empty", text: "等待第一枚 token…（模型正在处理提示词时，可能先安静一会儿）" }));
}

function appendSystemLine(text) {
  const log = $("#stream-log");
  const placeholder = $(".stream-empty", log);
  if (placeholder) placeholder.remove();
  log.appendChild(h("div", { class: "stream-system", text }));
  log.scrollTop = log.scrollHeight;
}

function handleJobEvent(ev) {
  const log = $("#stream-log");
  if (ev.type === "start") {
    $("#stream-log .stream-empty")?.remove();
    setStreamStatus("生成中", "live");
    appendSystemLine(ev.fork
      ? `开始第 ${ev.round} 章 · 剧情分叉续写（本章 ${ev.chars_before}/${ev.target_chars} 字；新字数只计入本章）${ev.note ? " · 导演指示：" + ev.note : ""}`
      : `开始生成第 ${ev.round} 章（目标 ${ev.target_chars} 字）${ev.note ? " · 导演指示：" + ev.note : ""}`);
    return;
  }
  if (ev.type === "progress") {
    appendSystemLine("· " + ev.message);
    return;
  }
  if (ev.type === "phase_start") {
    const placeholder = $(".stream-empty", log);
    if (placeholder) placeholder.remove();
    const stateNode = h("span", { class: "phase-state", text: "生成中…" });
    const body = h("div", { class: "phase-body" });
    const foot = h("div", { class: "phase-foot hidden" });
    const block = h("div", { class: "phase-block" },
      h("div", { class: "phase-head" }, h("span", { text: ev.label || ev.phase }), stateNode), body, foot);
    log.appendChild(block);
    app.activePhase = { block, body, stateNode, foot, label: ev.label || ev.phase, startedAt: performance.now(), text: "" };
    log.scrollTop = log.scrollHeight;
    return;
  }
  if (ev.type === "token") {
    const active = app.activePhase;
    if (!active) return;
    active.body.textContent += ev.delta || "";
    active.text += ev.delta || "";
    log.scrollTop = log.scrollHeight;
    return;
  }
  if (ev.type === "phase_end") {
    const active = app.activePhase;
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
    app.activePhase = null;
    log.scrollTop = log.scrollHeight;
    return;
  }
  if (ev.type === "phase_error") {
    const active = app.activePhase;
    if (active) {
      active.block.classList.add("error");
      active.stateNode.textContent = "出错";
      active.body.textContent += `\n[${ev.message || "阶段出错"}]`;
    }
    app.activePhase = null;
    return;
  }
  if (ev.type === "round_done") {
    appendSystemLine(`第 ${ev.record.number} 章正文已保存，正在更新人物关系、前情摘要与长期记忆…`);
    setStreamStatus("更新状态中", "live");
    return;
  }
  if (ev.type === "fork_done") {
    const action = ev.action || {};
    appendSystemLine(`第 ${ev.record.number} 章 · 剧情分叉 ${action.fork_index || ""} 已续入本章：+${action.chars_added || 0} 字，本章 ${action.chars_total || "?"}/${action.target_chars || "?"} 字${action.complete ? "（已写满）" : "（未满，可继续剧情分叉）"}`);
    setStreamStatus("更新状态中", "live");
    return;
  }
  if (ev.type === "done") {
    appendSystemLine(ev.fork
      ? `剧情分叉续写完成：新字数已计入第 ${ev.number} 章，关系数值与记忆索引已更新${ev.action && ev.action.complete ? "；本章已写满，可生成下一章。" : "；本章未满，可继续剧情分叉。"}`
      : "本轮全部完成：正文、骰子记录、关系数值、记忆索引均已保存。");
    setStreamStatus("已完成", "live");
    setGenerating(false);
    refreshAfterDone();
    return;
  }
  if (ev.type === "error") {
    appendSystemLine("[出错] " + (ev.message || "生成失败"));
    showError(ev.message || "生成失败");
    setStreamStatus("出错", "error");
    setGenerating(false);
    refreshAfterDone();
  }
}

async function refreshAfterDone() {
  try {
    app.activePhase = null;
    if (app.pid) {
      app.detail = await api(`/api/projects/${encodeURIComponent(app.pid)}`);
      renderAll();
      if (app.tab === "memory") await loadMemoryList();
      if (app.tab === "settings" && !app.editorDirty) await loadEditor(app.editorName);
    }
    if (app.tab === "library") await loadLibrary();
  } catch (err) {
    showError("刷新项目数据失败：" + err.message);
  }
}

function connectJob(eventsUrl) {
  if (app.es) { try { app.es.close(); } catch (err) { /* ignore */ } }
  setStreamStatus("连接中…", "live");
  const es = new EventSource(eventsUrl);
  app.es = es;
  let closed = false;
  const close = () => {
    if (closed) return; closed = true;
    try { es.close(); } catch (err) { /* ignore */ }
    if (app.es === es) app.es = null;
  };
  es.onmessage = (event) => {
    let ev;
    try { ev = JSON.parse(event.data); } catch (err) { return; }
    handleJobEvent(ev);
    if (ev.type === "done" || ev.type === "error") close();
  };
  es.onerror = () => {
    if (closed || !app.generating) return;
    // EventSource reconnects automatically while the server is starting or briefly busy.
    // A truly finished job closes the stream after the terminal event, so nothing to do here.
  };
}

async function generateNext() {
  if (app.generating || !app.pid) return;
  const overrides = collectOverrides();
  const note = $("#note-input").value.trim();
  setGenerating(true);
  showError("");
  resetStreamLog();
  setStreamStatus("提交中…", "live");
  const fork = isForkMode();
  appendSystemLine(fork
    ? `第 ${webChapterProgress().number} 章未满 ${webChapterProgress().target} 字：本次为剧情分叉续写，新字数只计入本章${overrides && Object.keys(overrides).length ? "；手动骰子：" + Object.entries(overrides).map(([k, v]) => `${k}=${v}`).join("，") : "；骰子自动"}`
    : (overrides && Object.keys(overrides).length
      ? "已启用手动骰子：" + Object.entries(overrides).map(([k, v]) => `${k}=${v}`).join("，")
      : "骰子全部自动；正在提交生成请求…"));
  try {
    const response = await api(`/api/projects/${encodeURIComponent(app.pid)}/generate`, {
      method: "POST", body: { note, overrides },
    });
    app.jobId = response.job_id;
    connectJob(response.events_url);
  } catch (err) {
    setGenerating(false);
    setStreamStatus("出错", "error");
    showError(err.message);
    appendSystemLine("[出错] " + err.message);
  }
}

/* ---------------------------------------------------------------- settings */
async function loadEditor(name) {
  app.editorName = name;
  $$("#editor-tabs button").forEach((button) => button.classList.toggle("active", button.dataset.file === name));
  const status = $("#editor-status");
  status.textContent = "正在读取 " + name + "…";
  try {
    const data = await api(`/api/projects/${encodeURIComponent(app.pid)}/file?name=${encodeURIComponent(name)}`);
    $("#editor-area").value = data.content || "";
    app.editorDirty = false;
    status.textContent = data.missing ? name + " 尚不存在（保存后会创建）" : "已载入 " + name;
  } catch (err) {
    status.textContent = "读取失败：" + err.message;
  }
}

async function saveEditor() {
  if (!app.pid || app.generating) return;
  const status = $("#editor-status");
  const button = $("#editor-save");
  button.disabled = true;
  status.textContent = "正在校验并保存…";
  try {
    const result = await api(`/api/projects/${encodeURIComponent(app.pid)}/file`, {
      method: "PUT", body: { name: app.editorName, content: $("#editor-area").value },
    });
    app.detail = result.detail;
    app.editorDirty = false;
    renderAll();
    status.textContent = `已保存并校验通过：${app.editorName}`;
    showToast(`已保存 ${app.editorName}`);
  } catch (err) {
    status.textContent = "保存失败：" + err.message;
    showError(err.message);
  } finally {
    button.disabled = false;
  }
}

/* ---------------------------------------------------------------- tabs/events */
function switchTab(tab) {
  app.tab = tab;
  try { if (location.hash !== "#" + tab) history.replaceState(null, "", "#" + tab); } catch (err) { /* ignore */ }
  $$(".tab-btn").forEach((button) => button.classList.toggle("active", button.dataset.tab === tab));
  $$(".tab-panel").forEach((panel) => panel.classList.toggle("active", panel.id === "tab-" + tab));
  if (tab === "library") loadLibrary();
  if (tab === "memory" && app.detail) loadMemoryList();
  if (tab === "settings" && app.detail && !app.editorDirty) loadEditor(app.editorName);
}

function bindEvents() {
  $("#open-create-modal").addEventListener("click", openCreateModal);
  $("#library-refresh-btn").addEventListener("click", async () => {
    await loadLibrary(true);
    showToast("项目库已重新扫描");
  });
  $("#library-search").addEventListener("input", (event) => {
    app.libraryQuery = event.target.value;
    if (app.tab === "library") renderLibrary();
  });
  $$("#library-filters .chip").forEach((button) => button.addEventListener("click", () => {
    app.libraryFilter = button.dataset.filter;
    $$("#library-filters .chip").forEach((item) => item.classList.toggle("active", item === button));
    renderLibrary();
  }));
  $("#library-sort").addEventListener("change", (event) => {
    app.librarySort = event.target.value;
    renderLibrary();
  });
  $("#library-view-grid").addEventListener("click", () => setLibraryView("grid"));
  $("#library-view-list").addEventListener("click", () => setLibraryView("list"));
  $("#modal-close").addEventListener("click", closeModal);
  $("#modal-backdrop").addEventListener("mousedown", (event) => {
    if (event.target === event.currentTarget && !modalBusy) closeModal();
  });
  document.addEventListener("keydown", (event) => {
    if (event.key === "Escape" && !$("#modal-backdrop").classList.contains("hidden")) closeModal();
  });
  $("#project-select").addEventListener("change", async (event) => {
    if (app.generating) { event.target.value = app.pid; return; }
    app.editorDirty = false;
    try { await loadProject(event.target.value); } catch (err) { showError(err.message); }
  });
  $$(".tab-btn").forEach((button) => button.addEventListener("click", () => switchTab(button.dataset.tab)));
  $("#manual-dice-toggle").addEventListener("change", updateDicePanelState);
  $("#dice-clear").addEventListener("click", () => {
    $("#manual-dice-toggle").checked = false;
    ["#dice-category", "#dice-card", "#dice-outcome", "#dice-branch"].forEach((selector) => { $(selector).value = ""; });
    updateDicePanelState();
  });
  $("#generate-btn").addEventListener("click", generateNext);
  $("#export-md").addEventListener("click", () => { if (app.pid) window.location = `/api/projects/${encodeURIComponent(app.pid)}/export?format=md`; });
  $("#export-txt").addEventListener("click", () => { if (app.pid) window.location = `/api/projects/${encodeURIComponent(app.pid)}/export?format=txt`; });
  $$("#dim-tabs button").forEach((button) => button.addEventListener("click", () => {
    app.dim = button.dataset.dim;
    $$("#dim-tabs button").forEach((item) => item.classList.toggle("active", item === button));
    renderRelations();
  }));
  $("#memory-search-btn").addEventListener("click", searchMemory);
  $("#memory-query").addEventListener("keydown", (event) => { if (event.key === "Enter") { event.preventDefault(); searchMemory(); } });
  $("#memory-index-btn").addEventListener("click", indexMemory);
  $$("#editor-tabs button").forEach((button) => button.addEventListener("click", () => {
    if (app.editorDirty && !window.confirm("当前文件有未保存的修改，切换会丢失这些修改。继续吗？")) return;
    app.editorDirty = false;
    loadEditor(button.dataset.file);
  }));
  $("#editor-area").addEventListener("input", () => {
    app.editorDirty = true;
    $("#editor-status").textContent = "有未保存的修改";
  });
  $("#editor-area").addEventListener("keydown", (event) => {
    if (event.key === "Tab") {
      event.preventDefault();
      const area = event.target;
      const start = area.selectionStart, end = area.selectionEnd;
      area.value = area.value.slice(0, start) + "  " + area.value.slice(end);
      area.selectionStart = area.selectionEnd = start + 2;
      app.editorDirty = true;
    }
    if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === "s") { event.preventDefault(); saveEditor(); }
  });
  $("#editor-save").addEventListener("click", saveEditor);
  window.addEventListener("beforeunload", (event) => {
    if (app.generating || app.editorDirty) { event.preventDefault(); event.returnValue = ""; }
  });
}

document.addEventListener("DOMContentLoaded", async () => {
  bindEvents();
  try {
    await loadProjects();
  } catch (err) {
    $("#reader").replaceChildren(h("div", { class: "empty", text: "加载失败：" + err.message }));
  }
});
