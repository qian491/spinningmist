/* Live2D studio: high-fidelity Cubism (.moc3) first, card-driven Lite draft as fallback. */
"use strict";

function live2dDefaultState() {
  return {
    data: null,
    loading: false,
    error: "",
    busy: false,
    activeName: "",
    expression: "neutral",
    autoIdle: true,
    gaze: true,
    blinking: true,
    talking: false,
    raf: 0,
    started: 0,
    blinkStart: 0,
    nextBlink: 0,
    pointer: { x: 0, y: 0 },
    batch: null,
    batchPolling: false,
  };
}

function live2dActiveModel() {
  const data = IDE.live2d && IDE.live2d.data;
  if (!data || !Array.isArray(data.models) || !data.models.length) return null;
  return data.models.find((item) => item.name === IDE.live2d.activeName) || data.models[0];
}

function live2dIsHd(item) {
  return Boolean(item && item.hd && item.hd.available);
}

function live2dHdPost(action, extra = {}) {
  const frame = document.getElementById("l2d-hd-frame");
  if (!frame || !frame.contentWindow) return;
  frame.contentWindow.postMessage({ source: "spinning-mist-hd-parent", action, ...extra }, location.origin);
}

function stopLive2dAnimation() {
  const state = IDE.live2d;
  if (!state) return;
  if (state.raf) cancelAnimationFrame(state.raf);
  state.raf = 0;
}

function live2dSelect(name) {
  const model = IDE.live2d.data && (IDE.live2d.data.models || []).find((item) => item.name === name);
  if (!model) return;
  IDE.live2d.activeName = name;
  IDE.live2d.expression = live2dIsHd(model) ? "neutral" : ((model.model && model.model.style && model.model.style.expression) || "neutral");
  IDE.live2d.talking = false;
  IDE.live2d.pointer = { x: 0, y: 0 };
  stopLive2dAnimation();
  renderSidebar();
  renderActiveEditor();
}

function live2dSetExpression(expression) {
  IDE.live2d.expression = expression;
  IDE.live2d.talking = false;
  const hd = live2dIsHd(live2dActiveModel());
  if (hd) {
    const map = { neutral: "", smile: "Smile", stern: "Angry", sad: "Sad", surprised: "Surprise", think: "Smirk" };
    if (map[expression]) live2dHdPost("motion", { name: map[expression] });
    else live2dHdPost("reset");
  }
  const stage = document.getElementById("l2d-stage");
  if (stage && !hd) {
    stage.dataset.expression = expression;
    const svg = stage.querySelector(".l2d-svg");
    if (svg) svg.dataset.expression = expression;
  }
  $$(".l2d-expr-btn").forEach((button) => button.classList.toggle("active", button.dataset.expr === expression));
  const talk = document.getElementById("l2d-talk-btn");
  if (talk) { talk.classList.remove("active"); talk.textContent = hd ? "说话 · 再点停止" : "试说话"; }
}

async function ensureLive2d(force = false) {
  const pid = IDE.pid;
  const state = IDE.live2d;
  if (!pid || !state) return;
  if (state.loading) return;
  state.loading = true;
  state.error = "";
  try {
    const data = await api(`/api/projects/${encodeURIComponent(pid)}/live2d`);
    if (IDE.pid !== pid || state !== IDE.live2d) return;
    state.data = data;
    const models = data.models || [];
    if (!models.some((item) => item.name === state.activeName)) {
      const initial = models.find((item) => live2dIsHd(item)) || models[0];
      state.activeName = initial ? initial.name : "";
      state.expression = initial && !live2dIsHd(initial) && initial.model && initial.model.style ? initial.model.style.expression : "neutral";
      state.talking = false;
    }
  } catch (err) {
    if (IDE.pid === pid && state === IDE.live2d) state.error = err.message;
  } finally {
    if (state === IDE.live2d) state.loading = false;
  }
  if (IDE.pid !== pid) return;
  if (activeTab() && activeTab().kind === "live2d") renderActiveEditor();
  if (IDE.activeView === "live2d") renderSidebar();
  live2dPollBatch();
}

