/* ================================================================ 短剧工坊 2.0
   小说 → 中间剧本 → 分镜 / 英文提示词 → 质检 → 生图 → 成片交接包
   质量检查、进度断点、剧集库、单镜重写、字幕时间轴与批量交接全部在此独立模块。 */
const COMIC_STYLE_PRESETS = [
  { id: "anime", label: "日系动画电影感", value: "日系动画电影感，清透光影，精致线条，统一角色设定，电影构图" },
  { id: "guofeng", label: "国风厚涂", value: "国风厚涂插画，工笔线条与电影光影，统一角色设定，竖屏电影构图" },
  { id: "ink", label: "水墨国风", value: "水墨国风动画电影感，留白构图，墨色层次，统一角色设定" },
  { id: "cel", label: "高饱和赛璐璐", value: "高饱和赛璐璐动画，干净粗线，鲜明色块，统一角色设定，竖屏条漫分镜" },
  { id: "live", label: "写实电影", value: "写实电影质感，自然光影，浅景深，统一人物造型，电影级构图" },
];
const COMIC_SEVERITY_ORDER = { error: 0, warning: 1, info: 2 };

function comicDefaultState() {
  return {
    data: null, loading: false, busy: false, error: "",
    chapters: "", artStyle: COMIC_STYLE_PRESETS[0].value, aspect: "9:16", duration: 60, brief: "", handoffDir: "",
    imagePlan: null, imageBusy: false, timeValue: 20, budget: 0, maxWait: 0,
    episodeId: "", newEpisode: false, actionKind: "", progressData: null, progressTimer: null,
    shotSearch: "", shotScene: "all", shotStatus: "all", showAllIssues: false,
    parallelBatches: 1, recommendedParallel: 1, repairBusy: false, bundleBusy: false,
  };
}

function resetComicWorkspaceState() {
  const c = IDE.comic;
  if (c && c.progressTimer) clearInterval(c.progressTimer);
  IDE.comic = comicDefaultState();
  IDE.gallery = { selectedShotId: null, scrollLeft: 0, dubbingBusy: false, error: "", voiceOverrides: {}, includeNarration: true, forceVoice: false, viewMode: "clean", jianyingBusy: false, layerBusy: false, jianyingResult: null, dubLanguage: "zh", dubLanguageTouched: false };
}

/* Explorer's "Copy as path" wraps the path in ASCII double quotes; pasting that
   into a folder field must work.  Unwrap paired quotes (incl. Chinese quotes)
   and stray ASCII double quotes at the edges before sending to the backend. */
function comicCleanHandoffDir(value) {
  let text = String(value ?? "").replace(/[\u200b\ufeff]/g, "").trim();
  const pairs = [['"', '"'], ["“", "”"], ["‘", "’"], ["'", "'"]];
  for (let changed = true; changed;) {
    changed = false;
    for (const [left, right] of pairs) {
      if (text.length >= left.length + right.length && text.startsWith(left) && text.endsWith(right)) {
        text = text.slice(left.length, text.length - right.length).trim();
        changed = true;
      }
    }
  }
  return text.replace(/^"+|"+$/g, "").trim();
}

/* ---------------------------------------------------------------- 下载 / 进度 */
function comicDownload(name, text) {
  const blob = new Blob([text], { type: "text/plain;charset=utf-8" });
  comicDownloadBlob(name, blob);
}
function comicDownloadBlob(name, blob) {
  const url = URL.createObjectURL(blob);
  const a = h("a", { href: url, download: name }); document.body.appendChild(a); a.click(); a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 1200);
}

function comicStopProgress() {
  const c = IDE.comic;
  if (c && c.progressTimer) { clearInterval(c.progressTimer); c.progressTimer = null; }
}
function comicProgressInfo() {
  const c = IDE.comic, p = c.progressData;
  if (c.busy) {
    const kind = c.actionKind;
    if (kind === "episode") return null;
    if (kind === "script" || (kind === "pipeline" && !p)) {
      return {
        tone: "busy", indeterminate: true, percent: 10,
        title: kind === "pipeline" ? "正在改编中间剧本…" : "AI 正在改编中间剧本…",
        detail: kind === "pipeline" ? "剧本生成后会立刻拆解分镜、导出交接文件；中间进度会持续写入剧集。" : "模型正在读小说并写人物小传、场次与台词；完成前不会覆盖当前分镜。",
      };
    }
    const total = Number(p && p.batches_total) || 0, done = Number(p && p.batches_done) || 0;
    if (!total) return { tone: "busy", indeterminate: true, percent: 10, title: "正在准备分镜批次…", detail: "正在等待第一批分镜返回；失败时会保留断点，可再次续跑。" };
    return {
      tone: "busy", percent: Math.max(4, Math.min(100, Math.round(done * 100 / total))),
      title: done >= total ? "分镜生成完毕，正在整理成片包…" : `正在拆解分镜 · 已完成 ${done}/${total} 批`,
      detail: `共 ${total} 批。每批完成后立即落盘；失败或刷新页面后，只补跑未完成批次。`,
    };
  }
  const saved = c.data && c.data.episode && c.data.episode.storyboard_progress;
  if (saved && Number(saved.batches_total) > 0) {
    const done = Number(saved.batches_done) || 0, total = Number(saved.batches_total) || 1;
    return {
      tone: "paused", percent: Math.max(4, Math.min(100, Math.round(done * 100 / total))),
      title: `分镜断点已保存 · ${done}/${total} 批 · ${(saved.shots || []).length} 镜`,
      detail: "再次点击「生成分镜」会从断点续跑，不重复调用已完成批次；需要全部重做时用「重新生成 / 从头重跑」。",
    };
  }
  return null;
}
function applyComicProgress(box, info) {
  if (!box) return;
  box.replaceChildren();
  box.className = "comic-progress-box " + (info ? info.tone : "");
  if (!info) { box.classList.add("hidden"); return; }
  box.append(h("div", { class: "comic-progress-head" },
    h("b", { text: info.title }),
    info.percent !== undefined ? h("span", { class: "comic-progress-pct", text: info.indeterminate ? "生成中…" : `${info.percent}%` }) : null));
  if (info.percent !== undefined) box.append(h("div", { class: "comic-progress-track" + (info.indeterminate ? " indeterminate" : "") },
    h("div", { class: "comic-progress-fill", style: `width:${info.percent}%` })));
  box.append(h("div", { class: "comic-progress-detail", text: info.detail || "" }));
}
function updateComicProgressBox() {
  const box = $("#comic-progress-box");
  if (box) applyComicProgress(box, comicProgressInfo());
}
function startComicProgressPoll(kind, episodeId) {
  const c = IDE.comic, pid = IDE.pid;
  comicStopProgress();
  const tick = async () => {
    if (!pid || IDE.pid !== pid || IDE.comic !== c || !c.busy) return;
    try {
      const suffix = kind === "storyboard" && episodeId ? `?episode_id=${encodeURIComponent(episodeId)}` : "";
      const data = await api(`/api/projects/${encodeURIComponent(pid)}/comic${suffix}`);
      if (IDE.pid !== pid || IDE.comic !== c || !c.busy) return;
      if (data.episode && data.episode.storyboard_progress) { c.progressData = data.episode.storyboard_progress; updateComicProgressBox(); }
    } catch (err) { /* transient polling errors are ignored; the POST response owns final errors */ }
  };
  c.progressTimer = setInterval(tick, 850);
  tick();
}

/* ---------------------------------------------------------------- 状态加载 */
async function ensureComic(force = false, episodeId) {
  const pid = IDE.pid;
  if (!pid) return null;
  const c = IDE.comic;
  const wanted = episodeId === undefined ? (c.episodeId || "") : (episodeId || "");
  const current = c.data && c.data.episode ? c.data.episode : null;
  if (c.loading) return null;
  if (!force && c.data && (!wanted || (current && current.id === wanted))) return c.data;
  const previousId = current ? current.id : "";
  c.loading = true; c.error = "";
  if (["comic", "gallery"].includes(activeTab() && activeTab().kind)) renderActiveEditor();
  try {
    const query = wanted ? `?episode_id=${encodeURIComponent(wanted)}` : "";
    const data = await api(`/api/projects/${encodeURIComponent(pid)}/comic${query}`);
    if (IDE.pid !== pid || IDE.comic !== c) return null;
    c.data = data;
    const ep = data.episode || null;
    c.episodeId = ep ? ep.id : "";
    if (!IDE.gallery.dubLanguageTouched && ep && ep.dubbing && (ep.dubbing.language === "ja" || ep.dubbing.language === "zh")) IDE.gallery.dubLanguage = ep.dubbing.language;
    if (Number(data.recommended_parallel) > 0) c.recommendedParallel = Number(data.recommended_parallel);
    if (ep && ep.options) {
      const changed = !previousId || previousId !== ep.id || !c.chapters;
      c.duration = ep.options.target_duration || c.duration;
      if (changed) {
        c.chapters = (ep.source && ep.source.chapters || []).join(",");
        c.artStyle = ep.options.art_style || c.artStyle;
        c.aspect = ep.options.aspect_ratio || c.aspect;
        c.duration = ep.options.target_duration || c.duration;
        c.brief = ep.options.creative_brief || "";
        c.parallelBatches = Number(ep.options.parallel_batches) || Number(data.recommended_parallel) || 1;
        c.handoffDir = "";
        c.showAllIssues = false;
        c.shotSearch = ""; c.shotScene = "all"; c.shotStatus = "all";
      }
    } else if (!ep && Number(data.recommended_parallel) > 0) {
      c.parallelBatches = Number(data.recommended_parallel) || c.parallelBatches || 1;
    }
    const sceneIds = new Set(((ep && ep.script && ep.script.scenes) || []).map(scene => scene.id));
    if (c.shotScene !== "all" && !sceneIds.has(c.shotScene)) c.shotScene = "all";
    return data;
  } catch (err) {
    if (IDE.pid === pid && IDE.comic === c) c.error = err.message;
    return null;
  } finally {
    if (IDE.pid === pid && IDE.comic === c) {
      c.loading = false;
      if (["comic", "gallery"].includes(activeTab() && activeTab().kind)) renderActiveEditor();
    }
  }
}

