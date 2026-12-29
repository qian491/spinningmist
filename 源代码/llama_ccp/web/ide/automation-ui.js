/* Auto progress with explicit brake points + live view of the shared model gate. */
"use strict";

const AUTORUN_ACTIVE = new Set(["running", "waiting", "braking"]);
const AUTORUN_HOLD = new Set(["running", "waiting", "braking", "paused"]);
const AUTORUN_STATUS_TEXT = {
  idle: "未启动", running: "自动推进中", waiting: "排队等待共享资源", braking: "刹车中 · 等本轮收尾",
  paused: "已到刹车点 · 等你确认", completed: "已自动收车", stopped: "已停止", error: "出错自动刹车",
};

function autorunDefaultState() {
  return {
    data: null, loading: false, busy: false, error: "", timer: 0,
    form: { max_rounds: 3, brake_every: 1, max_chars: 3000, max_minutes: 30 },
    syncedRunId: "",
  };
}

function resetAutomationState() {
  if (IDE.autorun && IDE.autorun.timer) clearTimeout(IDE.autorun.timer);
  IDE.autorun = autorunDefaultState();
}

function resourceSnapshot() {
  return (IDE.resources && IDE.resources.data) || (IDE.autorun && IDE.autorun.data && IDE.autorun.data.resources) || null;
}

function renderResourceStatus() {
  const snap = resourceSnapshot();
  const text = document.getElementById("status-resource-text");
  const button = document.getElementById("status-resource");
  if (!text || !button) return;
  if (!snap) { text.textContent = "闸门 · 待机"; button.classList.remove("busy", "waiting"); return; }
  const waiting = Number(snap.waiting || 0);
  const active = Number(snap.active_count || 0);
  if (waiting) text.textContent = `闸门 · ${active} 占用 / ${waiting} 排队`;
  else if (active) text.textContent = `闸门 · ${active} 占用中`;
  else text.textContent = "闸门 · 空闲";
  button.classList.toggle("waiting", waiting > 0);
  button.classList.toggle("busy", !waiting && active > 0);
  const resourceBox = document.getElementById("autorun-resource-live");
  if (resourceBox) resourceBox.replaceChildren(...resourceReadoutNodes(snap));
}

function resourceReadoutNodes(snap) {
  const root = [];
  const resources = (snap.resources || []);
  root.push(h("div", { class: "autorun-resource-line" }, h("span", { text: `共享模型闸门：${snap.active_count || 0} 在运行 · ${snap.waiting || 0} 排队` }), h("span", { class: "autorun-resource-tag", text: resources.length ? "FIFO · 按到达顺序" : "暂无模型调用" })));
  for (const item of resources.slice(0, 4)) {
    const active = (item.active || []).map((x) => x.label || x.owner).join("、") || "空闲";
    const queued = (item.queued || []).map((x, i) => `${i + 1}. ${x.label || x.owner}`).join("  ");
    root.push(h("div", { class: "autorun-resource-row" },
      h("b", { text: `${item.label || item.name} · ${item.active_count || 0}/${item.capacity || 1}` }),
      h("span", { text: active }),
      queued ? h("small", { text: `等待：${queued}` }) : null));
  }
  return root;
}

async function ensureResources(silent = true) {
  if (!IDE.resources || IDE.resources.loading) return;
  IDE.resources.loading = true;
  try {
    const data = await api("/api/resources");
    IDE.resources.data = data;
  } catch (err) {
    if (!silent) toast("读取资源闸门失败：" + err.message, "error");
  } finally {
    IDE.resources.loading = false;
  }
  renderResourceStatus();
}

function startResourceWatch() {
  if (window.__spinningMistResourceTimer) clearInterval(window.__spinningMistResourceTimer);
  window.__spinningMistResourceTimer = setInterval(() => { if (IDE.pid && !document.hidden) ensureResources(true); }, 2600);
}

function applyAutorunData(data) {
  const state = IDE.autorun;
  state.data = data;
  if (data && data.config && state.syncedRunId !== data.run_id && data.status !== "idle") {
    state.form = { ...state.form, ...data.config };
    state.syncedRunId = data.run_id || "";
  }
  if (data && data.resources) IDE.resources.data = data.resources;
}

