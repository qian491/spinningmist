/* Spinning Mist 动态漫画：在软件内用 Canvas 2D 实时合成，不依赖剪映。 */
function dynamicComicStyle() {
  if ($("#dynamic-comic-style")) return;
  const style = document.createElement("style"); style.id = "dynamic-comic-style";
  style.textContent = `
    .dynamic-comic-layer { position:fixed; inset:0; z-index:10050; display:flex; align-items:center; justify-content:center; padding:20px; background:rgba(0,0,0,.76); }
    .dynamic-comic-panel { width:min(940px,96vw); max-height:96vh; overflow:auto; color:#d8d8d8; background:#17191c; border:1px solid #3d444d; border-radius:9px; box-shadow:0 18px 70px rgba(0,0,0,.55); padding:15px 18px 17px; }
    .dynamic-comic-head { display:flex; align-items:center; gap:12px; margin-bottom:10px; }
    .dynamic-comic-head h3 { margin:0; font-size:17px; font-weight:600; color:#f0f0f0; }
    .dynamic-comic-kicker { color:#75b7ff; font-size:11px; letter-spacing:.12em; }
    .dynamic-comic-close { margin-left:auto; }
    .dynamic-comic-body { display:flex; gap:18px; align-items:flex-start; justify-content:center; flex-wrap:wrap; }
    .dynamic-comic-video { position:relative; overflow:hidden; border:1px solid #303841; border-radius:5px; background:#000; line-height:0; }
    .dynamic-comic-video canvas { display:block; height:min(67vh,640px); width:auto; max-width:min(360px,90vw); }
    .dynamic-comic-subtitles { position:absolute; left:4.5%; right:4.5%; bottom:6.5%; text-align:center; white-space:pre-wrap; color:#fff; font-size:clamp(12px,2vw,18px); font-weight:600; line-height:1.45; letter-spacing:.02em; text-shadow:0 1px 4px #000,0 0 10px rgba(0,0,0,.95); pointer-events:none; }
    .dynamic-comic-side { flex:1 1 260px; min-width:235px; max-width:390px; }
    .dynamic-comic-side p { color:#aab3bd; font-size:12px; line-height:1.65; margin:0 0 10px; }
    .dynamic-comic-side b { color:#e8edf2; }
    .dynamic-comic-facts { display:grid; grid-template-columns:1fr 1fr; gap:6px 10px; margin:10px 0 12px; font-size:12px; color:#aeb8c4; }
    .dynamic-comic-facts span { background:#20252b; border:1px solid #2e3740; border-radius:4px; padding:6px 8px; }
    .dynamic-comic-facts strong { color:#8fd3ff; margin-left:3px; }
    .dynamic-comic-controls { display:flex; align-items:center; gap:9px; flex-wrap:wrap; }
    .dynamic-comic-controls input[type=range] { flex:1; min-width:140px; accent-color:#3b9cff; }
    .dynamic-comic-time { color:#9aa6b2; font-variant-numeric:tabular-nums; font-size:12px; min-width:124px; }
    .dynamic-comic-status { min-height:20px; margin-top:9px; color:#84c7f5; font-size:12px; }
    .dynamic-comic-legend { display:flex; gap:5px; flex-wrap:wrap; margin-top:8px; }
    .dynamic-comic-legend span { border:1px solid #34404c; border-radius:20px; padding:2px 7px; font-size:11px; color:#9bb8ce; }
  `;
  document.head.appendChild(style);
}

function dynamicComicEval(points, time) {
  if (!Array.isArray(points) || !points.length) return 0;
  if (time <= points[0][0]) return Number(points[0][1]);
  for (let i = 1; i < points.length; i++) {
    const a = points[i - 1], b = points[i];
    if (time <= b[0]) {
      const span = Number(b[0]) - Number(a[0]);
      return span > 0 ? Number(a[1]) + (Number(b[1]) - Number(a[1])) * (time - Number(a[0])) / span : Number(b[1]);
    }
  }
  return Number(points[points.length - 1][1]);
}

function dynamicComicClock(seconds) {
  const t = Math.max(0, Number(seconds) || 0), m = Math.floor(t / 60), s = t - m * 60;
  return `${String(m).padStart(2, "0")}:${s.toFixed(1).padStart(4, "0")}`;
}