async function live2dRebuildCurrent() {
  if (!IDE.pid || IDE.live2d.busy) return;
  const model = live2dActiveModel();
  IDE.live2d.busy = true;
  renderActiveEditor();
  try {
    const data = await api(`/api/projects/${encodeURIComponent(IDE.pid)}/live2d/rebuild`, { method: "POST", body: { name: model ? model.name : undefined } });
    IDE.live2d.data = data;
    if (!model && data.models && data.models.length) IDE.live2d.activeName = data.models[0].name;
    toast(`已根据「${model ? model.name : "人物卡"}」重建 Live2D 分层纸偶`, "success");
    if (IDE.detail) {
      IDE.detail.live2d = { ok: true, engine: data.engine, count: data.count, rebuilt: data.rebuilt, models: data.models.map(({ model: _m, svg: _s, ...rest }) => rest), error: "" };
    }
  } catch (err) {
    toast("重建 Live2D 失败：" + err.message, "error");
  } finally {
    IDE.live2d.busy = false;
    renderSidebar();
    renderActiveEditor();
  }
}

function live2dBatchIsRunning() {
  const batch = IDE.live2d && IDE.live2d.batch;
  return Boolean(batch && batch.status === "running");
}

async function live2dPollBatch(force = false) {
  const state = IDE.live2d;
  if (!state || !IDE.pid) return;
  if (state.batchPolling && !force) return;
  state.batchPolling = true;
  const pid = IDE.pid;
  try {
    const status = await api(`/api/projects/${encodeURIComponent(pid)}/live2d-hd/batch`);
    if (IDE.pid !== pid || IDE.live2d !== state) return;
    const wasRunning = Boolean(state.batch && state.batch.status === "running");
    state.batch = status;
    if (status && status.status === "running") {
      state.batchPolling = false;
      renderSidebar();
      renderActiveEditor();
      setTimeout(() => { if (IDE.live2d === state) live2dPollBatch(); }, 2500);
      return;
    }
    state.batchPolling = false;
    if (wasRunning) {
      await ensureLive2d();
      renderSidebar();
      renderActiveEditor();
      toast(status && status.status === "done" ? "高保真HD批量生成完成" : "高保真HD批量生成结束", status && status.status === "done" ? "success" : "error");
    }
  } catch (err) {
    state.batchPolling = false;
  }
}

async function live2dStartHdBatch(names = null, force = false, fromSource = false) {
  const state = IDE.live2d;
  if (!state || !IDE.pid || state.busy || live2dBatchIsRunning()) return;
  state.busy = true;
  renderSidebar();
  renderActiveEditor();
  try {
    const body = { force: Boolean(force) };
    if (Array.isArray(names) && names.length) body.names = names;
    if (fromSource) {
      body.from_source = true;
      body.regenerate_psd = true;
      body.steps = 30;
      body.resolution = 512;
    }
    const status = await api(`/api/projects/${encodeURIComponent(IDE.pid)}/live2d-hd/batch`, { method: "POST", body });
    state.batch = status;
    toast(status && status.dry_run ? "已开始高保真HD批量检查（dry-run）" : (fromSource ? "已开始原画→30步See-through→PSD→HD" : "已开始高保真HD批量生成"), "success");
  } catch (err) {
    toast("启动高保真HD批量失败：" + err.message, "error");
  } finally {
    state.busy = false;
    renderSidebar();
    renderActiveEditor();
  }
  live2dPollBatch(true);
}