function openComicWorkbench() {
  if (!IDE.pid) { toast("请先打开项目", "error"); return; }
  addSpecialTab("comic", true); renderTabs(); renderActiveEditor(); ensureComic(false);
}

function comicScrollToShot(shotId) {
  const c = IDE.comic;
  if (!c || !shotId) return;
  if (c.shotSearch || c.shotScene !== "all" || c.shotStatus !== "all") {
    c.shotSearch = ""; c.shotScene = "all"; c.shotStatus = "all";
    renderActiveEditor();
    requestAnimationFrame(() => requestAnimationFrame(() => { const target = document.getElementById(`comic-shot-${shotId}`); if (target) target.scrollIntoView({ behavior: "smooth", block: "center" }); }));
    return;
  }
  const target = document.getElementById(`comic-shot-${shotId}`);
  if (target) target.scrollIntoView({ behavior: "smooth", block: "center" });
}

/* ---------------------------------------------------------------- 生成 / 导出 / 修复 */
async function runComicAction(kind, opts = {}) {
  const c = IDE.comic, pid = IDE.pid;
  if (!pid || c.busy) return;
  const ep = c.newEpisode ? null : (c.data && c.data.episode);
  if (kind === "storyboard" && !ep) return;
  c.busy = true; c.actionKind = kind; c.error = ""; c.progressData = null; c.showAllIssues = false;
  const cleanHandoff = comicCleanHandoffDir(c.handoffDir);
  if (cleanHandoff !== c.handoffDir) c.handoffDir = cleanHandoff;
  const payload = {
    chapters: c.chapters, art_style: c.artStyle, aspect_ratio: c.aspect,
    target_duration: Number(c.duration) || 60, creative_brief: c.brief, handoff_dir: cleanHandoff,
    parallel_batches: Math.max(1, Math.min(4, Number(c.parallelBatches) || 1)),
  };
  if (ep) payload.episode_id = ep.id;
  if (kind === "storyboard") payload.fresh = Boolean(opts.fresh);
  const labels = {
    script: "生成中间剧本", storyboard: opts.fresh ? "从头重跑分镜" : "拆解分镜并生成英文抽图提示词",
    pipeline: "一键生成剧本→分镜→提示词→成片包",
  };
  toast(labels[kind] + "：模型正在工作，进度会实时显示…", "success");
  renderActiveEditor();
  startComicProgressPoll(kind, ep ? ep.id : "");
  try {
    let url;
    if (kind === "script") url = `/api/projects/${encodeURIComponent(pid)}/comic/script`;
    else if (kind === "storyboard") url = `/api/projects/${encodeURIComponent(pid)}/comic/storyboard`;
    else url = `/api/projects/${encodeURIComponent(pid)}/comic/pipeline`;
    const res = await api(url, { method: "POST", body: payload });
    comicStopProgress();
    c.busy = false; c.actionKind = ""; c.progressData = null; c.newEpisode = false;
    c.episodeId = (res.episode && res.episode.id) || (ep && ep.id) || "";
    c.shotSearch = ""; c.shotScene = "all"; c.shotStatus = "all";
    const state = await ensureComic(true, c.episodeId);
    const q = state && state.quality;
    toast(labels[kind] + "：完成" + (q ? ` · 质检 ${q.score} 分（${q.grade}）` : ""), "success");
  } catch (err) {
    comicStopProgress();
    const failure = err.message;
    c.busy = false; c.actionKind = ""; c.progressData = null;
    toast(labels[kind] + "：" + failure, "error");
    const previousId = ep ? ep.id : "";
    if (c.newEpisode) {
      await ensureComic(true, "");
      const loadedId = (c.data && c.data.episode && c.data.episode.id) || "";
      if (loadedId && loadedId !== previousId) { c.newEpisode = false; c.episodeId = loadedId; }
    } else {
      await ensureComic(true, previousId || c.episodeId);
    }
    c.busy = false; c.error = failure;
    renderActiveEditor();
  } finally {
    if (c.busy) { comicStopProgress(); c.busy = false; c.actionKind = ""; c.progressData = null; renderActiveEditor(); }
  }
}

async function comicRepair(ep) {
  const c = IDE.comic;
  if (!IDE.pid || !ep || c.repairBusy || c.busy) return;
  c.repairBusy = true; c.error = ""; renderActiveEditor();
  try {
    const res = await api(`/api/projects/${encodeURIComponent(IDE.pid)}/comic/quality/repair`, { method: "POST", body: { episode_id: ep.id } });
    c.data.episode = res.episode; c.showAllIssues = false;
    toast(res.changes.length ? `已整理 ${res.changes.length} 项：${res.changes.join("；")}` : "没有可自动整理的项目", "success");
    await ensureComic(true, ep.id);
  } catch (err) { c.error = err.message; toast("一键整理失败：" + err.message, "error"); }
  c.repairBusy = false; renderActiveEditor();
}

async function comicExport(kind) {
  const c = IDE.comic, ep = c.data && c.data.episode;
  if (!IDE.pid || !ep || c.busy) return;
  try {
    const cleanHandoff = comicCleanHandoffDir(c.handoffDir);
    if (cleanHandoff !== c.handoffDir) c.handoffDir = cleanHandoff;
    const res = await api(`/api/projects/${encodeURIComponent(IDE.pid)}/comic/export`, { method: "POST", body: { episode_id: ep.id, handoff_dir: cleanHandoff } });
    const data = await api(`/api/projects/${encodeURIComponent(IDE.pid)}/comic?files=1&episode_id=${encodeURIComponent(ep.id)}`);
    const files = data.export_files || {};
    if (kind === "copy-prompt") {
      const text = (files.prompts_jimeng || "").trim(); if (!text) return toast("还没有分镜提示词", "error");
      await copyWithToast(text, "全部英文抽图提示词");
    } else if (kind === "copy-typetale") {
      const text = files["typetale_ai_import.md"] || ""; if (!text) return toast("还没有完整分镜", "error");
      await copyWithToast(text, "TypeTale AI 导入稿");
    } else {
      const map = {
        "script-md": ["script.md", "script.md"], "script-json": ["script.json", "script.json"],
        "storyboard-csv": ["storyboard.csv", "storyboard.csv"], "timeline-csv": ["timeline.csv", "timeline.csv"],
        "subtitles-srt": ["subtitles.srt", "subtitles.srt"], "continuity-md": ["continuity.md", "continuity.md"],
        "typetale": ["typetale_ai_import.md", "typetale_ai_import.md"], "prompts": ["prompts_jimeng.txt", "prompts_jimeng.txt"],
      };
      const [key, filename] = map[kind] || [];
      if (!key || !files[key]) return toast("尚未生成该文件，请先完成分镜", "error");
      comicDownload(filename, files[key]); toast("已导出 " + filename, "success");
    }
    if (IDE.pid && c.data && c.data.episode && c.data.episode.id === ep.id) { c.data = data; c.data.episode = res.episode || data.episode; }
  } catch (err) { c.error = err.message; toast("导出失败：" + err.message, "error"); }
}

async function comicBundle(ep) {
  const c = IDE.comic;
  if (!IDE.pid || !ep || c.bundleBusy || c.busy) return;
  c.bundleBusy = true; c.error = ""; renderActiveEditor();
  try {
    const response = await fetch(`/api/projects/${encodeURIComponent(IDE.pid)}/comic/bundle?episode_id=${encodeURIComponent(ep.id)}`);
    if (!response.ok) {
      let message = `HTTP ${response.status}`;
      try { const payload = await response.json(); if (payload && payload.error) message = payload.error; } catch (err) { /* status only */ }
      throw new Error(message);
    }
    comicDownloadBlob(`spinning-mist-${ep.id}-package.zip`, await response.blob());
    toast("成片交接 ZIP 已下载：剧本 / 分镜 / 字幕 / 时间轴 / 质检 / 提示词", "success");
  } catch (err) { c.error = err.message; toast("下载成片包失败：" + err.message, "error"); }
  c.bundleBusy = false; renderActiveEditor();
}