function scheduleAutorunPoll() {
  const state = IDE.autorun;
  if (state.timer) clearTimeout(state.timer);
  state.timer = 0;
  if (!state.data || !AUTORUN_ACTIVE.has(state.data.status)) return;
  const pid = IDE.pid;
  state.timer = setTimeout(async () => {
    if (IDE.pid !== pid || IDE.autorun !== state) return;
    await ensureAutorun(true);
    await ensureResources(true);
    if (IDE.pid === pid && IDE.autorun === state && state.data && AUTORUN_ACTIVE.has(state.data.status)) {
      // The next auto-run round goes through the normal generation job queue;
      // reconnect its SSE stream so tokens and completion still appear live.
      if (state.data.current_job_id && !jobsForProject(pid).some((job) => job.id === state.data.current_job_id)) restoreGenerationJobs(pid);
      scheduleAutorunPoll();
    }
  }, 1200);
}

async function ensureAutorun(force = true) {
  const state = IDE.autorun;
  const pid = IDE.pid;
  if (!pid || !state || state.loading) return;
  state.loading = true;
  try {
    const data = await api(`/api/projects/${encodeURIComponent(pid)}/auto-run`);
    if (IDE.pid !== pid || IDE.autorun !== state) return;
    applyAutorunData(data);
    state.error = "";
  } catch (err) {
    if (IDE.pid === pid && IDE.autorun === state) state.error = err.message;
  } finally {
    if (state === IDE.autorun) state.loading = false;
  }
  if (IDE.pid !== pid || IDE.autorun !== state) return;
  scheduleAutorunPoll();
  renderResourceStatus();
  if (IDE.activeView === "write") renderSidebar();
}

function autorunFormNumber(key, labelText, min, max, help) {
  const state = IDE.autorun;
  const input = h("input", { type: "number", class: "vsc-input autorun-number", min: String(min), max: String(max), step: "1", value: String(state.form[key] ?? ""), disabled: state.busy || (state.data && AUTORUN_HOLD.has(state.data.status)), title: help, "aria-label": labelText });
  input.addEventListener("input", () => { state.form = { ...state.form, [key]: input.value }; });
  return h("label", { class: "autorun-field" }, h("span", { text: labelText }), input, h("small", { text: help }));
}

function autorunPost(action) {
  const state = IDE.autorun;
  if (!IDE.pid || state.busy) return;
  const pid = IDE.pid;
  state.busy = true;
  if (IDE.activeView === "write") renderSidebar();
  (async () => {
    try {
      let body = {};
      if (action === "start") {
        body = {
          ...state.form,
          note: (IDE.controls && IDE.controls.note || "").trim(),
          overrides: buildOverrides(),
          relation_overrides: buildRelationOverrides(),
        };
      }
      const data = await api(`/api/projects/${encodeURIComponent(pid)}/auto-run/${action}`, { method: "POST", body });
      if (IDE.pid !== pid) return;
      applyAutorunData(data);
      if (action === "start" || action === "resume") {
        IDE.activeView = "write"; IDE.sidebarVisible = true;
        setPanelVisible(true); setPanelTab("stream");
        if (!IDE.runtimeModels.data || !(IDE.runtimeModels.data.llm || {}).ready) ensureRuntimeModels(true);
        await restoreGenerationJobs(pid);
        toast(action === "start" ? `自动推进已启动：每 ${data.config.brake_every || "∞"} 轮设一个刹车点，最多 ${data.config.max_rounds} 轮` : "已解除刹车，继续自动推进", "success");
      } else if (action === "pause") {
        toast("已踩刹车：本轮保存后停车，不再发起下一轮", "success");
      } else if (action === "stop") {
        toast(data.status === "stopped" ? "已停止自动推进" : "停止中：本轮保存后停车", "success");
      }
      scheduleAutorunPoll();
      renderSidebar(); renderStatusbar();
    } catch (err) {
      state.error = err.message;
      toast("自动推进操作失败：" + err.message, "error");
      if (IDE.activeView === "write") renderSidebar();
    } finally {
      if (IDE.autorun === state) state.busy = false;
      if (IDE.pid === pid && IDE.activeView === "write") renderSidebar();
    }
  })();
}