function live2dDownload(name, text, type) {
  const blob = new Blob([text], { type });
  const url = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = url;
  link.download = name;
  document.body.appendChild(link);
  link.click();
  link.remove();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

function live2dExportCurrent(kind = "svg") {
  const item = live2dActiveModel();
  if (!item) return;
  if (kind === "json") {
    live2dDownload(`${item.name}-live2d-rig.json`, JSON.stringify(item.model, null, 2) + "\n", "application/json;charset=utf-8");
    toast("已导出分层参数与动作契约（rig JSON）", "success");
  } else {
    live2dDownload(`${item.name}-live2d.svg`, item.svg || "", "image/svg+xml;charset=utf-8");
    toast("已导出分层矢量立绘（SVG）", "success");
  }
}

function live2dToggleTalk() {
  IDE.live2d.talking = !IDE.live2d.talking;
  if (live2dIsHd(live2dActiveModel())) live2dHdPost("talk", { value: IDE.live2d.talking });
  const button = document.getElementById("l2d-talk-btn");
  if (button) {
    button.classList.toggle("active", IDE.live2d.talking);
    button.textContent = IDE.live2d.talking ? "正在说话 · 再点停止" : (live2dIsHd(live2dActiveModel()) ? "说话 · 再点停止" : "试说话");
  }
}

function live2dToggleGaze() {
  IDE.live2d.gaze = !IDE.live2d.gaze;
  if (live2dIsHd(live2dActiveModel())) live2dHdPost("follow", { value: IDE.live2d.gaze });
  const button = document.getElementById("l2d-gaze-btn");
  if (button) {
    button.classList.toggle("active", IDE.live2d.gaze);
    button.textContent = IDE.live2d.gaze ? "眼神跟随：开" : "眼神跟随：关";
  }
  if (!IDE.live2d.gaze) IDE.live2d.pointer = { x: 0, y: 0 };
}

function live2dToggleIdle() {
  IDE.live2d.autoIdle = !IDE.live2d.autoIdle;
  const button = document.getElementById("l2d-idle-btn");
  if (button) {
    button.classList.toggle("active", IDE.live2d.autoIdle);
    button.textContent = IDE.live2d.autoIdle ? "呼吸待机：开" : "呼吸待机：关";
  }
}

function live2dBuildSidebar() {
  const state = IDE.live2d;
  const wrap = h("div", { class: "side-pad live2d-sidebar" });
  wrap.appendChild(h("p", { class: "side-hint", style: "margin:0 0 9px", text: "打开项目时已按人物卡自动建好。改外貌、服装、配件或气质后，重新打开或点重建即可同步。" }));
  if (state.loading && !state.data) {
    wrap.appendChild(h("div", { class: "empty-note", text: "正在读取人物卡的 Live2D 分层纸偶…" }));
    return wrap;
  }
  if (state.error) wrap.appendChild(h("div", { class: "empty-note", text: "读取失败：" + state.error }));
  const models = ((state.data && state.data.models) || []).slice().sort((a, b) => Number(live2dIsHd(b)) - Number(live2dIsHd(a)));
  if (!models.length) {
    wrap.appendChild(h("div", { class: "empty-note", text: "还没有人物卡。请先在「新建角色」或 characters.json 里写下外貌与服装。" }));
    return wrap;
  }
  const hdCount = Number((state.data && state.data.hd_count) || 0);
  wrap.appendChild(h("div", { class: "side-title-row" }, h("span", { class: "side-label", style: "margin:0", text: `人物模型 · ${models.length}` }), h("span", { class: "lib-status", text: hdCount ? `高保真 ${hdCount} / Lite ${models.length - hdCount}` : "仅 Lite 草稿" })));
  const batchRunning = live2dBatchIsRunning();
  wrap.appendChild(h("button", { type: "button", class: "vsc-btn small secondary", disabled: state.busy || batchRunning, onclick: () => live2dStartHdBatch(null, true, true), text: batchRunning ? "高保真HD生成中…" : "高保真HD批量生成（原画→PSD→moc3）" }));
  if (state.batch && state.batch.status && state.batch.status !== "idle") {
    wrap.appendChild(h("div", { class: "side-hint", text: `高保真HD后台任务：${state.batch.status}${state.batch.message ? " · " + state.batch.message : ""}` }));
  }
  for (const item of models) {
    const active = item.name === (live2dActiveModel() || {}).name;
    const traits = item.traits || {};
    const hd = live2dIsHd(item);
    const row = h("button", { type: "button", class: "l2d-char-row" + (active ? " active" : ""), onclick: () => live2dSelect(item.name) },
      h("span", { class: "l2d-char-avatar", text: item.name.slice(0, 1) }),
      h("span", { class: "l2d-char-main" }, h("b", { text: item.name }), h("small", { text: `${traits.hair_color || "发色"} · ${traits.hair_style_label || traits.hair_style || "发型"} / ${traits.outfit_style_label || traits.outfit_style || "服装"}` })),
      h("span", { class: "l2d-quality-tag " + (hd ? "hd" : "lite"), text: hd ? "HD" : "Lite" }),
      active ? h("span", { class: "l2d-live-dot", title: "正在预览" }) : null);
    wrap.appendChild(row);
  }
  wrap.appendChild(h("div", { class: "side-hint", style: "margin-top:10px", text: "首帧来自人物卡：发色、发型、瞳色、服装、配饰、常驻表情与动作均由卡面字段确定性推断，不联网、不调用绘图模型。" }));
  wrap.appendChild(h("div", { class: "side-hint", text: hdCount ? `已有 ${hdCount} 位角色装有高保真 Cubism .moc3，打开即优先显示；标记 Lite 的其余角色仍是待替换的矢量草稿。` : "当前项目只有 Live2D Lite 矢量草稿（低保真占位）。高保真 Cubism .moc3 接入后会优先显示，不会再把草稿当最终成品。" }));
  return wrap;
}

function live2dTraitChips(item) {
  const traits = (item && item.traits) || {};
  const chips = [
    `${traits.hair_color || "发色"}·${traits.hair_style_label || traits.hair_style || "发型"}`,
    `${traits.eye_color || "瞳色"}眼睛`,
    `${traits.outfit_color || "色彩"}·${traits.outfit_style_label || traits.outfit_style || "服装"}`,
    ...(traits.accessories || []),
  ];
  return h("div", { class: "l2d-chip-row" }, ...chips.map((text) => h("span", { class: "l2d-chip", text })));
}

function buildLive2dHdPane(state, item) {
  const hd = item.hd || {};
  const pid = IDE.pid;
  const wrap = h("div", { class: "special-pane live2d-pane live2d-hd-pane" });
  wrap.appendChild(h("div", { class: "special-head live2d-head" },
    h("div", {}, h("span", { class: "live2d-kicker hd", text: "LIVE2D CUBISM · HIGH FIDELITY · REAL MOC3" }), h("h2", { text: "高保真 Cubism · 真 .moc3" }), h("p", { text: "应用现在直接加载官方 Cubism Core 可运行的 .moc3：高分辨率原画分层、眼口独立、头身变形、物理回摆与 20 组动作。不是四层 SVG 矢量草稿。" })),
    h("div", { class: "live2d-head-actions" },
      h("a", { class: "vsc-btn small secondary", href: hd.model_url, target: "_blank", rel: "noopener", text: "打开 model3.json" }),
      h("button", { type: "button", class: "vsc-btn small secondary", onclick: () => ensureLive2d(), text: "刷新模型清单" }),
      h("button", { type: "button", class: "vsc-btn small secondary", disabled: state.busy || live2dBatchIsRunning(), onclick: () => live2dStartHdBatch([item.name], true, true), text: live2dBatchIsRunning() ? "HD生成中…" : "从原画重建当前HD" }))));
  const stage = h("div", { class: "l2d-stage l2d-stage-hd", id: "l2d-stage" });
  const iframe = h("iframe", {
    class: "l2d-hd-frame", id: "l2d-hd-frame", title: `高保真 Live2D · ${item.name}`,
    src: `/hd/player.html?pid=${encodeURIComponent(pid)}&name=${encodeURIComponent(item.name)}`,
    allow: "autoplay",
  });
  stage.appendChild(iframe);
  const syncFollow = () => { [350, 900, 1800, 3200].forEach((ms) => setTimeout(() => live2dHdPost("follow", { value: state.gaze }), ms)); };
  iframe.addEventListener("load", syncFollow);
  const stageCard = h("div", { class: "l2d-stage-card l2d-stage-card-hd" },
    h("div", { class: "l2d-stage-topline" }, h("span", { class: "l2d-ready-dot" }), h("span", { text: `CUBISM HD · ${item.name} · 高保真自动绑骨完成` }), h("span", { class: "l2d-stage-mode", text: "REAL .MOC3" })),
    stage,
    h("div", { class: "l2d-stage-footer" }, h("span", { text: "移动鼠标：眼神与头部跟随" }), h("span", { text: "物理回摆 / 眨眼 / 口型由 Cubism 模型驱动" })));
  const labels = { neutral: "自然", smile: "微笑", stern: "严肃", sad: "难过", surprised: "惊讶", think: "思考" };
  const hdMotionMap = { neutral: "", smile: "Smile", stern: "Angry", sad: "Sad", surprised: "Surprise", think: "Smirk" };
  const groups = new Set(hd.motion_groups || []);
  const expressionButtons = h("div", { class: "l2d-expr-row" });
  for (const key of ["neutral", "smile", "stern", "sad", "surprised", "think"]) {
    if (key !== "neutral" && !groups.has(hdMotionMap[key])) continue;
    expressionButtons.appendChild(h("button", { type: "button", class: "l2d-expr-btn" + (state.expression === key ? " active" : ""), dataset: { expr: key }, onclick: () => live2dSetExpression(key), text: labels[key] }));
  }
  const motionLabels = { Blink: "眨眼", Head_yaw: "转头", Body_bow: "鞠躬", Head_roll: "歪头", Head_pitch: "抬头", Body_sway: "轻摇", Smirk: "轻笑", Look: "张望", Sweep: "扫视", Brows: "挑眉" };
  const motionRow = h("div", { class: "l2d-action-row" });
  for (const name of ["Blink", "Head_yaw", "Body_bow", "Head_roll", "Body_sway", "Smirk"]) {
    if (!groups.has(name)) continue;
    motionRow.appendChild(h("button", { type: "button", class: "vsc-btn small secondary", onclick: () => live2dHdPost("motion", { name }), text: motionLabels[name] || name }));
  }
  motionRow.appendChild(h("button", { type: "button", class: "vsc-btn small secondary", onclick: () => { live2dHdPost("reset"); IDE.live2d.expression = "neutral"; IDE.live2d.talking = false; renderActiveEditor(); }, text: "复位" }));
  const controls = h("div", { class: "l2d-controls" },
    h("div", { class: "l2d-control-block" }, h("span", { class: "l2d-control-label", text: "表情" }), expressionButtons),
    h("div", { class: "l2d-control-block" }, h("span", { class: "l2d-control-label", text: "动作" }), motionRow),
    h("div", { class: "l2d-control-block" }, h("span", { class: "l2d-control-label", text: "口型" }),
      h("div", { class: "l2d-action-row" },
        h("button", { type: "button", id: "l2d-talk-btn", class: "vsc-btn small secondary", onclick: () => live2dToggleTalk(), text: state.talking ? "正在说话 · 再点停止" : "说话 · 再点停止" }),
        h("button", { type: "button", id: "l2d-gaze-btn", class: "vsc-btn small secondary active", onclick: () => live2dToggleGaze(), text: state.gaze ? "眼神跟随：开" : "眼神跟随：关" }),
        h("button", { type: "button", class: "vsc-btn small secondary", onclick: () => live2dHdPost("motion", { name: "Idle" }), text: "待机循环" }))));
  const profile = h("aside", { class: "l2d-profile-card l2d-profile-card-hd" },
    h("div", { class: "l2d-profile-eyebrow", text: "CUBISM .MOC3 → LIVE2D WEB" }),
    h("h3", { text: item.name }),
    h("p", { class: "l2d-role", text: (item.traits || {}).role || "" }),
    live2dTraitChips(item),
    h("div", { class: "l2d-facts" },
      h("div", {}, h("span", { text: "模型" }), h("b", { text: `真 .moc3 · ${(Number(hd.moc_bytes || 0) / 1048576).toFixed(2)} MiB` })),
      h("div", {}, h("span", { text: "分层与网格" }), h("b", { text: `${hd.part_count || "?"} 部件 · ${hd.parameter_count || "?"} 参数` })),
      h("div", {}, h("span", { text: "动作 / 物理" }), h("b", { text: `${hd.motion_count || groups.size} 组动作 · ${hd.physics ? "已启用" : "无"}物理` })),
      h("div", {}, h("span", { text: "生成管线" }), h("b", { text: "See-through → image2live2d" })),
      h("div", {}, h("span", { text: "建档时间" }), h("b", { text: String(hd.generated_at || "").slice(0, 16).replace("T", " ") || "—" }))),
    h("p", { class: "l2d-tip", text: "这是官方 Cubism Core 驱动的真实模型：可切换表情、独立动作、物理回摆和眼神跟随；不是预设视频或静态贴图。" }),
    h("details", { class: "l2d-rig-details", open: true }, h("summary", { text: `动作组（${groups.size}）` }),
      h("div", { class: "l2d-motion-chips" }, ...Array.from(groups).map((name) => h("span", { class: "l2d-chip", text: motionLabels[name] || name }))),
      h("p", { text: "模型文件位于项目 live2d_hd/ 目录；.moc3、model3.json、纹理、physics3 与 motion3 全部离线随项目保存。" })));
  wrap.appendChild(h("div", { class: "l2d-layout" }, h("section", { class: "l2d-preview-col" }, stageCard, controls), profile));
  wrap.appendChild(h("p", { class: "live2d-footnote", text: `此角色已切换为高保真 Cubism 模型（${hd.part_count || "?"} 部件 / ${hd.parameter_count || "?"} 参数 / ${hd.motion_count || groups.size} 动作）。同一项目中其他未标记 HD 的角色仍是 Lite 草稿，应用不会再把草稿显示成已完成的高保真模型。` }));
  return wrap;
}

function buildLive2dPane() {
  const state = IDE.live2d;
  const pid = IDE.pid;
  const item = live2dActiveModel();
  if (item && live2dIsHd(item)) return buildLive2dHdPane(state, item);
  const wrap = h("div", { class: "special-pane live2d-pane" });
  wrap.appendChild(h("div", { class: "special-head live2d-head" },
    h("div", {}, h("span", { class: "live2d-kicker", text: "LIVE2D LITE // 人物卡驱动" }), h("h2", { text: "会呼吸的角色纸偶" }), h("p", { text: "人物一入项目就有自己的分层立绘。发色、发型、服装与标志物直接读取人物卡；原生矢量动作不依赖网络、外部绘图模型或 Cubism 编辑器。" })),
    h("div", { class: "live2d-head-actions" },
      h("button", { type: "button", class: "vsc-btn small secondary", disabled: state.busy, onclick: () => live2dRebuildCurrent() }, icon("refresh"), state.busy ? "正在重建…" : "按人物卡重建"),
      h("button", { type: "button", class: "vsc-btn small secondary", disabled: !item, onclick: () => live2dExportCurrent("json") }, icon("export"), "导出 rig JSON"))));
  if (!state.data && !state.loading) {
    wrap.appendChild(h("div", { class: "empty-note", text: "正在读取人物卡建好的纸偶…" }));
    ensureLive2d();
    return wrap;
  }
  if (state.error) wrap.appendChild(h("div", { class: "live2d-error", text: "读取 Live2D 工坊失败：" + state.error }));
  if (!item) {
    wrap.appendChild(h("div", { class: "empty-note", text: "还没有可用的角色纸偶。新建人物卡后，系统会在打开项目时自动生成。" }));
    return wrap;
  }
  const traits = (item.traits || {});
  const expression = state.expression || "neutral";
  const stage = h("div", { class: "l2d-stage", id: "l2d-stage", dataset: { expression } });
  stage.innerHTML = item.svg || "";
  const bindPointer = () => {
    stage.addEventListener("pointermove", (event) => {
      if (!IDE.live2d.gaze) return;
      const rect = stage.getBoundingClientRect();
      if (!rect.width || !rect.height) return;
      IDE.live2d.pointer = {
        x: Math.max(-1, Math.min(1, ((event.clientX - rect.left) / rect.width) * 2 - 1)),
        y: Math.max(-1, Math.min(1, ((event.clientY - rect.top) / rect.height) * 2 - 1)),
      };
    });
    stage.addEventListener("pointerleave", () => { IDE.live2d.pointer = { x: 0, y: 0 }; });
  };
  bindPointer();
  const stageCard = h("div", { class: "l2d-stage-card" },
    h("div", { class: "l2d-stage-topline" }, h("span", { class: "l2d-ready-dot" }), h("span", { text: `LIVE · ${item.name} · 自动建档完成` }), h("span", { class: "l2d-stage-mode", text: "PROCEDURAL 2.5D" })),
    stage,
    h("div", { class: "l2d-stage-footer" }, h("span", { text: "移动鼠标：眼神跟随" }), h("span", { text: "眨眼 / 呼吸由本地逐帧计算" })));
  const expressionButtons = h("div", { class: "l2d-expr-row" });
  const labels = { neutral: "自然", smile: "微笑", stern: "严肃", sad: "难过", surprised: "惊讶", think: "思考" };
  for (const key of ["neutral", "smile", "stern", "sad", "surprised", "think"]) {
    expressionButtons.appendChild(h("button", { type: "button", class: "l2d-expr-btn" + (expression === key ? " active" : ""), dataset: { expr: key }, onclick: () => live2dSetExpression(key), text: labels[key] }));
  }
  const controls = h("div", { class: "l2d-controls" },
    h("div", { class: "l2d-control-block" }, h("span", { class: "l2d-control-label", text: "表情" }), expressionButtons),
    h("div", { class: "l2d-control-block" }, h("span", { class: "l2d-control-label", text: "即时动作" }),
      h("div", { class: "l2d-action-row" },
        h("button", { type: "button", id: "l2d-talk-btn", class: "vsc-btn small secondary", onclick: () => live2dToggleTalk(), text: state.talking ? "正在说话 · 再点停止" : "试说话" }),
        h("button", { type: "button", id: "l2d-gaze-btn", class: "vsc-btn small secondary active", onclick: () => live2dToggleGaze(), text: state.gaze ? "眼神跟随：开" : "眼神跟随：关" }),
        h("button", { type: "button", id: "l2d-idle-btn", class: "vsc-btn small secondary active", onclick: () => live2dToggleIdle(), text: state.autoIdle ? "呼吸待机：开" : "呼吸待机：关" }))),
    h("div", { class: "l2d-control-block" }, h("span", { class: "l2d-control-label", text: "导出" }),
      h("button", { type: "button", class: "vsc-btn small secondary", onclick: () => live2dExportCurrent("svg") }, icon("export"), "导出分层 SVG")));
  const profile = h("aside", { class: "l2d-profile-card" },
    h("div", { class: "l2d-profile-eyebrow", text: "CHARACTER SHEET → PUPPET" }),
    h("h3", { text: item.name }),
    h("p", { class: "l2d-role", text: traits.role || "" }),
    live2dTraitChips(item),
    h("div", { class: "l2d-facts" },
      h("div", {}, h("span", { text: "档案指纹" }), h("code", { text: (item.fingerprint || "").slice(0, 12) })),
      h("div", {}, h("span", { text: "建档时间" }), h("b", { text: String(item.generated_at || "").slice(0, 16).replace("T", " ") })),
      h("div", {}, h("span", { text: "图层" }), h("b", { text: `${(item.model.layers || []).length} 层 · 4 层独立运动` })),
      h("div", {}, h("span", { text: "默认神态" }), h("b", { text: labels[expression] || traits.expression_label || "自然" }))),
    h("p", { class: "l2d-tip", text: "试试把鼠标移到舞台左右，看角色眼神与头部跟随；再切到“惊讶”或“微笑”。" }),
    h("details", { class: "l2d-rig-details" }, h("summary", { text: "分层与动作契约" }),
      h("ul", {}, ...(item.model.layers || []).map((layer) => h("li", {}, h("b", { text: layer.label }), " — ", layer.motion))),
      h("p", { text: "立绘、动作参数与 SVG 都落盘在项目 live2d/ 目录，不占内存、不依赖在线服务。" })));
  const layout = h("div", { class: "l2d-layout" }, h("section", { class: "l2d-preview-col" }, stageCard, controls), profile);
  wrap.appendChild(layout);
  wrap.appendChild(h("p", { class: "live2d-footnote", text: "“人物卡一更新，纸偶跟着换装。” 首次打开项目、创建角色、克隆或导入项目时，系统会自动按最新角色卡生成或刷新所有纸偶；不需要等第一章生成。" }));
  // Keep the same object across rebuilds and restart the single animation loop
  // after the pane has been inserted into the document.
  state.nextBlink = performance.now() + 900;
  state.blinkStart = 0;
  setTimeout(() => { if (IDE.pid === pid && activeTab()?.kind === "live2d") live2dStartAnimation(); }, 0);
  return wrap;
}

function live2dStartAnimation() {
  stopLive2dAnimation();
  const state = IDE.live2d;
  const stage = document.getElementById("l2d-stage");
  if (!stage) return;
  const svg = stage.querySelector(".l2d-svg");
  if (!svg) return;
  const rig = svg.querySelector("#l2d-rig");
  const head = svg.querySelector("#l2d-head");
  const hairBack = svg.querySelector("#l2d-hair-back");
  const eyes = Array.from(svg.querySelectorAll(".l2d-eye-inner"));
  const gazes = Array.from(svg.querySelectorAll(".l2d-gaze"));
  const brows = [svg.querySelector("#l2d-brow-left"), svg.querySelector("#l2d-brow-right")].filter(Boolean);
  const mouths = Array.from(svg.querySelectorAll(".l2d-mouth"));
  const now = performance.now();
  state.started = now;
  state.nextBlink = now + 700 + Math.random() * 1200;
  state.blinkStart = 0;
  const reduced = window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  const tick = (time) => {
    if (!document.body.contains(stage) || activeTab()?.kind !== "live2d") {
      state.raf = 0;
      return;
    }
    const t = (time - state.started) / 1000;
    const expression = state.expression || "neutral";
    const speak = Boolean(state.talking);
    const breath = state.autoIdle && !reduced ? Math.sin((t * Math.PI * 2) / 4.6) : 0;
    if (rig) rig.setAttribute("transform", `translate(0 ${(breath * 3.2).toFixed(2)})`);
    const pointer = state.gaze ? state.pointer : { x: 0, y: 0 };
    const headAngle = (state.autoIdle && !reduced ? Math.sin(t * 1.23) * 1.5 : 0) + pointer.x * 2.8 + (speak ? Math.sin(t * 7.2) * 0.7 : 0);
    const headX = pointer.x * 3.3 + Math.sin(t * 0.74) * 1.2;
    const headY = pointer.y * 1.7 + breath * 1.25;
    if (head) head.setAttribute("transform", `translate(${headX.toFixed(2)} ${headY.toFixed(2)}) rotate(${headAngle.toFixed(2)} 300 430)`);
    if (hairBack) hairBack.setAttribute("transform", `translate(${(headX * 0.72).toFixed(2)} ${(headY * 0.55).toFixed(2)}) rotate(${(headAngle * 0.82 + Math.sin(t * 1.7) * (reduced ? 0 : 0.9)).toFixed(2)} 300 300)`);
    // blinking: quick close, short hold, smooth open
    let blink = 1;
    if (state.blinking && !reduced) {
      if (!state.blinkStart && time >= state.nextBlink) state.blinkStart = time;
      if (state.blinkStart) {
        const dt = time - state.blinkStart;
        if (dt > 180) {
          state.blinkStart = 0;
          state.nextBlink = time + 1600 + Math.random() * 2800;
        } else {
          blink = Math.max(0.08, Math.abs(Math.cos((dt / 180) * Math.PI)));
          // Make the middle of the blink mostly closed.
          blink = Math.min(blink, dt > 35 && dt < 110 ? 0.1 : blink);
        }
      }
    }
    const eyeOpen = expression === "surprised" ? 1.08 : expression === "smile" ? 0.93 : 1;
    for (const eye of eyes) eye.setAttribute("transform", `scale(1 ${(blink * eyeOpen).toFixed(3)})`);
    const gx = pointer.x * 3.8 + Math.sin(t * 0.63) * 0.55 + (speak ? Math.sin(t * 2.2) * 0.35 : 0);
    const gy = pointer.y * 2.4 + Math.cos(t * 0.7) * 0.3;
    for (const gaze of gazes) gaze.setAttribute("transform", `translate(${gx.toFixed(2)} ${gy.toFixed(2)})`);
    const browMap = {
      neutral: [0, 0, 0, 0], smile: [-3, -2, -3, 2], stern: [2, 1, 13, -13], sad: [3, 1, -10, 10],
      surprised: [-8, -8, 0, 0], think: [-4, 1, 8, -2],
    };
    const [bly, bry, blr, brr] = browMap[expression] || browMap.neutral;
    if (brows.length === 2) {
      brows[0].setAttribute("transform", `translate(0 ${bly}) rotate(${blr})`);
      brows[1].setAttribute("transform", `translate(0 ${bry}) rotate(${brr})`);
    }
    let mouth = expression === "smile" ? "smile" : (expression === "stern" || expression === "sad") ? "frown" : expression === "surprised" ? "open" : "neutral";
    if (speak) {
      const wave = Math.abs(Math.sin(t * 11.5));
      mouth = wave > 0.68 ? "wide" : wave > 0.26 ? "open" : (expression === "smile" ? "smile" : "neutral");
    }
    for (const node of mouths) node.style.display = node.dataset.mouth === mouth ? "inline" : "none";
    state.raf = requestAnimationFrame(tick);
  };
  state.raf = requestAnimationFrame(tick);
}