async function comicPlanImages(ep) {
  const c = IDE.comic; if (c.imageBusy || c.busy) return; c.imageBusy = true; c.imagePlan = null; renderActiveEditor();
  try { c.imagePlan = await api(`/api/projects/${encodeURIComponent(IDE.pid)}/comic/images/plan`, { method: "POST", body: { episode_id: ep.id, shot_count: (ep.storyboard.shots || []).length, time_value_cny_per_hour: c.timeValue, budget_cny: c.budget, max_wait_seconds: c.maxWait } }); }
  catch (err) { c.error = err.message; toast("扫描生图工具失败：" + err.message, "error"); }
  c.imageBusy = false; renderActiveEditor();
}
async function comicSubmitImages(ep, providerId) {
  const c = IDE.comic; if (c.imageBusy || c.busy || !providerId) return; c.imageBusy = true; renderActiveEditor();
  try {
    const res = await api(`/api/projects/${encodeURIComponent(IDE.pid)}/comic/images/submit`, { method: "POST", body: { episode_id: ep.id, provider_id: providerId, only_missing: true } });
    toast(`自动提交完成：${res.submitted.length} 镜成功${res.failures.length ? `，${res.failures.length} 镜失败` : ""}`, res.failures.length ? "error" : "success");
    c.imagePlan = null;
    await ensureComic(true, ep.id);
  } catch (err) { c.error = err.message; toast("自动提交失败：" + err.message, "error"); }
  c.imageBusy = false; renderActiveEditor();
}

/* ---------------------------------------------------------------- 剧集库操作 */
function selectComicEpisode(id) {
  const c = IDE.comic; if (!IDE.pid || c.busy || c.loading || !id) return;
  c.newEpisode = false; c.episodeId = id; c.showAllIssues = false; c.shotSearch = ""; c.shotScene = "all"; c.shotStatus = "all"; c.imagePlan = null; c.error = "";
  ensureComic(true, id);
}
function comicCancelNewEpisode() {
  const c = IDE.comic; if (c.busy) return; c.newEpisode = false; c.episodeId = (c.data && c.data.episode && c.data.episode.id) || c.episodeId || ""; c.error = ""; renderActiveEditor();
}
function comicStartNewEpisode() {
  const c = IDE.comic; if (!IDE.pid || c.busy) return;
  c.newEpisode = true; c.episodeId = ""; c.showAllIssues = false; c.shotSearch = ""; c.shotScene = "all"; c.shotStatus = "all"; c.imagePlan = null; c.error = "";
  renderActiveEditor();
  const box = document.querySelector(".comic-setup"); if (box) { box.open = true; box.scrollIntoView({ block: "start", behavior: "smooth" }); }
}

async function comicDuplicateEpisode(ep) {
  const c = IDE.comic; if (!IDE.pid || !ep || c.busy) return;
  c.error = ""; c.busy = true; c.actionKind = "episode"; renderActiveEditor();
  try {
    const res = await api(`/api/projects/${encodeURIComponent(IDE.pid)}/comic/episodes/duplicate`, { method: "POST", body: { episode_id: ep.id } });
    c.busy = false; c.actionKind = ""; c.episodeId = res.episode.id; c.newEpisode = false;
    await ensureComic(true, res.episode.id);
    toast(`已复制为 ${res.episode.id}；画面与音频需重新生成，剧本/分镜可直接沿用`, "success");
  } catch (err) { c.busy = false; c.actionKind = ""; c.error = err.message; toast("复制剧集失败：" + err.message, "error"); renderActiveEditor(); }
}
async function comicDeleteEpisode(ep) {
  const c = IDE.comic; if (!IDE.pid || !ep || c.busy) return;
  if (!window.confirm(`将《${ep.title || ep.id}》移入 comic/_trash（可恢复）？\n其剧本、分镜和关联的图片/音频目录会一起移动，不会删除磁盘文件。`)) return;
  c.error = ""; c.busy = true; c.actionKind = "episode"; renderActiveEditor();
  try {
    const res = await api(`/api/projects/${encodeURIComponent(IDE.pid)}/comic/episodes/delete`, { method: "POST", body: { episode_id: ep.id } });
    toast(`${ep.id} 已移入 comic/_trash；可用剧集 ${res.episodes.length} 个`, "success");
    c.busy = false; c.actionKind = ""; c.episodeId = ""; c.newEpisode = false; c.data.episode = null;
    await ensureComic(true, "");
  } catch (err) { c.busy = false; c.actionKind = ""; c.error = err.message; toast("删除剧集失败：" + err.message, "error"); renderActiveEditor(); }
}

function comicRenameEpisode(ep) {
  if (!IDE.pid || !ep) return;
  const input = h("input", { class: "vsc-input", value: ep.title || ep.id, maxlength: "120" });
  const error = h("div", { class: "form-error hidden" });
  const save = h("button", { type: "button", class: "vsc-btn comic-primary" }, icon("save"), "保存名称");
  let busy = false;
  save.addEventListener("click", async () => {
    if (busy) return; const title = input.value.trim(); if (!title) { error.textContent = "剧集名称不能为空"; error.classList.remove("hidden"); return; }
    busy = true; save.disabled = true; error.classList.add("hidden");
    try {
      const res = await api(`/api/projects/${encodeURIComponent(IDE.pid)}/comic/episodes/rename`, { method: "POST", body: { episode_id: ep.id, title } });
      closeModal(); IDE.comic.data.episode = res.episode; await ensureComic(true, res.episode.id); toast("剧集已重命名", "success");
    } catch (err) { error.textContent = err.message; error.classList.remove("hidden"); save.disabled = false; busy = false; }
  });
  input.addEventListener("keydown", event => { if (event.key === "Enter") { event.preventDefault(); save.click(); } });
  openModal("SHORT DRAMA STUDIO", "重命名剧集", h("div", { class: "comic-edit-modal" },
    h("p", { class: "side-hint", text: `剧集编号 ${ep.id} 保持不变；仅修改显示名称。` }), comicModalField("剧集名称", input, "", true), error,
    h("div", { class: "modal-actions" }, modalCancel(), save)));
}

/* ---------------------------------------------------------------- 质检 / 筛选 */
function comicIssueSort(issues) {
  return (issues || []).slice().sort((a, b) => (COMIC_SEVERITY_ORDER[a.severity] ?? 9) - (COMIC_SEVERITY_ORDER[b.severity] ?? 9));
}
function applyComicShotFilters(root) {
  if (!root) return;
  const c = IDE.comic, q = String(c.shotSearch || "").trim().toLowerCase();
  const tokens = q ? q.split(/\s+/).filter(Boolean) : [];
  let shown = 0, total = 0;
  root.querySelectorAll(".comic-shot-card").forEach(card => {
    total += 1;
    let visible = !tokens.length || tokens.every(token => (card.dataset.search || "").includes(token));
    if (visible && c.shotScene !== "all") visible = card.dataset.scene === c.shotScene;
    if (visible && c.shotStatus === "todo") visible = card.dataset.image === "0";
    if (visible && c.shotStatus === "done") visible = card.dataset.image !== "0";
    if (visible && c.shotStatus === "issues") visible = card.dataset.issues !== "0";
    card.classList.toggle("comic-shot-hidden", !visible);
    if (visible) shown += 1;
  });
  const count = root.querySelector("#comic-shot-filter-count"); if (count) count.textContent = `显示 ${shown}/${total} 镜`;
  const empty = root.querySelector("#comic-shot-filter-empty"); if (empty) empty.classList.toggle("hidden", shown !== 0 || total === 0);
}

/* ---------------------------------------------------------------- 编辑器弹层 */
function comicModalField(label, control, hint = "", wide = false) {
  return h("label", { class: "comic-modal-field" + (wide ? " wide" : "") },
    h("span", { class: "comic-modal-label", text: label }), control, hint ? h("small", { class: "side-hint", text: hint }) : null);
}
function comicTextArea(value, rows = 3, mono = false) {
  const node = h("textarea", { class: "vsc-input comic-textarea" + (mono ? " mono" : ""), rows: String(rows), spellcheck: "false" });
  node.value = value || ""; return node;
}
function comicModalError(message) { return h("div", { class: "form-error comic-modal-error", text: message }); }