function buildAutorunPanel() {
  const state = IDE.autorun;
  const snap = state.data;
  const status = snap ? snap.status : "idle";
  const running = AUTORUN_ACTIVE.has(status);
  const hold = AUTORUN_HOLD.has(status) || state.busy;
  const box = h("section", { class: "autorun-box", id: "autorun-panel" });
  box.appendChild(h("div", { class: "autorun-head" },
    h("div", {}, h("b", { text: "自动推进 · 刹车点" }), h("small", { text: "到点必停，模型调用结束后才收车" })),
    h("span", { class: "autorun-badge " + status, text: AUTORUN_STATUS_TEXT[status] || status })));
  const config = state.form;
  const fields = h("div", { class: "autorun-fields" },
    autorunFormNumber("max_rounds", "最多轮数", 1, 50, "安全上限"),
    autorunFormNumber("brake_every", "每几轮刹车", 0, 20, "0=不设常规刹车点"),
    autorunFormNumber("max_chars", "最多新写字数", 50, 200000, "到量自动收车"),
    autorunFormNumber("max_minutes", "最多分钟", 1, 1440, "到时自动收车"));
  fields.querySelectorAll("input").forEach((input) => { if (hold) input.disabled = true; });
  box.appendChild(fields);
  box.appendChild(h("p", { class: "autorun-help", text: "自动推进沿用当前导演指示、手动骰子和人工关系变化，每轮仍写入正文/关系/记忆。到刹车点会停下并等你确认；暂停/停止在当前这轮保存后生效；异常自动刹车；其他任务等这个项目时自动让路。" }));
  if (snap && snap.run_id) {
    const total = Math.max(1, Number((snap.config && snap.config.max_rounds) || config.max_rounds || 1));
    const done = Number(snap.completed_rounds || 0);
    const pct = Math.min(100, Math.round((done / total) * 100));
    box.appendChild(h("div", { class: "autorun-stats" },
      h("div", { class: "autorun-progress" }, h("i", { style: `width:${pct}%` })),
      h("span", { text: `${done}/${total} 轮 · 新写 ${snap.chars_added || 0} 字 · ${snap.chapters_added || 0} 章 + ${snap.forks_added || 0} 次分叉 · 刹车 ${snap.brake_count || 0} 次` })));
    if (snap.reason) box.appendChild(h("div", { class: "autorun-reason " + status, text: snap.reason }));
    if (snap.current_job_id) box.appendChild(h("div", { class: "autorun-current", text: `当前生成任务 ${snap.current_job_id.slice(0, 8)}…${snap.current_round ? ` · 第 ${snap.current_round} 轮` : ""}${status === "waiting" ? " · 正在等共享资源/前一项任务" : ""}` }));
  } else if (state.error) {
    box.appendChild(h("div", { class: "autorun-reason error", text: "读取自动推进状态失败：" + state.error }));
  } else {
    box.appendChild(h("p", { class: "autorun-help", text: "尚未启动。默认推进 3 轮，每完成 1 轮在刹车点等你确认；也可设置 0 关闭常规刹车点，但到轮数/字数/分钟上限仍会自动收车。" }));
  }
  if (state.error && snap) box.appendChild(h("div", { class: "autorun-reason error", text: state.error }));
  const actions = h("div", { class: "autorun-actions" });
  if (status === "running" || status === "waiting") {
    actions.appendChild(h("button", { type: "button", class: "vsc-btn small", disabled: state.busy, onclick: () => autorunPost("pause") }, icon("pause"), "踩刹车（本轮后暂停）"));
    actions.appendChild(h("button", { type: "button", class: "vsc-btn small secondary", disabled: state.busy, onclick: () => autorunPost("stop") }, icon("close"), "停止"));
  } else if (status === "braking") {
    actions.appendChild(h("button", { type: "button", class: "vsc-btn small secondary", disabled: true, onclick: () => {}, text: "刹车中 · 等本轮保存…" }));
    actions.appendChild(h("button", { type: "button", class: "vsc-btn small secondary", disabled: state.busy, onclick: () => autorunPost("stop") }, icon("close"), "改为立即停止"));
  } else if (status === "paused") {
    actions.appendChild(h("button", { type: "button", class: "vsc-btn small comic-primary", disabled: state.busy, onclick: () => autorunPost("resume") }, icon("play"), "确认并继续"));
    actions.appendChild(h("button", { type: "button", class: "vsc-btn small secondary", disabled: state.busy, onclick: () => autorunPost("stop") }, icon("close"), "结束自动推进"));
  } else {
    actions.appendChild(h("button", { type: "button", class: "vsc-btn small comic-primary", disabled: state.busy || !snap && state.loading || false, onclick: () => autorunPost("start") }, icon("play"), state.busy ? "正在启动…" : "开始自动推进"));
    const refresh = h("button", { type: "button", class: "vsc-btn small secondary", onclick: () => { ensureAutorun(true); ensureResources(true); } }, icon("refresh"), "刷新");
    actions.appendChild(refresh);
  }
  box.appendChild(actions);
  box.appendChild(h("div", { class: "autorun-resource-live", id: "autorun-resource-live" }, ...resourceReadoutNodes(resourceSnapshot() || { resources: [], active_count: 0, waiting: 0 })));
  return box;
}
