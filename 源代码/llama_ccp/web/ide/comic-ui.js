/* ================================================================ 文本批量生图：小说 → 中间剧本 → 分镜/抽图提示词 → 交接包 */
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
  if (["comic", "gallery"].includes(activeTab()?.kind)) renderActiveEditor();
  try {
    c.data = await api(`/api/projects/${encodeURIComponent(IDE.pid)}/comic`);
    if (c.data && c.data.episode && c.data.episode.options) {
      const o = c.data.episode.options;
      if (!c.chapters && c.data.episode.source) c.chapters = (c.data.episode.source.chapters || []).join(",");
      if (o.art_style) c.artStyle = o.art_style; if (o.aspect_ratio) c.aspect = o.aspect_ratio; if (o.target_duration) c.duration = o.target_duration; if (o.creative_brief) c.brief = o.creative_brief;
    }
  } catch (err) { c.error = err.message; }
  c.loading = false;
  if (["comic", "gallery"].includes(activeTab()?.kind)) renderActiveEditor();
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

async function comicPlanImages(ep) {
  const c = IDE.comic; if (c.imageBusy) return; c.imageBusy = true; c.imagePlan = null; renderActiveEditor();
  try { c.imagePlan = await api(`/api/projects/${encodeURIComponent(IDE.pid)}/comic/images/plan`, { method: "POST", body: { episode_id: ep.id, shot_count: (ep.storyboard.shots || []).length, time_value_cny_per_hour: c.timeValue, budget_cny: c.budget, max_wait_seconds: c.maxWait } }); }
  catch (err) { c.error = err.message; toast("扫描生图工具失败：" + err.message, "error"); }
  c.imageBusy = false; renderActiveEditor();
}
async function comicSubmitImages(ep, providerId) {
  const c = IDE.comic; if (c.imageBusy || !providerId) return; c.imageBusy = true; renderActiveEditor();
  try {
    const res = await api(`/api/projects/${encodeURIComponent(IDE.pid)}/comic/images/submit`, { method: "POST", body: { episode_id: ep.id, provider_id: providerId, only_missing: true } });
    toast(`自动提交完成：${res.submitted.length} 镜成功${res.failures.length ? `，${res.failures.length} 镜失败` : ""}`, res.failures.length ? "error" : "success");
    await ensureComic(true);
  } catch (err) { c.error = err.message; toast("自动提交失败：" + err.message, "error"); }
  c.imageBusy = false; renderActiveEditor();
}
function buildComicImageRouter(ep) {
  const c = IDE.comic, plan = c.imagePlan, box = h("details", { class: "chapter-details comic-image-router", id: "comic-image-router" });
  box.appendChild(h("summary", { text: "生图调度 · 自动扫描工具并比较时间 / 金钱成本" }));
  box.appendChild(h("div", { class: "comic-board-head" }, h("h3", { text: "生图工具扫描 · 成本/时间路由" }), h("span", { class: "side-hint", text: "只对真实 HTTP API 工具无人值守提交；元宝等纯 GUI 仅检测与报价，不伪造自动提交。" })));
  const numInput = (value, update) => { const i = h("input", { class: "vsc-input", value: String(value) }); i.addEventListener("input", () => update(Number(i.value) || 0)); return i; };
  box.appendChild(h("div", { class: "comic-form-grid" },
    h("label", {}, h("span", { class: "side-label", text: "你的时间价值（元/小时）" }), numInput(c.timeValue, (v) => { c.timeValue = v; })),
    h("label", {}, h("span", { class: "side-label", text: "预算上限（元，0=不限）" }), numInput(c.budget, (v) => { c.budget = v; })),
    h("label", {}, h("span", { class: "side-label", text: "最长等待（秒，0=不限）" }), numInput(c.maxWait, (v) => { c.maxWait = v; }))));
  box.appendChild(h("div", { class: "comic-actions" }, h("button", { type: "button", class: "vsc-btn", disabled: c.imageBusy, onclick: () => comicPlanImages(ep) }, icon("search"), c.imageBusy ? "扫描/提交中…" : "自动扫描生图工具并计算最优方案")));
  if (plan) {
    const sel = plan.plan.selected;
    box.appendChild(h("div", { class: "comic-plan-summary" }, sel ? h("b", { text: `推荐：${plan.plan.selected_name} · 总价值 ¥${plan.plan.estimates.find(x => x.id === sel).total_value_cny}（金钱 + 时间价值）` }) : h("b", { text: "当前没有可无人值守自动提交的可用工具。" })));
    for (const e of plan.plan.estimates) {
      const t = plan.scan.tools.find(x => x.id === e.id) || {};
      const row = h("div", { class: "comic-tool-row" }, h("b", { text: e.name || t.name }), h("span", { class: "meta-chip", text: t.kind || "—" }),
        h("span", { text: t.detected ? e.feasible ? `¥${e.money_cny} · ${e.wall_seconds}s · 时间价值 ¥${e.time_value_cny} · 总价值 ¥${e.total_value_cny}` : (e.reason || "不可用") : "未检测到" }),
        e.feasible ? h("button", { type: "button", class: "vsc-btn small", disabled: c.imageBusy, onclick: () => comicSubmitImages(ep, e.id) }, icon("play"), sel === e.id ? "按最优方案自动提交" : "自动提交到此工具") : null);
      box.appendChild(row);
    }
    box.appendChild(h("p", { class: "side-hint", text: "估价=金钱成本 + 预计墙钟秒数/3600 × 时间价值；预算或等待上限超出时判为不可行。模型和平台价格会变，以实际账单/界面为准。" }));
  }
  const generated = ep.generated_images || {};
  const done = Object.entries(generated).filter(([, v]) => (v.images || []).length);
  if (done.length) box.appendChild(h("div", { class: "comic-generated-summary", text: `已自动生成 ${done.length} 镜：${done.map(([id, v]) => `${id}（${v.images.length}张）`).join("、")}` }));
  return box;
}