function comicEditShot(ep, shotId) {
  const index = (ep.storyboard.shots || []).findIndex(shot => shot.id === shotId); if (index < 0) return;
  const draft = JSON.parse(JSON.stringify(ep.storyboard.shots[index]));
  const shotSize = h("input", { class: "vsc-input", value: draft.shot_size || "" });
  const camera = h("input", { class: "vsc-input", value: draft.camera || "" });
  const duration = h("input", { class: "vsc-input", type: "number", min: "1", max: "15", step: "0.1", value: String(draft.duration || 3) });
  const speaker = h("input", { class: "vsc-input", value: draft.speaker || "", placeholder: "台词角色全名或空" });
  const characters = h("input", { class: "vsc-input", value: (draft.characters || []).join("、"), placeholder: "角色全名，用顿号/逗号分隔" });
  const action = comicTextArea(draft.action || "", 2);
  const dialogue = comicTextArea(draft.dialogue || "", 2);
  const narration = h("input", { class: "vsc-input", value: draft.narration || "" });
  const sfx = h("input", { class: "vsc-input", value: draft.sfx || "" });
  const imagePrompt = comicTextArea(draft.image_prompt || "", 4, true);
  const negativePrompt = comicTextArea(draft.negative_prompt || "", 2, true);
  const error = h("div", { class: "form-error hidden" });
  const save = h("button", { type: "button", class: "vsc-btn comic-primary" }, icon("save"), "保存分镜");
  let busy = false;
  save.addEventListener("click", async () => {
    if (busy) return;
    const dur = Number(duration.value);
    if (!Number.isFinite(dur) || dur < 1 || dur > 15) { error.textContent = "单镜时长需为 1–15 秒"; error.classList.remove("hidden"); return; }
    if (!imagePrompt.value.trim()) { error.textContent = "生图提示词不能为空"; error.classList.remove("hidden"); return; }
    draft.shot_size = shotSize.value.trim() || "中景"; draft.camera = camera.value.trim() || "固定镜头"; draft.duration = dur;
    draft.speaker = speaker.value.trim(); draft.characters = characters.value.split(/[,，、\n]+/).map(x => x.trim()).filter(Boolean);
    draft.action = action.value.trim(); draft.dialogue = dialogue.value.trim(); draft.narration = narration.value.trim(); draft.sfx = sfx.value.trim();
    draft.image_prompt = imagePrompt.value.trim(); draft.negative_prompt = negativePrompt.value.trim();
    const board = JSON.parse(JSON.stringify(ep.storyboard)); board.shots[index] = draft;
    busy = true; save.disabled = true; save.replaceChildren(icon("refresh"), "保存中…"); error.classList.add("hidden");
    try {
      const res = await api(`/api/projects/${encodeURIComponent(IDE.pid)}/comic/save`, { method: "POST", body: { episode_id: ep.id, storyboard: board } });
      closeModal(); IDE.comic.data.episode = res.episode;
      await ensureComic(true, ep.id);
      toast(`分镜 ${shotId} 已保存 · 新质检 ${res.quality.score} 分` + (res.invalidated && res.invalidated.images_cleared && res.invalidated.images_cleared.length ? "；该镜旧图记录已失效" : ""), "success");
    } catch (err) { error.textContent = err.message; error.classList.remove("hidden"); busy = false; save.disabled = false; save.replaceChildren(icon("save"), "保存分镜"); }
  });
  openModal("SHORT DRAMA STUDIO", `编辑分镜 · ${shotId}`, h("div", { class: "comic-edit-modal" },
    h("p", { class: "side-hint", text: "改 image_prompt / negative_prompt 会让该镜旧图与分层记录失效（原文件仍留在磁盘）；改台词、旁白、时长或说话人会让整段配音/配乐/剪映草稿回到待重生成。" }),
    error,
    h("div", { class: "comic-edit-grid" },
      comicModalField("景别", shotSize), comicModalField("运镜", camera), comicModalField("时长（秒）", duration), comicModalField("说话人", speaker),
      comicModalField("出场角色", characters, "", true), comicModalField("画面动作", action, "", true),
      comicModalField("台词", dialogue, "", true), comicModalField("旁白", narration, "", true),
      comicModalField("音效", sfx, "", true), comicModalField("生图提示词（建议英文）", imagePrompt, "", true),
      comicModalField("负面提示词（建议英文）", negativePrompt, "", true)),
    h("div", { class: "modal-actions" }, modalCancel(), save)));
}

function comicEditScript(ep) {
  const editor = comicTextArea(JSON.stringify(ep.script || {}, null, 2), 24, true);
  const error = h("div", { class: "form-error hidden" });
  const save = h("button", { type: "button", class: "vsc-btn comic-primary" }, icon("save"), "保存剧本 JSON");
  let busy = false;
  save.addEventListener("click", async () => {
    if (busy) return;
    let script;
    try { script = JSON.parse(editor.value); } catch (err) { error.textContent = "JSON 解析失败：" + err.message; error.classList.remove("hidden"); return; }
    if (!script || !Array.isArray(script.scenes) || !script.scenes.length) { error.textContent = "剧本 JSON 需要非空 scenes 数组"; error.classList.remove("hidden"); return; }
    busy = true; save.disabled = true; error.classList.add("hidden");
    try {
      const res = await api(`/api/projects/${encodeURIComponent(IDE.pid)}/comic/save`, { method: "POST", body: { episode_id: ep.id, script } });
      closeModal(); IDE.comic.data.episode = res.episode;
      await ensureComic(true, ep.id);
      toast("剧本已保存" + (res.episode.storyboard_stale ? "；分镜已标记为过期，请重新生成分镜" : ""), "success");
    } catch (err) { error.textContent = err.message; error.classList.remove("hidden"); busy = false; save.disabled = false; }
  });
  openModal("SHORT DRAMA STUDIO", `编辑剧本 JSON · ${ep.id}`, h("div", { class: "comic-edit-modal" },
    h("p", { class: "side-hint", text: "高级编辑：完整 script 对象。改完保存后旧分镜不会自动删除，但质检会提示分镜已过期；重新生成分镜即可同步。建议先在下方导出 script.json 留一份底稿。" }),
    error, editor,
    h("div", { class: "modal-actions" }, modalCancel(), save)));
}

function comicRegenerateShot(ep, shotId) {
  const instructions = comicTextArea("", 4);
  instructions.placeholder = "例如：让表情更紧张；保持人物在画面左侧；强调窗外的雷光；不要改台词…";
  const error = h("div", { class: "form-error hidden" });
  const save = h("button", { type: "button", class: "comic-vsc-btn vsc-btn comic-primary" }, icon("play"), "AI 只重写这一镜");
  let busy = false;
  save.addEventListener("click", async () => {
    if (busy) return; busy = true; save.disabled = true; save.replaceChildren(icon("refresh"), "正在重写…"); error.classList.add("hidden");
    try {
      const res = await api(`/api/projects/${encodeURIComponent(IDE.pid)}/comic/shots/regenerate`, { method: "POST", body: { episode_id: ep.id, shot_id: shotId, instructions: instructions.value.trim() } });
      closeModal(); IDE.comic.data.episode = res.episode;
      await ensureComic(true, ep.id);
      toast(`${shotId} 已重写 · 新质检 ${res.quality.score} 分；该镜旧图/配音记录已失效，请按需重生`, "success");
    } catch (err) { error.textContent = err.message; error.classList.remove("hidden"); busy = false; save.disabled = false; save.replaceChildren(icon("play"), "AI 只重写这一镜"); }
  });
  openModal("SHORT DRAMA STUDIO", `AI 只重写一镜 · ${shotId}`, h("div", { class: "comic-edit-modal" },
    h("p", { class: "side-hint", text: "导演模型会带上本镜所属场景、人物小传与前后镜头，只替换这一镜并保留原时长；其余镜头一字不动。旧图/配音/剪映草稿的原文件保留在磁盘，但不会再挂在这版分镜上。" }),
    comicModalField("这次想怎么改（可选）", instructions, "", true), error,
    h("div", { class: "modal-actions" }, modalCancel(), save)));
}

/* ---------------------------------------------------------------- 组件：剧集栏 / 总览 */
function buildComicEpisodeBar(ep) {
  const c = IDE.comic, data = c.data || {}, episodes = data.episodes || [];
  const bar = h("div", { class: "comic-episode-bar" });
  const select = h("select", { class: "vsc-select comic-episode-select", title: "切换短剧剧集", "aria-label": "切换短剧剧集" });
  episodes.forEach(item => select.appendChild(h("option", { value: item.id, text: `${item.id} · ${item.title || "未命名"} · ${item.shots || 0} 镜 · ${item.status || "draft"}` })));
  if (c.newEpisode) { select.appendChild(h("option", { value: "__new__", text: "＋ 新建中的剧集（尚未保存）" })); select.value = "__new__"; }
  else select.value = (ep && ep.id) || "";
  select.disabled = c.busy || c.loading;
  select.addEventListener("change", () => { if (select.value && select.value !== "__new__") selectComicEpisode(select.value); });
  bar.appendChild(h("span", { class: "comic-episode-label", text: "剧集库" }));
  bar.appendChild(select);
  if (c.newEpisode) {
    bar.appendChild(h("span", { class: "meta-chip comic-new-chip", text: "新建中 · 不覆盖现有剧集" }));
    bar.appendChild(h("button", { type: "button", class: "vsc-btn small secondary", disabled: c.busy, onclick: comicCancelNewEpisode, text: "取消新建" }));
  } else {
    bar.appendChild(h("button", { type: "button", class: "vsc-btn small comic-episode-new", disabled: c.busy || c.loading, onclick: comicStartNewEpisode }, icon("plus"), "新建剧集"));
  }
  if (ep && !c.newEpisode) {
    const more = h("details", { class: "comic-episode-more" }, h("summary", { text: "剧集操作" }),
      h("div", { class: "comic-episode-menu" },
        h("button", { type: "button", class: "vsc-btn small secondary", disabled: c.busy, onclick: () => comicRenameEpisode(ep) }, icon("edit"), "重命名"),
        h("button", { type: "button", class: "vsc-btn small secondary", disabled: c.busy, onclick: () => comicDuplicateEpisode(ep) }, icon("clone"), "复制为副本"),
        h("button", { type: "button", class: "vsc-btn small secondary", disabled: c.busy || c.bundleBusy || !ep.script, onclick: () => comicBundle(ep) }, icon("archive"), "下载成片 ZIP"),
        h("button", { type: "button", class: "vsc-btn small comic-danger", disabled: c.busy, onclick: () => comicDeleteEpisode(ep) }, icon("trash"), "移入回收站")));
    bar.appendChild(more);
  }
  return bar;
}

