/* Spinning Mist high-fidelity Live2D Cubism player (same-origin iframe). */
(function () {
  "use strict";
  const qs = new URLSearchParams(location.search);
  const pid = qs.get("pid") || "";
  const wanted = qs.get("name") || "";
  const host = document.getElementById("host");
  const state = { app: null, model: null, follow: true, talkTimer: 0, ready: false };
  // Same-origin diagnostics for the surrounding studio and automated verification.
  window.__smHdPlayer = state;

  function notice(text) {
    host.dataset.state = "error";
    host.textContent = String(text || "模型加载失败");
    try { window.parent.postMessage({ source: "spinning-mist-hd", type: "status", state: "error", message: String(text || "") }, location.origin); } catch (_err) { /* ignore */ }
  }

  function fitModel() {
    if (!state.app || !state.model) return;
    const w = state.app.renderer.width;
    const h = state.app.renderer.height;
    const inner = state.model.internalModel;
    const ow = Number(inner.originalWidth) || 1000;
    const oh = Number(inner.originalHeight) || 1000;
    const scale = Math.min(w / ow, h / oh) * 0.985;
    state.model.scale.set(scale);
    state.model.x = (w - ow * scale) / 2;
    state.model.y = (h - oh * scale) / 2;
  }

  function resize() {
    if (!state.app) return;
    const w = Math.max(280, host.clientWidth || window.innerWidth);
    const h = Math.max(280, host.clientHeight || window.innerHeight);
    state.app.renderer.resize(w, h);
    fitModel();
  }

  const motions = {
    Smile: "Smile", Angry: "Angry", Sad: "Sad", Surprise: "Surprise", Shy: "Shy",
    Smirk: "Smirk", Blink: "Blink", Talk: "Talk", Idle: "Idle", Look: "Look",
    Head_yaw: "Head_yaw", Head_pitch: "Head_pitch", Head_roll: "Head_roll",
    Head_shake: "Head_shake", Body_bow: "Body_bow", Body_sway: "Body_sway",
    Sweep: "Sweep", Cheek: "Cheek", Brows: "Brows", Brow_form: "Brow_form",
  };

  function stopTalk() {
    if (state.talkTimer) { clearInterval(state.talkTimer); state.talkTimer = 0; }
  }

  function stopAllMotions() {
    if (!state.model) return;
    const manager = state.model.internalModel && state.model.internalModel.motionManager;
    if (manager && typeof manager.stopAllMotions === "function") manager.stopAllMotions();
  }

  function playMotion(name) {
    if (!state.model || !motions[name]) return false;
    stopTalk();
    if (name === "Idle") {
      stopAllMotions();
      state.model.motion("Idle", 0, 1);
    } else if (name === "Talk") {
      // The generated Talk clip is short; replay while the user wants the mouth moving.
      state.model.motion("Talk");
      state.talkTimer = setInterval(() => { if (state.model) state.model.motion("Talk"); }, 760);
    } else {
      state.model.motion(name);
    }
    return true;
  }

  window.addEventListener("message", (event) => {
    if (event.origin !== location.origin || !event.data || event.data.source !== "spinning-mist-hd-parent") return;
    const data = event.data;
    if (!state.ready || !state.model) return;
    if (data.action === "motion") playMotion(String(data.name || ""));
    else if (data.action === "follow") { state.follow = Boolean(data.value); if (!state.follow) state.model.internalModel.coreModel.setParameterValueById("ParamAngleX", 0); }
    else if (data.action === "talk") {
      if (data.value) { stopTalk(); state.model.motion("Talk"); state.talkTimer = setInterval(() => { if (state.model) state.model.motion("Talk"); }, 760); }
      else stopTalk();
    } else if (data.action === "reset") {
      stopTalk();
      stopAllMotions();
      const core = state.model.internalModel.coreModel;
      for (const key of ["ParamAngleX", "ParamAngleY", "ParamAngleZ", "ParamEyeLOpen", "ParamEyeROpen", "ParamMouthOpenY", "ParamBodyAngleX", "ParamEyeBallX", "ParamEyeBallY"]) core.setParameterValueById(key, key.includes("Open") ? 1 : 0);
      state.model.motion("Idle", 0, 1);
    }
  });

  window.addEventListener("pointermove", (event) => {
    if (!state.ready || !state.follow || !state.model) return;
    const core = state.model.internalModel.coreModel;
    const x = Math.max(-1, Math.min(1, (event.clientX / Math.max(1, window.innerWidth)) * 2 - 1));
    const y = Math.max(-1, Math.min(1, (event.clientY / Math.max(1, window.innerHeight)) * 2 - 1));
    core.setParameterValueById("ParamAngleX", x * 24);
    core.setParameterValueById("ParamAngleY", -y * 18);
    core.setParameterValueById("ParamEyeBallX", x);
    core.setParameterValueById("ParamEyeBallY", -y);
  });
  window.addEventListener("resize", resize);

  (async () => {
    try {
      const api = `/api/projects/${encodeURIComponent(pid)}/live2d-hd?name=${encodeURIComponent(wanted)}`;
      const response = await fetch(api, { cache: "no-store" });
      const payload = await response.json();
      if (!response.ok || !payload || !payload.models || !payload.models.length) throw new Error((payload && payload.error) || "该项目尚未安装高保真 Cubism 模型");
      const item = payload.models.find((m) => m.name === wanted) || payload.models[0];
      if (!window.PIXI || !PIXI.live2d) throw new Error("Cubism Web 运行时未加载");
      state.app = new PIXI.Application({ width: Math.max(280, host.clientWidth || 600), height: Math.max(280, host.clientHeight || 560), transparent: true, backgroundAlpha: 0, antialias: true, preserveDrawingBuffer: true });
      host.replaceChildren(state.app.view);
      state.app.view.style.display = "block";
      state.app.view.style.width = "100%";
      state.app.view.style.height = "100%";
      state.model = await PIXI.live2d.Live2DModel.from(item.model_url, { autoInteract: false });
      state.app.stage.addChild(state.model);
      state.ready = true;
      fitModel();
      resize();
      // Let the player report exact capabilities to the surrounding studio.
      try { window.parent.postMessage({ source: "spinning-mist-hd", type: "status", state: "ready", name: item.name, parts: item.part_count, parameters: item.parameter_count, motion_groups: item.motion_groups }, location.origin); } catch (_err) { /* ignore */ }
      // The runtime starts the baked Idle motion automatically at its idle priority.
    } catch (err) {
      notice(err && err.message ? err.message : err);
    }
  })();
})();