function buildComicPane() {
  const pane = h("div", { class: "editor-pane active" }), wrap = h("div", { class: "special-pane comic-pane" }), c = IDE.comic;
  const ep = c.data && c.data.episode;
  wrap.appendChild(h("div", { class: "special-head" },
    h("div", {}, h("h2", { text: "文本批量生图" }), h("p", { text: "小说 → 中间剧本 → 分镜与提示词 → 生图 → 交接文件" })),
    h("button", { type: "button", class: "vsc-btn small secondary", title: "刷新剧集", onclick: () => openComicWorkbench() }, icon("refresh"), "刷新")));
  const completed = !ep ? 0 : ep.storyboard ? 3 : ep.script ? 1 : 0;
  wrap.appendChild(h("div", { class: "comic-steps" }, ...["① 中间剧本", "② 分镜 · 台词 · 时值", "③ 抽图提示词", "④ 交接包"].map((text, i) => h("span", { class: i < completed ? "done" : "", text }))));
  if (c.error) wrap.appendChild(h("div", { class: "form-error comic-error", text: c.error }));
  if (c.loading && !c.data) wrap.appendChild(h("div", { class: "empty-note", text: "正在读取剧集…" }));

  const input = (value, placeholder, update) => { const el = h("input", { class: "vsc-input", placeholder, value }); el.value = value || ""; el.addEventListener("input", () => update(el.value)); return el; };
  const select = h("select", { class: "vsc-select" }, ...["9:16", "16:9", "1:1"].map(x => h("option", { value: x, text: x }))); select.value = c.aspect || "9:16"; select.addEventListener("change", () => c.aspect = select.value);
  const form = h("details", { class: "chapter-details comic-setup", open: !ep },
    h("summary", { text: ep ? "创作设置 · 章节 / 画幅 / 时长 / 画风（点此修改后重新生成）" : "创作设置 · 章节 / 画幅 / 时长 / 画风" }));
  form.appendChild(h("div", { class: "comic-form-grid" },
    h("label", {}, h("span", { class: "side-label", text: "章节（空=最新章节）" }), input(c.chapters, "1 或 1-2 或 1,3", (v) => { c.chapters = v; })),
    h("label", {}, h("span", { class: "side-label", text: "画幅" }), select),
    h("label", {}, h("span", { class: "side-label", text: "目标时长（秒）" }), input(String(c.duration), "60", (v) => { c.duration = Number(v) || 60; })),
    h("label", {}, h("span", { class: "side-label", text: "画风 / 美术指导" }), input(c.artStyle, "日系动画电影感…", (v) => { c.artStyle = v; })),
    h("label", { class: "comic-wide" }, h("span", { class: "side-label", text: "改编要求（可选）" }), input(c.brief, "保留主线；更悬疑；突出角色心理…", (v) => { c.brief = v; })),
    h("label", { class: "comic-wide" }, h("span", { class: "side-label", text: "交接目录（可选；空=项目 comic/inbox）" }), input(c.handoffDir, "例如 D:\\AI动态漫\\收件箱", (v) => { c.handoffDir = v; }))));

  if (!ep || !ep.script) {
    form.appendChild(h("div", { class: "comic-actions" }, h("button", { type: "button", class: "vsc-btn comic-primary", disabled: c.busy, onclick: () => runComicAction("script") }, icon("edit"), c.busy ? "生成中…" : "生成中间剧本"),
      h("button", { type: "button", class: "vsc-btn small secondary", disabled: c.busy, onclick: () => runComicAction("pipeline") }, icon("play"), "直接跑全套（剧本 + 分镜）")));
  } else if (!ep.storyboard) {
    form.appendChild(h("div", { class: "comic-actions" }, h("button", { type: "button", class: "vsc-btn comic-primary", disabled: c.busy, onclick: () => runComicAction("storyboard") }, icon("play"), c.busy ? "生成中…" : "生成分镜与抽图提示词")));
  }
  wrap.appendChild(form);

  if (ep) {
    const regenerate = h("details", { class: "chapter-details comic-regenerate" }, h("summary", { text: "重新生成…" }), h("div", { class: "comic-actions" },
      h("button", { type: "button", class: "vsc-btn small secondary", disabled: c.busy, onclick: () => runComicAction("script") }, icon("edit"), "重新生成中间剧本"),
      ep.script ? h("button", { type: "button", class: "vsc-btn small secondary", disabled: c.busy, onclick: () => runComicAction("storyboard") }, icon("cpu"), "重新生成分镜") : null,
      h("button", { type: "button", class: "vsc-btn small secondary", disabled: c.busy, onclick: () => runComicAction("pipeline") }, icon("play"), "全流程重跑")));
    wrap.appendChild(h("div", { class: "comic-meta" }, h("b", { text: `${ep.id} · ${ep.title}` }), h("span", { text: `${ep.storyboard ? `${(ep.storyboard.shots || []).length} 镜 · ${ep.storyboard.total_duration} 秒` : ep.script ? "中间剧本已生成" : ep.status} · 第 ${(ep.source.chapters || []).join("、")} 章` }), regenerate));

    if (ep.script) {
      const exportBox = h("details", { class: "chapter-details comic-export" }, h("summary", { text: "导出与复制交接文件" }));
      exportBox.appendChild(h("div", { class: "comic-export-bar" },
        h("button", { type: "button", class: "vsc-btn small secondary", onclick: () => comicExport("script-md") }, icon("export"), "剧本 MD"),
        h("button", { type: "button", class: "vsc-btn small secondary", onclick: () => comicExport("script-json") }, icon("json"), "剧本 JSON"),
        ep.storyboard ? h("button", { type: "button", class: "vsc-btn small secondary", onclick: () => comicExport("storyboard-csv") }, icon("export"), "分镜 CSV") : null,
        ep.storyboard ? h("button", { type: "button", class: "vsc-btn small secondary", onclick: () => comicExport("typetale") }, icon("book"), "TypeTale 导入稿") : null,
        ep.storyboard ? h("button", { type: "button", class: "vsc-btn small secondary", onclick: () => comicExport("prompts") }, icon("export"), "抽图提示词包") : null,
        ep.storyboard ? h("button", { type: "button", class: "vsc-btn small secondary", onclick: () => comicExport("copy-prompt") }, icon("copy"), "复制提示词") : null,
        ep.storyboard ? h("button", { type: "button", class: "vsc-btn small secondary", onclick: () => comicExport("copy-typetale") }, icon("copy"), "复制 TypeTale 导入稿") : null));
      if (ep.storyboard) exportBox.appendChild(h("div", { class: "comic-handoff" }, h("b", { text: "交接目录：" }), h("code", { text: c.data.handoff_dir }),
        h("button", { type: "button", class: "vsc-btn small secondary", onclick: async () => { const err = await window.desktop?.openPath?.(c.data.handoff_dir); if (err) toast("打开目录失败：" + err, "error"); } }, icon("folder"), "打开交接目录"),
        c.data.handoff_fallback ? h("p", { class: "side-hint", text: "原交接目录在这台机器不存在，已改用当前项目的 comic/inbox。" }) : null));
      wrap.appendChild(exportBox);
      if (ep.storyboard) wrap.appendChild(buildComicImageRouter(ep));
      const details = h("details", { class: "chapter-details comic-script" }, h("summary", { text: "中间剧本 · 查看与核对" }), h("pre", { class: "comic-md", text: c.data.script_markdown || "" }));
      wrap.appendChild(details);
    }
    if (ep.storyboard) {
      const shots = ep.storyboard.shots || [], board = h("div", { class: "comic-board" });
      board.appendChild(h("div", { class: "comic-board-head" }, h("h3", { text: `分镜脚本 · ${shots.length} 镜 · ${ep.storyboard.total_duration} 秒 · ${ep.storyboard.aspect_ratio}` })));
      for (const s of shots) {
        const generated = (ep.generated_images || {})[s.id] || {};
        const promptBox = h("details", { class: "comic-shot-prompt" }, h("summary", { text: "生图提示词" }),
          h("div", { class: "comic-prompt" }, h("p", { text: s.image_prompt || "" }), h("button", { type: "button", class: "vsc-btn small secondary", onclick: () => copyWithToast(s.image_prompt || "", `${s.id} 提示词已复制`) }, icon("copy"), "复制")),
          h("small", { class: "side-hint", text: "负面词：" + (s.negative_prompt || "") }));
        board.appendChild(h("div", { class: "comic-shot-card" },
          h("div", { class: "comic-shot-head" }, h("b", { text: s.id }), h("span", { class: "meta-chip", text: `${s.duration}s · ${s.shot_size} · ${s.camera}` }), h("span", { class: "side-hint", text: (s.characters || []).join("、") }),
            (generated.clean_images || generated.images || []).length ? h("span", { class: "meta-chip comic-done-chip", text: `已出图 ${(generated.clean_images || generated.images || []).length}` }) : null),
          h("div", { class: "comic-shot-action", text: s.action || "" }),
          s.dialogue ? h("div", { class: "comic-shot-line" }, h("b", { text: s.speaker || "角色" }), "：" + s.dialogue) : null,
          s.narration ? h("small", { text: "旁白：" + s.narration }) : null,
          promptBox));
      }
      wrap.appendChild(board);
    }
  } else {
    wrap.appendChild(h("div", { class: "empty-note", text: "还没有剧集。填写创作设置后，从「生成中间剧本」开始。" }));
  }
  pane.appendChild(wrap); return pane;
}