function buildComicOverview(ep) {
  const c = IDE.comic, stats = (c.data && c.data.stats) || {}, q = (c.data && c.data.quality) || {};
  const score = q.score === undefined || q.score === null ? "—" : q.score;
  const grade = q.grade || "—";
  const ready = Boolean(q.ready);
  const target = Number(stats.target_duration) || Number(c.duration) || 0;
  const total = Number(stats.total_duration) || 0;
  const diff = Number(stats.duration_diff) || 0;
  const hasWarnings = Boolean(q.summary && q.summary.warnings);
  const scoreTone = !ep.storyboard ? "idle" : (q.summary && q.summary.errors ? "bad" : (ready && !hasWarnings) ? "good" : "warn");
  const tile = (cls, ...children) => h("div", { class: "comic-metric " + cls }, ...children);
  const diffText = target && Math.abs(diff) > 0.05 ? `${diff > 0 ? "+" : ""}${diff.toFixed(1)}s` : "时长贴合";
  const imagePct = stats.shots ? Math.round((Number(stats.image_shots) || 0) * 100 / Number(stats.shots)) : 0;
  return h("section", { class: "comic-overview", "aria-label": "短剧总览" },
    h("button", { type: "button", class: "comic-metric comic-metric-score " + scoreTone, title: "查看完片质检明细", onclick: () => { const box = $("#comic-quality"); if (box) box.scrollIntoView({ behavior: "smooth", block: "start" }); } },
      h("span", { class: "comic-metric-kicker", text: "完片质检" }),
      h("div", { class: "comic-metric-score-line" }, h("b", { text: String(score) }), h("span", { text: "/ 100" }), h("em", { text: grade })),
      h("small", { text: ready ? (hasWarnings ? `可交接 · ${q.summary.warnings} 条提醒` : "可交接 · 没有阻断项") : (!ep.storyboard ? "生成分镜后自动质检" : `待处理 · ${q.summary ? q.summary.errors + " 阻断 / " + q.summary.warnings + " 提醒" : "—"}`) })),
    tile("",
      h("span", { class: "comic-metric-kicker", text: "分镜 / 节奏" }),
      h("b", { class: "comic-metric-main", text: `${stats.shots || 0} 镜 · ${stats.scenes || 0} 场` }),
      h("small", { text: `目标 ${target || "—"}s · 合计 ${total || 0}s · ${diffText}` })),
    tile("",
      h("span", { class: "comic-metric-kicker", text: "角色 / 台词" }),
      h("b", { class: "comic-metric-main", text: `${stats.dialogue_shots || 0} 镜台词 · ${stats.narration_shots || 0} 镜旁白` }),
      h("small", { text: `${stats.characters || 0} 位角色 · 剧本 ${stats.beats || 0} 个节拍` })),
    tile("",
      h("span", { class: "comic-metric-kicker", text: "图片进度" }),
      h("b", { class: "comic-metric-main", text: `${stats.image_shots || 0} / ${stats.shots || 0} 镜` }),
      h("small", { text: `${imagePct}% 有出图 · 已登记导出 ${stats.exported_files || 0} 个文件` }),
      h("div", { class: "comic-mini-track" }, h("div", { class: "comic-mini-fill", style: `width:${imagePct}%` }))));
}

/* ---------------------------------------------------------------- 组件：质检 */
function comicIssueSeverityIcon(severity) { return severity === "error" ? "error" : severity === "warning" ? "warning" : "bell"; }
function buildComicQualityPanel(ep) {
  const c = IDE.comic, q = (c.data && c.data.quality) || { grade: "—", score: 0, ready: false, issues: [], checks: [], summary: { errors: 0, warnings: 0, info: 0 } };
  const issues = comicIssueSort(q.issues || []);
  const fixable = issues.filter(issue => issue.fixable).length;
  const hasWarnings = Boolean(q.summary && q.summary.warnings);
  const ringColor = q.ready ? (hasWarnings ? "#dcdcaa" : "#4ec9b0") : ((q.summary && q.summary.errors) ? "#f48771" : "#e6b450");
  const issueLimit = c.showAllIssues ? issues.length : Math.min(7, issues.length);
  const summary = q.summary || { errors: 0, warnings: 0, info: 0 };
  const panel = h("section", { class: "comic-quality-panel " + (q.ready ? "ready" : "not-ready"), id: "comic-quality" });
  const score = Number(q.score) || 0;
  const head = h("div", { class: "comic-quality-head" },
    h("div", { class: "comic-score-ring", style: `--score:${Math.max(0, Math.min(100, score))};--score-color:${ringColor}` },
      h("div", { class: "comic-score-inner" }, h("b", { text: q.score === undefined ? "—" : String(q.score) }), h("span", { text: "/ 100" }))),
    h("div", { class: "comic-quality-copy" },
      h("span", { class: "comic-metric-kicker", text: "完片质检 · 可交接性" }),
      h("h3", { text: q.ready ? (hasWarnings ? `评级 ${q.grade} · 可交接，${summary.warnings || 0} 条提醒` : `评级 ${q.grade} · 可交接`) : `评级 ${q.grade} · 还有 ${summary.errors || 0} 个阻断项` }),
      h("p", { text: q.ready ? "结构、覆盖、时长与英文提示词均已通过；可导出成片包，建议顺手看下面的提醒。" : "先处理红色阻断项，再导出。黄色提醒不影响导出，但会直接影响出图一致性或成片节奏。" }),
      h("div", { class: "comic-quality-chips" },
        h("span", { class: "comic-chip chip-error", text: `${summary.errors || 0} 阻断` }),
        h("span", { class: "comic-chip chip-warning", text: `${summary.warnings || 0} 提醒` }),
        h("span", { class: "comic-chip", text: `${summary.info || 0} 建议` }),
        fixable ? h("span", { class: "comic-chip chip-fix", text: `${fixable} 项可自动整理` }) : null)),
    h("div", { class: "comic-quality-actions" },
      fixable ? h("button", { type: "button", class: "vsc-btn small comic-primary", disabled: c.repairBusy || c.busy || c.bundleBusy, onclick: () => comicRepair(ep) }, icon(c.repairBusy ? "refresh" : "check"), c.repairBusy ? "正在整理…" : `一键整理 (${fixable})`) : null,
      h("button", { type: "button", class: "vsc-btn small secondary", disabled: c.busy || c.loading, onclick: () => ensureComic(true, ep.id) }, icon("refresh"), "重新质检"),
      c.bundleBusy || c.busy ? null : h("button", { type: "button", class: "vsc-btn small secondary", onclick: () => comicBundle(ep) }, icon("archive"), "下载成片 ZIP")));
  panel.appendChild(head);

  const issueBox = h("div", { class: "comic-issues" });
  if (!issues.length) issueBox.appendChild(h("div", { class: "comic-issues-clean" }, icon("check"), h("span", { text: "没有发现质检问题。可以直接导出成片包，或去图库配音和导出剪映草稿。" })));
  else {
    issues.slice(0, issueLimit).forEach(issue => {
      const shot = issue.shot_id || "";
      issueBox.appendChild(h("div", { class: "comic-issue " + (issue.severity || "info") },
        h("span", { class: "comic-issue-icon" }, icon(comicIssueSeverityIcon(issue.severity))),
        h("div", { class: "comic-issue-body" },
          h("div", { class: "comic-issue-title" }, h("b", { text: issue.title || issue.code || "质检问题" }), issue.shot_id ? h("span", { class: "comic-chip mono", text: issue.shot_id }) : null, issue.fixable ? h("span", { class: "comic-chip chip-fix", text: "可自动整理" }) : null),
          h("p", { text: issue.message || "" })),
        shot ? h("button", { type: "button", class: "vsc-btn small secondary comic-issue-goto", onclick: () => comicScrollToShot(shot), text: "定位" }) : null));
    });
    if (issues.length > 7) issueBox.appendChild(h("button", { type: "button", class: "vsc-btn small secondary comic-issue-toggle", onclick: () => { c.showAllIssues = !c.showAllIssues; renderActiveEditor(); }, text: c.showAllIssues ? "收起质检问题" : `展开其余 ${issues.length - 7} 条原因` }));
  }
  panel.appendChild(issueBox);

  const checks = q.checks || [];
  if (checks.length) {
    const details = h("details", { class: "comic-checks" }, h("summary", { text: `评分明细 · ${checks.length} 项加权检查` }));
    const grid = h("div", { class: "comic-check-grid" });
    checks.forEach(check => grid.appendChild(h("div", { class: "comic-check-row " + (check.passed ? "pass" : "fail") },
      icon(check.passed ? "check" : "warning"), h("div", { class: "comic-check-copy" }, h("b", { text: check.label }), h("small", { text: check.detail || "" })), h("span", { text: `${check.score}/${check.max_score}` }))));
    details.appendChild(grid);
    details.appendChild(h("p", { class: "side-hint", text: "质检与一键整理全部为确定性本地计算，不消耗模型调用。结构整理只会改元数据，不会重写剧情或画面。" }));
    panel.appendChild(details);
  }
  return panel;
}