function openDynamicComic(ep, plan) {
  if (!plan || !Array.isArray(plan.shots) || !plan.shots.length) { toast("还没有动态漫画时间线，请先生成分镜。", "error"); return; }
  if (plan.has_layers === false) {
    toast("当前没有分层素材：会先用主图做动态预览；点「自动拆层」后可获得 5 层视差。", "info");
  }
  dynamicComicStyle();
  $$(".dynamic-comic-layer").forEach((node) => node.remove());
  const W = Number(plan.width) || 540, H = Number(plan.height) || 960;
  const canvas = h("canvas", { width: W, height: H, "aria-label": "动态漫画画面" });
  const ctx = canvas.getContext("2d", { alpha: false });
  const subtitleEl = h("div", { class: "dynamic-comic-subtitles", text: "" });
  const videoWrap = h("div", { class: "dynamic-comic-video" }, canvas, subtitleEl);
  const playBtn = h("button", { type: "button", class: "vsc-btn small comic-primary", text: "▶ 播放" });
  const replayBtn = h("button", { type: "button", class: "vsc-btn small secondary", text: "↻ 重播" });
  const slider = h("input", { type: "range", min: "0", max: String(plan.duration || 0), step: "0.01", value: "0", "aria-label": "动态漫画时间轴" });
  const timeLabel = h("span", { class: "dynamic-comic-time", text: "00:00.0 / " + dynamicComicClock(plan.duration) });
  const status = h("div", { class: "dynamic-comic-status", text: "正在准备动态漫画素材…" });
  const summary = plan.summary || {};
  const facts = h("div", { class: "dynamic-comic-facts" },
    h("span", {}, "镜头", h("strong", { text: String(plan.shots.length) })),
    h("span", {}, "有运动", h("strong", { text: `${summary.moving_shots ?? plan.shots.length} / ${plan.shots.length}` })),
    h("span", { title: "全通道动能：背景/人物/流雾/浮尘的缩放、位移、旋转曲线范围之和（含呼吸与旋转）" }, "最小动能", h("strong", { text: String(summary.min_energy ?? "—") })),
    h("span", {}, "帧率", h("strong", { text: `${plan.fps || 30} fps` })),
    h("span", {}, "合成", h("strong", { text: plan.has_layers ? "5 层视差" : "单图补间" })),
    h("span", {}, "转场", h("strong", { text: plan.transition && plan.transition.type === "crossfade" ? `${plan.transition.duration || 0.45}s 叠化` : "硬切" })),
    h("span", {}, "时长", h("strong", { text: `${Number(plan.duration || 0).toFixed(1)}s` })));
  const legend = h("div", { class: "dynamic-comic-legend" },
    ...["背景 · 缓推/横移", "人物 · 呼吸 + 视差", "流雾 · 横移", "浮尘 · 浮动", "转场 · 叠化"].map((x) => h("span", { text: x })));
  const musicLine = h("p", { class: "side-hint", style: "margin:0 0 7px" },
    "配乐：", h("b", { text: (plan.music && plan.music.title) || "雾钟夜想 · 原创合成氛围配乐" }), "（重新生成 MP4 时会与配音、环境音效混合）。");
  const renderBtn = h("button", { type: "button", class: "vsc-btn small secondary", text: ep.dynamic_video && ep.dynamic_video.path ? "重新生成动态漫画 MP4" : "生成动态漫画 MP4" });
  const fastRenderBtn = h("button", { type: "button", class: "vsc-btn small secondary", text: "极速生成 360×640@24", title: "10× 快的快速出片档：360×640、24fps、配音/音乐/音效相同，H.264/AAC" });
  const renderHint = h("span", { class: "side-hint", text: "标准 540×960@30；极速 360×640@24（约 10× 快）。均为 H.264/AAC，并混合配音、BGM 与音效。" });
  const renderOutput = h("div", { class: "dynamic-comic-render-output" });
  const side = h("div", { class: "dynamic-comic-side" },
    h("p", {}, "这是 Spinning Mist 自己在 Canvas 上逐帧合成的动态漫画：", h("b", { text: "缓入缓出的推拉摇移、人物呼吸与前景视差、流雾/浮尘多层移动、镜头间叠化转场" }), "，并自动对齐配音与字幕。修改分镜或重新选区后，再次播放即可看到新的运动。"),
    facts, legend, musicLine,
    h("div", { class: "dynamic-comic-controls" }, playBtn, replayBtn, slider, timeLabel),
    h("div", { class: "dynamic-comic-controls", style: "margin-top:10px" }, renderBtn, fastRenderBtn, renderHint),
    renderOutput,
    status,
    h("p", { class: "side-hint", text: "操作：空格播放/暂停 · Esc 关闭 · 拖动时间条定点查看。此播放完全在本机运行，不依赖剪映。" }));
  const closeBtn = h("button", { type: "button", class: "icon-btn dynamic-comic-close", title: "关闭动态漫画", text: "×" });
  const panel = h("div", { class: "dynamic-comic-panel", role: "dialog", "aria-modal": "true", "aria-label": "动态漫画" },
    h("div", { class: "dynamic-comic-head" },
      h("div", {}, h("div", { class: "dynamic-comic-kicker", text: "SPINNING MIST · DYNAMIC COMIC" }), h("h3", { text: `动态漫画 · ${plan.title || ep.title || "当前剧集"}` })),
      closeBtn),
    h("div", { class: "dynamic-comic-body" }, videoWrap, side));
  const layer = h("div", { class: "dynamic-comic-layer", tabIndex: -1 }, panel);
  document.body.appendChild(layer);

  let raf = 0, playing = false, destroyed = false, lastTs = 0, time = 0, currentSubtitle = "";
  const images = new Map();
  const audio = plan.audio ? new Audio(galleryMediaUrl(plan.audio)) : null;
  if (audio) { audio.preload = "auto"; audio.load(); }
  const imageFor = (path) => path ? images.get(path) || null : null;
  function loadImage(path) {
    if (!path || images.has(path)) return Promise.resolve(images.get(path) || null);
    return new Promise((resolve) => {
      const image = new Image();
      image.onload = () => { images.set(path, image); resolve(image); };
      image.onerror = () => resolve(null);
      image.src = galleryMediaUrl(path);
    });
  }
  function updateSubtitle(text) {
    if (text === currentSubtitle) return;
    currentSubtitle = text; subtitleEl.textContent = text;
  }
  function subtitleAt(t) {
    const s = (plan.subtitles || []).find((item) => t >= Number(item.start) && t < Number(item.end));
    return s ? String(s.text || "") : "";
  }
  function drawLayer(target, name, image, shot, local) {
    if (!image) return;
    const motion = shot.motion && shot.motion[name]; if (!motion) return;
    const scale = Math.max(0.01, dynamicComicEval(motion.scale, local));
    const x = dynamicComicEval(motion.x, local), y = dynamicComicEval(motion.y, local);
    const rotation = dynamicComicEval(motion.rotation || [], local) * Math.PI / 180;
    const alpha = Math.max(0, Math.min(1, dynamicComicEval(motion.alpha, local)));
    if (alpha <= 0.002) return;
    target.save(); target.globalAlpha = alpha;
    target.translate(W / 2 + x * W, H / 2 + y * H); target.rotate(rotation); target.scale(scale, scale);
    target.drawImage(image, -W / 2, -H / 2, W, H);
    target.restore();
  }
  const transition = plan.transition && plan.transition.type === "crossfade" ? plan.transition : null;
  const transitionDuration = transition ? Math.max(0, Number(transition.duration) || 0) : 0;
  const offscreen = document.createElement("canvas"); offscreen.width = W; offscreen.height = H;
  const offscreenCtx = offscreen.getContext("2d", { alpha: false });
  function drawShotLayers(target, shot, local) {
    const atm = plan.atmosphere || {};
    const sources = { background: imageFor(shot.plate), actors: imageFor(shot.actors), mist: imageFor(atm.mist), dust: imageFor(atm.dust), vignette: imageFor(atm.vignette) };
    for (const name of (plan.layer_order || ["background", "actors", "mist", "dust", "vignette"])) {
      if (Object.prototype.hasOwnProperty.call(sources, name)) drawLayer(target, name, sources[name], shot, local);
    }
  }
  function draw(t) {
    const tt = Math.max(0, Math.min(Number(plan.duration) || 0, t));
    let shot = plan.shots[plan.shots.length - 1];
    for (const s of plan.shots) { if (tt >= Number(s.start) && tt < Number(s.end)) { shot = s; break; } }
    const local = Math.max(0, Math.min(Number(shot.duration) || 0, tt - Number(shot.start)));
    ctx.setTransform(1, 0, 0, 1, 0, 0); ctx.globalAlpha = 1; ctx.fillStyle = "#000"; ctx.fillRect(0, 0, W, H);
    if (transition && transitionDuration > 0 && local < transitionDuration) {
      const w = local / transitionDuration;
      const eased = w * w * (3 - 2 * w);
      const shotIndex = plan.shots.indexOf(shot);
      if (shotIndex > 0) {
        const previous = plan.shots[shotIndex - 1];
        offscreenCtx.setTransform(1, 0, 0, 1, 0, 0); offscreenCtx.globalAlpha = 1; offscreenCtx.fillStyle = "#000"; offscreenCtx.fillRect(0, 0, W, H);
        drawShotLayers(offscreenCtx, previous, Number(previous.duration));
        drawShotLayers(ctx, shot, local);
        ctx.save(); ctx.setTransform(1, 0, 0, 1, 0, 0); ctx.globalAlpha = 1 - eased; ctx.drawImage(offscreen, 0, 0); ctx.restore();
      } else {
        drawShotLayers(ctx, shot, local);
        ctx.save(); ctx.globalAlpha = 1 - eased; ctx.fillStyle = "#000"; ctx.fillRect(0, 0, W, H); ctx.restore();
      }
    } else {
      drawShotLayers(ctx, shot, local);
    }
    updateSubtitle(subtitleAt(tt));
  }
  function syncUi() {
    slider.value = String(time);
    timeLabel.textContent = `${dynamicComicClock(time)} / ${dynamicComicClock(plan.duration)}`;
  }
  function pauseAndState() {
    playing = false; cancelAnimationFrame(raf); raf = 0;
    if (audio) audio.pause();
    playBtn.textContent = time >= (plan.duration - 0.05) ? "▶ 重播" : "▶ 播放";
  }
  function tick(now) {
    if (!playing || destroyed) return;
    if (!lastTs) lastTs = now;
    const dt = Math.min(0.12, (now - lastTs) / 1000); lastTs = now;
    if (audio && !audio.paused && !audio.ended) time = Math.max(0, Math.min(plan.duration, audio.currentTime));
    else time = Math.min(plan.duration, time + dt);
    draw(time); syncUi();
    if (time >= plan.duration - 0.01) { time = plan.duration; draw(time); syncUi(); pauseAndState(); status.textContent = "播放完成 · 这是 Spinning Mist 内置动态漫画引擎的合成结果。"; return; }
    raf = requestAnimationFrame(tick);
  }
  function play() {
    if (destroyed) return;
    if (time >= plan.duration - 0.03) time = 0;
    playing = true; lastTs = 0; playBtn.textContent = "⏸ 暂停"; status.textContent = "正在实时合成动态漫画…";
    if (audio) { try { audio.currentTime = time; } catch (err) { /* ignore */ } audio.play().catch(() => {}); }
    raf = requestAnimationFrame(tick);
  }
  function toggle() { if (playing) { pauseAndState(); status.textContent = "已暂停 · 拖动时间条可定点查看。"; } else play(); }
  function close() {
    if (destroyed) return; destroyed = true; playing = false; cancelAnimationFrame(raf);
    if (audio) { audio.pause(); audio.removeAttribute("src"); audio.load(); }
    window.removeEventListener("keydown", onKey, true); layer.remove();
  }
  function showRenderedVideo(result) {
    if (!result || !result.path) return;
    const url = galleryMediaUrl(result.path);
    renderOutput.replaceChildren(
      h("div", { class: "side-hint", text: `动态漫画 MP4 · ${result.width}×${result.height} · ${result.fps}fps · ${result.frames} 帧 · ${(Number(result.bytes) / 1048576).toFixed(2)} MB` }),
      h("video", { src: url, controls: "", preload: "metadata", style: "display:block;width:100%;max-width:360px;margin-top:6px;border-radius:4px;background:#000" }),
      h("a", { href: url, download: "dynamic-comic.mp4", class: "side-hint", style: "display:inline-block;margin-top:4px;color:#7cc4ff", text: "下载 MP4" }));
  }
  async function renderMp4(profile = {}) {
    if (renderBtn.disabled || fastRenderBtn.disabled) return;
    const width = Number(profile.width) || 540, height = Number(profile.height) || 960, fps = Number(profile.fps) || 30;
    const fast = width !== 540 || height !== 960 || fps !== 30;
    const activeBtn = fast ? fastRenderBtn : renderBtn;
    if (playing) pauseAndState();
    renderBtn.disabled = true; fastRenderBtn.disabled = true;
    activeBtn.textContent = fast ? "正在极速生成…" : "正在生成动态漫画…";
    renderHint.textContent = fast ? "Spinning Mist 正在合成 360×640@24 极速档…" : "Spinning Mist 正在逐帧合成画面并封装配音…";
    status.textContent = `正在生成 ${width}×${height}@${fps}fps H.264/AAC MP4，请勿关闭此窗口。`;
    const renderStarted = Date.now();
    const timer = setInterval(() => { renderHint.textContent = `正在生成 ${width}×${height}@${fps}… 已用时 ${Math.round((Date.now() - renderStarted) / 1000)} 秒`; }, 1000);
    try {
      const res = await api(`/api/projects/${encodeURIComponent(IDE.pid)}/comic/dynamic/render`, { method: "POST", body: { episode_id: ep.id, width, height, fps } });
      if (IDE.comic && IDE.comic.data) IDE.comic.data.episode = res.episode;
      ep.dynamic_video = res.result;
      showRenderedVideo(res.result);
      renderHint.textContent = res.result.cached ? "已复用缓存的 MP4；画面、配音或分镜变化后会自动重新生成。" : `已生成 · ${res.result.seconds} 秒 · 可直接播放/下载。`;
      status.textContent = `动态漫画 MP4 已生成（${res.result.width}×${res.result.height}@${res.result.fps}fps）。`;
      toast(`动态漫画已生成：${res.result.width}×${res.result.height}@${res.result.fps} · ${res.result.frames} 帧`, "success");
    } catch (err) {
      renderHint.textContent = "生成失败：" + err.message;
      toast("动态漫画生成失败：" + err.message, "error");
    } finally {
      clearInterval(timer);
      renderBtn.disabled = false; fastRenderBtn.disabled = false;
      renderBtn.textContent = "重新生成动态漫画 MP4"; fastRenderBtn.textContent = "极速生成 360×640@24";
    }
  }
  function onKey(e) {
    if (e.key === "Escape") { e.preventDefault(); close(); }
    else if (e.key === " " && !(e.target && e.target.closest && e.target.closest("input"))) { e.preventDefault(); toggle(); }
  }
  playBtn.addEventListener("click", toggle);
  replayBtn.addEventListener("click", () => { time = 0; draw(0); syncUi(); if (playing) { if (audio) { try { audio.currentTime = 0; } catch (err) {} } lastTs = 0; } else play(); });
  slider.addEventListener("input", () => { time = Math.max(0, Math.min(plan.duration, Number(slider.value) || 0)); if (audio) { try { audio.currentTime = time; } catch (err) { /* ignore */ } } draw(time); syncUi(); });
  closeBtn.addEventListener("click", close);
  renderBtn.addEventListener("click", () => renderMp4({}));
  fastRenderBtn.addEventListener("click", () => renderMp4({ width: 360, height: 640, fps: 24 }));
  layer.addEventListener("click", (e) => { if (e.target === layer) close(); });
  window.addEventListener("keydown", onKey, true);
  if (ep.dynamic_video && ep.dynamic_video.path) showRenderedVideo(ep.dynamic_video);
  // Start on a visible in-between frame instead of the black fade-in frame at t=0.
  time = Math.min(0.75, Number(plan.duration) || 0);
  draw(time); syncUi();
  const paths = [...new Set([...plan.shots.flatMap((s) => [s.plate, s.actors]), ...Object.values(plan.atmosphere || {})].filter(Boolean))];
  Promise.all(paths.map(loadImage)).then(() => {
    if (destroyed) return;
    const missing = paths.filter((p) => !images.has(p)).length;
    draw(time); syncUi();
    status.textContent = missing ? `已加载动态漫画 · ${missing} 个素材未找到（${plan.has_layers ? "请检查拆层文件" : "当前为单图层预览"}）` : `动态漫画已就绪 · ${plan.has_layers ? "5 层视差 + 配音字幕同步" : "单图层运动预览 + 配音字幕同步"}`;
    layer.focus();
  });
}