function buildComicTimeline(ep) {
  const timeline = (IDE.comic.data && IDE.comic.data.timeline) || [];
  if (!timeline.length) return null;
  const q = (IDE.comic.data && IDE.comic.data.quality) || {}, issues = q.issues || [];
  const issueIds = new Set(issues.filter(issue => issue.severity !== "info" && issue.shot_id).map(issue => issue.shot_id));
  const total = Math.max(1, Number(timeline[timeline.length - 1].end) || 1);
  const wrap = h("section", { class: "comic-timeline-panel", "aria-label": "分镜节奏时间带" });
  wrap.appendChild(h("div", { class: "comic-timeline-head" }, h("b", { text: "节奏时间带" }), h("span", { class: "side-hint", text: "色块宽度 = 镜头时长 · 点击跳到该镜" }),
    h("div", { class: "comic-timeline-legend" }, h("span", { class: "legend-dot done" }), "已出图", h("span", { class: "legend-dot" }), "待出图", h("span", { class: "legend-dot issue" }), "有质检提醒")));
  const scroll = h("div", { class: "comic-timeline-scroll" });
  const track = h("div", { class: "comic-timeline-track", style: `min-width:${Math.max(620, timeline.length * 52)}px` });
  timeline.forEach(row => {
    const issue = issueIds.has(row.shot_id);
    const cls = "comic-timeline-block" + (row.has_image ? " has-image" : "") + (issue ? " has-issue" : "");
    const duration = Math.max(0.5, Number(row.duration) || 0.5);
    const block = h("button", { type: "button", class: cls, style: `flex:${duration} 1 0`, title: `${row.shot_id} · ${Number(row.start).toFixed(1)}s → ${Number(row.end).toFixed(1)}s（${duration}s）${row.has_image ? " · 已出图" : " · 待出图"}${issue ? " · 有提醒" : ""}`, onclick: () => comicScrollToShot(row.shot_id) },
      h("b", { text: row.shot_id.replace(/^SH0+/, "") || row.shot_id }), h("small", { text: `${duration}s` }), issue ? h("span", { class: "comic-timeline-flag", text: "!" }) : null);
    track.appendChild(block);
  });
  scroll.appendChild(track); wrap.appendChild(scroll);
  const foot = h("div", { class: "comic-timeline-foot" }, h("span", { text: "0.0s" }), h("span", { text: `${Number(total).toFixed(1)}s · 共 ${timeline.length} 镜` }));
  wrap.appendChild(foot); return wrap;
}

/* ---------------------------------------------------------------- 组件：剧本 / 人物 / 设置 / 导出 */
function buildComicScriptBox(ep) {
  const script = ep.script || {};
  if (!ep.script) return null;
  const box = h("details", { class: "chapter-details comic-script" },
    h("summary", { text: `中间剧本 · ${ep.source && ep.source.chapters ? "第 " + ep.source.chapters.join("、") + " 章" : "已生成"} · ${(script.scenes || []).length} 场` }));
  box.appendChild(h("div", { class: "comic-script-tools" },
    h("span", { class: "side-hint", text: `卖点：${script.logline || "—"} · 基调：${script.tone || "—"}` }),
    h("button", { type: "button", class: "vsc-btn small secondary", disabled: IDE.comic.busy, onclick: () => comicEditScript(ep) }, icon("edit"), "编辑剧本 JSON"),
    h("button", { type: "button", class: "vsc-btn small secondary", onclick: () => copyWithToast(IDE.comic.data.script_markdown || "", "中间剧本 Markdown") }, icon("copy"), "复制 Markdown")));
  box.appendChild(h("pre", { class: "comic-md", text: IDE.comic.data.script_markdown || "" }));
  return box;
}

function buildComicCharacters(ep) {
  const characters = (ep.script && ep.script.characters) || [];
  if (!characters.length) return null;
  const box = h("details", { class: "chapter-details comic-characters" }, h("summary", { text: `人物定妆小传 · ${characters.length} 人 · 跨镜一致性锚点` }));
  const grid = h("div", { class: "comic-character-grid" });
  characters.forEach(character => grid.appendChild(h("article", { class: "comic-character-card" },
    h("div", { class: "comic-character-head" }, h("b", { text: character.name || "未命名" }), character.voice ? h("span", { class: "meta-chip", text: character.voice }) : null),
    h("p", { class: "comic-character-look", text: character.appearance || "（未填写外貌锚点）" }),
    character.outfit ? h("p", { class: "comic-character-outfit", text: "服装/标志：" + character.outfit }) : null,
    character.personality ? h("p", { class: "side-hint", text: "性格：" + character.personality }) : null)));
  box.appendChild(grid); return box;
}

function buildComicSetupForm(ep) {
  const c = IDE.comic;
  const input = (value, placeholder, update) => { const el = h("input", { class: "vsc-input", placeholder, value }); el.value = value || ""; el.addEventListener("input", () => update(el.value)); return el; };
  const select = h("select", { class: "vsc-select" }, ...["9:16", "16:9", "1:1"].map(x => h("option", { value: x, text: x }))); select.value = c.aspect || "9:16"; select.addEventListener("change", () => { c.aspect = select.value; });
  const form = h("details", { class: "chapter-details comic-setup", open: !ep },
    h("summary", { text: ep ? "创作设置 · 章节 / 画幅 / 时长 / 并批 / 画风（修改后重新生成）" : "创作设置 · 章节 / 画幅 / 时长 / 并批 / 画风" }));
  const styleInput = input(c.artStyle, "日系动画电影感…", v => { c.artStyle = v; });
  const styleRow = h("div", { class: "comic-style-presets" });
  const syncStyle = () => { styleRow.querySelectorAll(".comic-chip").forEach(node => node.classList.toggle("active", node.dataset.value === c.artStyle)); styleInput.value = c.artStyle; };
  COMIC_STYLE_PRESETS.forEach(preset => styleRow.appendChild(h("button", { type: "button", class: "comic-chip" + (preset.value === c.artStyle ? " active" : ""), dataset: { value: preset.value }, text: preset.label, onclick: () => { c.artStyle = preset.value; syncStyle(); } })));
  styleInput.addEventListener("input", syncStyle);
  const parallel = h("select", { class: "vsc-select", title: "可并发生成的分镜批次数" }, ...[1, 2, 3, 4].map(n => h("option", { value: String(n), text: `${n} 批${n === Number(c.recommendedParallel) ? "（推荐）" : ""}` })));
  parallel.value = String(Math.max(1, Math.min(4, Number(c.parallelBatches) || 1)));
  parallel.addEventListener("change", () => { c.parallelBatches = Number(parallel.value) || 1; });
  form.appendChild(h("div", { class: "comic-form-grid" },
    h("label", {}, h("span", { class: "side-label", text: "章节（空=最新章节；最多 5 章）" }), input(c.chapters, "1 或 1-2 或 1,3", v => { c.chapters = v; })),
    h("label", {}, h("span", { class: "side-label", text: "画幅" }), select),
    h("label", {}, h("span", { class: "side-label", text: "目标时长（15–300 秒）" }), input(String(c.duration), "60", v => { c.duration = Number(v) || 60; })),
    h("label", {}, h("span", { class: "side-label", text: "分镜并发批次（1–4）" }), parallel, h("small", { class: "side-hint", text: `本机推荐 ${c.recommendedParallel} 批；仅当分镜被拆成多批时生效，本地单槽模型用 1。` })),
    h("label", { class: "comic-wide" }, h("span", { class: "side-label", text: "画风 / 美术指导" }), styleInput, styleRow),
    h("label", { class: "comic-wide" }, h("span", { class: "side-label", text: "改编要求（可选）" }), input(c.brief, "保留主线；更悬疑；前 3 秒强钩子；突出角色心理…", v => { c.brief = v; })),
    h("label", { class: "comic-wide" }, h("span", { class: "side-label", text: "交接目录（可选；空=项目 comic/inbox；可粘贴带引号路径）" }), input(c.handoffDir, "例如 D:\\AI动态漫\\收件箱（资源管理器“复制文件地址”的引号会自动去掉）", v => { c.handoffDir = v; }))));
  if (!ep) {
    form.appendChild(h("div", { class: "comic-actions" },
      h("button", { type: "button", class: "vsc-btn comic-primary", disabled: c.busy, onclick: () => runComicAction("script") }, icon("edit"), c.busy ? "生成中…" : "生成中间剧本"),
      h("button", { type: "button", class: "vsc-btn small secondary", disabled: c.busy, onclick: () => runComicAction("pipeline") }, icon("play"), "直接跑全套（剧本 + 分镜 + 交接包）")));
  }
  return form;
}

function buildComicRegenerate(ep) {
  const c = IDE.comic;
  const progress = ep.storyboard_progress;
  const box = h("details", { class: "chapter-details comic-regenerate" }, h("summary", { text: "重新生成 / 从头重跑…" }));
  box.appendChild(h("div", { class: "comic-actions" },
    h("button", { type: "button", class: "vsc-btn small secondary", disabled: c.busy, onclick: () => runComicAction("script") }, icon("edit"), "重新生成中间剧本"),
    ep.script ? h("button", { type: "button", class: "vsc-btn small secondary", disabled: c.busy, onclick: () => runComicAction("storyboard") }, icon("cpu"), progress ? "继续未完成分镜" : "重新生成分镜") : null,
    ep.script ? h("button", { type: "button", class: "vsc-btn small secondary", disabled: c.busy, onclick: () => runComicAction("pipeline") }, icon("play"), "全流程重跑") : null,
    progress ? h("button", { type: "button", class: "vsc-btn small secondary", disabled: c.busy, onclick: () => runComicAction("storyboard", { fresh: true }) }, icon("refresh"), "丢弃断点，从头重跑分镜") : null));
  box.appendChild(h("p", { class: "side-hint", text: "重新生成剧本会清空当前分镜及全部旧图/配音关联（磁盘文件保留）；重新生成分镜会清空图库关联与成片轨。需要保留旧版，请先「复制为副本」。" }));
  return box;
}

function buildComicExports(ep) {
  const c = IDE.comic;
  const box = h("details", { class: "chapter-details comic-export" }, h("summary", { text: "导出与交接 · 成片 ZIP / 字幕 / 时间轴 / 连续性手册" }));
  const btn = (kind, label, iconName = "export", primary = false) => h("button", { type: "button", class: "vsc-btn small " + (primary ? "comic-primary" : "secondary"), disabled: c.bundleBusy || c.busy, onclick: () => comicExport(kind) }, icon(iconName), label);
  box.append(h("div", { class: "comic-export-bar comic-export-primary" },
    h("button", { type: "button", class: "vsc-btn comic-primary", disabled: c.bundleBusy || c.busy || !ep.script, onclick: () => comicBundle(ep) }, icon("archive"), c.bundleBusy ? "正在打包…" : "下载全部成片包 ZIP"),
    ep.storyboard ? btn("copy-prompt", "复制全部英文提示词", "copy") : null,
    ep.storyboard ? btn("copy-typetale", "复制 TypeTale 导入稿", "copy") : null));
  box.appendChild(h("div", { class: "comic-export-bar" },
    btn("script-md", "剧本 MD", "md"), btn("script-json", "剧本 JSON", "json"),
    ep.storyboard ? btn("storyboard-csv", "分镜 CSV", "export") : null,
    ep.storyboard ? btn("timeline-csv", "时间轴 CSV", "clock") : null,
    ep.storyboard ? btn("subtitles-srt", "字幕 SRT", "book") : null,
    ep.storyboard ? btn("continuity-md", "连续性手册 MD", "book") : null,
    ep.storyboard ? btn("typetale", "TypeTale 导入稿", "book") : null,
    ep.storyboard ? btn("prompts", "抽图提示词 TXT", "export") : null));
  if (ep.storyboard) {
    box.appendChild(h("div", { class: "comic-handoff" }, h("b", { text: "交接目录：" }), h("code", { text: c.data.handoff_dir }),
      h("button", { type: "button", class: "vsc-btn small secondary", onclick: async () => { const err = await window.desktop?.openPath?.(c.data.handoff_dir); if (err) toast("打开目录失败：" + err, "error"); } }, icon("folder"), "打开交接目录"),
      c.data.handoff_fallback ? h("p", { class: "side-hint", text: "原交接目录在这台机器不存在，已改用当前项目的 comic/inbox。" }) : null));
  } else {
    box.appendChild(h("p", { class: "side-hint", text: "当前只有剧本；生成分镜后会自动补齐时间轴、字幕、连续性手册、成片 ZIP 等交付物。" }));
  }
  return box;
}

/* ---------------------------------------------------------------- 组件：分镜板 */
function comicShotSearchBlob(shot) {
  return [shot.id, shot.scene_id, shot.shot_size, shot.camera, shot.action, shot.dialogue, shot.narration, shot.sfx, shot.speaker, (shot.characters || []).join(" "), shot.image_prompt, shot.negative_prompt].join(" ").toLowerCase();
}
function buildComicBoard(ep) {
  const c = IDE.comic, shots = (ep.storyboard && ep.storyboard.shots) || [], board = ep.storyboard || {};
  const q = (c.data && c.data.quality) || {}, issuesByShot = new Map();
  (q.issues || []).forEach(issue => { if (issue.shot_id && issue.severity !== "info") issuesByShot.set(issue.shot_id, (issuesByShot.get(issue.shot_id) || []).concat(issue)); });
  const wrap = h("section", { class: "comic-board", "aria-label": "分镜脚本" });
  wrap.appendChild(h("div", { class: "comic-board-head" },
    h("div", {}, h("h3", { text: `分镜脚本 · ${shots.length} 镜 · ${board.total_duration} 秒 · ${board.aspect_ratio || "9:16"}` }), h("p", { class: "side-hint", text: "先看质检，再按场景定位；点「编辑」改结构，点「AI 重写」只迭代某一镜。" }))));

  const sceneIds = [...new Set(shots.map(shot => shot.scene_id).filter(Boolean))];
  const sceneSelect = h("select", { class: "vsc-select", title: "按场景筛选" }, h("option", { value: "all", text: "全部场景" }), ...sceneIds.map(id => h("option", { value: id, text: id })));
  sceneSelect.value = sceneIds.includes(c.shotScene) ? c.shotScene : "all";
  sceneSelect.addEventListener("change", () => { c.shotScene = sceneSelect.value; applyComicShotFilters(wrap); });
  const statusSelect = h("select", { class: "vsc-select", title: "按图片/质检状态筛选" },
    h("option", { value: "all", text: "全部状态" }), h("option", { value: "todo", text: "待出图" }), h("option", { value: "done", text: "已出图" }), h("option", { value: "issues", text: "有质检提醒" }));
  statusSelect.value = c.shotStatus || "all";
  statusSelect.addEventListener("change", () => { c.shotStatus = statusSelect.value; applyComicShotFilters(wrap); });
  const search = h("input", { class: "vsc-input comic-shot-search", placeholder: "搜索镜头号 / 动作 / 台词 / 提示词（多个词用空格）…", value: c.shotSearch || "" });
  search.addEventListener("input", () => { c.shotSearch = search.value; applyComicShotFilters(wrap); });
  wrap.appendChild(h("div", { class: "comic-shot-toolbar" }, search, sceneSelect, statusSelect, h("span", { class: "side-hint comic-shot-filter-count", id: "comic-shot-filter-count", text: `显示 ${shots.length}/${shots.length} 镜` })));

  const list = h("div", { class: "comic-shot-list" });
  shots.forEach(shot => {
    const generated = (ep.generated_images || {})[shot.id] || {};
    const imageCount = (generated.clean_images || generated.images || []).length;
    const shotIssues = issuesByShot.get(shot.id) || [];
    const issueText = shotIssues.map(issue => issue.title).join(" · ");
    const promptBox = h("details", { class: "comic-shot-prompt" }, h("summary", { text: "生图提示词" }),
      h("div", { class: "comic-prompt" }, h("p", { text: shot.image_prompt || "" }),
        h("button", { type: "button", class: "vsc-btn small secondary", onclick: () => copyWithToast(shot.image_prompt || "", `${shot.id} 生图提示词`) }, icon("copy"), "复制")),
      h("small", { class: "side-hint", text: "负面词：" + (shot.negative_prompt || "") }));
    const card = h("article", { class: "comic-shot-card" + (shotIssues.length ? " has-issues" : ""), id: `comic-shot-${shot.id}`,
      dataset: { search: comicShotSearchBlob(shot), scene: shot.scene_id || "", image: imageCount ? "1" : "0", issues: shotIssues.length ? "1" : "0" } },
      h("div", { class: "comic-shot-head" },
        h("div", { class: "comic-shot-title" },
          h("b", { class: "comic-shot-id", text: shot.id }), h("span", { class: "meta-chip", text: `${Number(shot.duration || 0).toFixed(1)}s` }),
          h("span", { class: "meta-chip", text: shot.shot_size || "—" }), h("span", { class: "meta-chip", text: shot.camera || "—" }),
          h("span", { class: "meta-chip comic-chip-scene", text: shot.scene_id || "未分场" }),
          imageCount ? h("span", { class: "meta-chip comic-done-chip", text: `已出图 ${imageCount}` }) : h("span", { class: "meta-chip comic-todo-chip", text: "待出图" }),
          shotIssues.length ? h("span", { class: "meta-chip comic-warn-chip", text: `质检 ${shotIssues.length} 项` }) : null),
        h("div", { class: "comic-shot-tools" },
          h("button", { type: "button", class: "vsc-btn small secondary", disabled: c.busy, onclick: () => comicEditShot(ep, shot.id) }, icon("edit"), "编辑"),
          h("button", { type: "button", class: "vsc-btn small secondary", disabled: c.busy, onclick: () => comicRegenerateShot(ep, shot.id) }, icon("cpu"), "AI 重写"))),
      (shot.characters || []).length ? h("div", { class: "comic-shot-characters", text: "人物：" + shot.characters.join("、") }) : null,
      shot.action ? h("p", { class: "comic-shot-action", text: shot.action }) : null,
      shot.dialogue ? h("div", { class: "comic-shot-line" }, h("b", { text: shot.speaker || "角色" }), "：" + shot.dialogue) : null,
      shot.narration ? h("div", { class: "comic-shot-narration", text: "旁白：" + shot.narration }) : null,
      shot.sfx ? h("div", { class: "comic-shot-sfx", text: "音效：" + shot.sfx }) : null,
      shotIssues.length ? h("div", { class: "comic-shot-issue-line", title: issueText }, icon("warning"), h("span", { text: issueText })) : null,
      promptBox);
    list.appendChild(card);
  });
  wrap.appendChild(list);
  wrap.appendChild(h("div", { class: "comic-shot-filter-empty hidden", id: "comic-shot-filter-empty" },
    h("p", { class: "empty-note", text: "没有镜头匹配当前搜索 / 场景 / 状态筛选。" }),
    h("button", { type: "button", class: "vsc-btn small secondary", onclick: () => { c.shotSearch = ""; c.shotScene = "all"; c.shotStatus = "all"; renderActiveEditor(); }, text: "清空筛选" })));
  applyComicShotFilters(wrap);
  return wrap;
}

/* ---------------------------------------------------------------- 组件：生图路由 */
function buildComicImageRouter(ep) {
  const c = IDE.comic, plan = c.imagePlan, box = h("details", { class: "chapter-details comic-image-router", id: "comic-image-router" });
  box.appendChild(h("summary", { text: "生图调度 · 自动扫描工具并比较时间 / 金钱成本" }));
  box.appendChild(h("div", { class: "comic-board-head" }, h("h3", { text: "生图工具扫描 · 成本/时间路由" }), h("span", { class: "side-hint", text: "只对真实 HTTP API 工具无人值守提交；元宝等纯 GUI 仅检测与报价，不伪造自动提交。" })));
  const numInput = (value, update) => { const i = h("input", { class: "vsc-input", value: String(value) }); i.addEventListener("input", () => update(Number(i.value) || 0)); return i; };
  box.appendChild(h("div", { class: "comic-form-grid" },
    h("label", {}, h("span", { class: "side-label", text: "你的时间价值（元/小时）" }), numInput(c.timeValue, (v) => { c.timeValue = v; })),
    h("label", {}, h("span", { class: "side-label", text: "预算上限（元，0=不限）" }), numInput(c.budget, (v) => { c.budget = v; })),
    h("label", {}, h("span", { class: "side-label", text: "最长等待（秒，0=不限）" }), numInput(c.maxWait, (v) => { c.maxWait = v; }))));
  box.appendChild(h("div", { class: "comic-actions" }, h("button", { type: "button", class: "vsc-btn", disabled: c.imageBusy || c.busy, onclick: () => comicPlanImages(ep) }, icon("search"), c.imageBusy ? "扫描/提交中…" : "自动扫描生图工具并计算最优方案")));
  if (plan) {
    const sel = plan.plan.selected;
    box.appendChild(h("div", { class: "comic-plan-summary" }, sel ? h("b", { text: `推荐：${plan.plan.selected_name} · 总价值 ¥${plan.plan.estimates.find(x => x.id === sel).total_value_cny}（金钱 + 时间价值）` }) : h("b", { text: "当前没有可无人值守自动提交的可用工具。" })));
    for (const e of plan.plan.estimates) {
      const t = plan.scan.tools.find(x => x.id === e.id) || {};
      box.appendChild(h("div", { class: "comic-tool-row" }, h("b", { text: e.name || t.name }), h("span", { class: "meta-chip", text: t.kind || "—" }),
        h("span", { text: t.detected ? e.feasible ? `¥${e.money_cny} · ${e.wall_seconds}s · 时间价值 ¥${e.time_value_cny} · 总价值 ¥${e.total_value_cny}` : (e.reason || "不可用") : "未检测到" }),
        e.feasible ? h("button", { type: "button", class: "vsc-btn small", disabled: c.imageBusy || c.busy, onclick: () => comicSubmitImages(ep, e.id) }, icon("play"), sel === e.id ? "按最优方案自动提交" : "自动提交到此工具") : null));
    }
    box.appendChild(h("p", { class: "side-hint", text: "估价=金钱成本 + 预计墙钟秒数/3600 × 时间价值；预算或等待上限超出时判为不可行。模型和平台价格会变，以实际账单/界面为准。" }));
  }
  const generated = ep.generated_images || {};
  const done = Object.entries(generated).filter(([, v]) => (v.images || []).length);
  if (done.length) box.appendChild(h("div", { class: "comic-generated-summary", text: `已自动生成 ${done.length} 镜：${done.map(([id, v]) => `${id}（${v.images.length}张）`).join("、")}` }));
  return box;
}

/* ---------------------------------------------------------------- 主面板 */
function buildComicPane() {
  const pane = h("div", { class: "editor-pane active" }), wrap = h("div", { class: "special-pane comic-pane" }), c = IDE.comic;
  const ep = c.newEpisode ? null : (c.data && c.data.episode) || null;
  const q = c.data && c.data.quality;
  const data = c.data || {};

  wrap.appendChild(h("div", { class: "special-head comic-head" },
    h("div", {}, h("span", { class: "comic-kicker", text: "SPINNING MIST · SHORT DRAMA STUDIO" }), h("h2", { text: "短剧工坊" }), h("p", { text: "小说 → 中间剧本 → 分镜与英文提示词 → 质检 / 交付成片包 → 生图与剪映" })),
    h("div", { class: "comic-head-actions" },
      h("button", { type: "button", class: "vsc-btn small secondary", title: "打开图库与配音时间轴", onclick: openGalleryWorkbench }, icon("folder"), "图库 · 配音"),
      h("button", { type: "button", class: "vsc-btn small secondary", title: "刷新剧集", disabled: c.busy || c.loading, onclick: () => ensureComic(true, c.episodeId) }, icon("refresh"), "刷新"))));

  const stage = !ep ? 0 : ep.storyboard ? (q && q.ready ? 3 : 2) : ep.script ? 1 : 0;
  wrap.appendChild(h("div", { class: "comic-steps", "aria-label": "短剧流程" },
    ...[["① 中间剧本", "script"], ["② 分镜 · 台词 · 英文提示词", "storyboard"], ["③ 完片质检", "quality"], ["④ 成片交接包", "delivery"]].map(([text, key], index) => h("span", { class: (index < stage ? "done" : "") + (index === stage ? " current" : ""), dataset: { step: key }, text }))));

  const progressBox = h("div", { class: "comic-progress-box hidden", id: "comic-progress-box", role: "status", "aria-live": "polite" });
  applyComicProgress(progressBox, comicProgressInfo());
  wrap.appendChild(progressBox);

  if (c.error) wrap.appendChild(h("div", { class: "form-error comic-error", role: "alert" }, h("b", { text: "短剧工坊：" }), h("span", { text: c.error })));
  if (c.loading && !c.data) { wrap.appendChild(h("div", { class: "empty-note", text: "正在读取短剧剧集与质检信息…" })); pane.appendChild(wrap); return pane; }

  if (c.data && ((c.data.episodes || []).length || c.newEpisode)) wrap.appendChild(buildComicEpisodeBar(ep));
  if (c.newEpisode) {
    wrap.appendChild(h("div", { class: "comic-new-banner" }, icon("plus"), h("div", {}, h("b", { text: "正在新建剧集，不会覆盖现有剧集" }), h("span", { text: " 填好下面的章节与创作设置后，点「生成中间剧本」或「直接跑全套」。新剧集会拿到下一个 ep 编号。" }))));
  }

  if (ep) {
    wrap.appendChild(buildComicOverview(ep));
    if (ep.storyboard) {
      wrap.appendChild(buildComicQualityPanel(ep));
      const timeline = buildComicTimeline(ep); if (timeline) wrap.appendChild(timeline);
    } else if (ep.script) {
      wrap.appendChild(h("div", { class: "comic-next-step" },
        h("div", {}, h("b", { text: "中间剧本已就绪，下一步：拆成可制作的分镜" }), h("p", { text: "模型会按短剧节奏分配镜头，写出纯英文抽图提示词、台词、旁白和音效，并自动生成完片质检与交接文件。" })),
        h("button", { type: "button", class: "vsc-btn comic-primary", disabled: c.busy, onclick: () => runComicAction("storyboard") }, icon("play"), c.busy ? "生成中…" : (ep.storyboard_progress ? "继续未完成分镜" : "生成分镜与英文抽图提示词"))));
    }
    const scriptBox = buildComicScriptBox(ep); if (scriptBox) wrap.appendChild(scriptBox);
    const characters = buildComicCharacters(ep); if (characters) wrap.appendChild(characters);
  }

  wrap.appendChild(buildComicSetupForm(ep));
  if (ep) wrap.appendChild(buildComicRegenerate(ep));
  if (ep && ep.script) wrap.appendChild(buildComicExports(ep));
  if (ep && ep.storyboard) {
    wrap.appendChild(buildComicImageRouter(ep));
    wrap.appendChild(buildComicBoard(ep));
  } else if (!ep && !c.loading) {
    wrap.appendChild(h("div", { class: "empty-note comic-empty" }, h("b", { text: "还没有短剧剧集。" }), h("p", { text: "选择小说章节与创作设置，从「生成中间剧本」开始；也可以直接跑全套。所有生成结果都会保存在当前作品的 comic/ 目录。" })));
  } else if (ep && !ep.storyboard) {
    wrap.appendChild(h("div", { class: "empty-note comic-empty", text: "分镜生成后，这里会出现完片质检、节奏时间带、可筛选分镜卡片、单镜编辑与成片交接包。" }));
  }
  pane.appendChild(wrap); return pane;
}
