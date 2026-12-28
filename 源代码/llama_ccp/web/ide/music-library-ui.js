/* Spinning Mist 音乐库：项目级音频导入、试听、设为 BGM。 */
function musicLibraryStyle() {
  if (dynamicComicStyle) dynamicComicStyle();
  if ($("#music-library-style")) return;
  const style = document.createElement("style"); style.id = "music-library-style";
  style.textContent = `
    .music-library-panel { width:min(900px,96vw); }
    .music-library-intro { color:#aeb8c4; font-size:12px; line-height:1.7; margin:0 0 12px; }
    .music-import-box { border:1px dashed #405365; border-radius:6px; padding:11px 13px; margin-bottom:12px; background:#1b222a; display:flex; align-items:center; gap:12px; flex-wrap:wrap; }
    .music-import-box.dragover { border-color:#5eb7ff; background:#1c2b39; }
    .music-import-box .vsc-btn { white-space:nowrap; }
    .music-import-note { color:#8e9dab; font-size:12px; flex:1; min-width:200px; line-height:1.5; }
    .music-track { border:1px solid #303942; border-radius:6px; background:#1c2127; padding:10px 12px; margin:8px 0; }
    .music-track.current { border-color:#3c9bea; box-shadow:0 0 0 1px rgba(60,155,234,.25) inset; }
    .music-track-head { display:flex; align-items:center; gap:10px; flex-wrap:wrap; }
    .music-track-title { min-width:180px; flex:1; color:#e7edf4; font-size:13px; }
    .music-track-title small { display:block; color:#92a0ad; font-size:11px; margin-top:3px; }
    .music-track-actions { display:flex; gap:6px; align-items:center; flex-wrap:wrap; }
    .music-current-chip { color:#8dd1ff; border:1px solid #376a92; border-radius:20px; padding:2px 8px; font-size:11px; }
    .music-track audio { display:block; width:100%; height:32px; margin-top:8px; }
    .music-status { min-height:22px; color:#86c8f4; font-size:12px; margin:8px 0 3px; }
    .music-empty { padding:18px; color:#90a0ae; border:1px dashed #39434d; border-radius:6px; text-align:center; }
    .music-library-foot { display:flex; justify-content:space-between; gap:10px; margin-top:12px; color:#8796a5; font-size:11px; flex-wrap:wrap; }
  `;
  document.head.appendChild(style);
}

function musicLibraryFmtDuration(seconds) {
  const s = Math.max(0, Number(seconds) || 0);
  if (!s) return "未知时长";
  const m = Math.floor(s / 60), r = Math.round(s - m * 60);
  return `${m}:${String(r).padStart(2, "0")}`;
}

function musicLibraryFmtBytes(bytes) {
  const n = Number(bytes) || 0;
  return n >= 1048576 ? `${(n / 1048576).toFixed(1)} MB` : `${Math.max(1, Math.round(n / 1024))} KB`;
}

function openMusicLibrary(ep) {
  if (!IDE.pid) { toast("请先打开项目", "error"); return; }
  musicLibraryStyle();
  $$(".music-library-layer").forEach((node) => node.remove());
  // Only one heavy modal is useful at a time; do not close anything else owned by the user.
  $$(".dynamic-comic-layer").forEach((node) => node.remove());
  let currentEpisode = ep, tracks = [], selectedId = String((ep && ep.music && ep.music.track_id) || "");
  let busy = false, destroyed = false, maxFileBytes = 80 * 1024 * 1024;
  const status = h("div", { class: "music-status", text: "正在读取音乐库…" });
  const list = h("div", { class: "music-library-list" });
  const input = h("input", { type: "file", accept: ".mp3,.wav,.m4a,.aac,.flac,.ogg,.opus,audio/*", multiple: "", style: "display:none" });
  const importBtn = h("button", { type: "button", class: "vsc-btn small comic-primary", text: "导入外部音频" });
  const importNote = h("div", { class: "music-import-note", text: "支持 MP3 / WAV / M4A / AAC / FLAC / OGG / OPUS；可多选，也可把音频拖到这里。导入后会留在当前项目的 music_library 里。" });
  const dropBox = h("div", { class: "music-import-box" }, importBtn, importNote, input);
  const closeBtn = h("button", { type: "button", class: "icon-btn dynamic-comic-close", title: "关闭音乐库", text: "×" });
  const panel = h("div", { class: "dynamic-comic-panel music-library-panel", role: "dialog", "aria-modal": "true", "aria-label": "音乐库" },
    h("div", { class: "dynamic-comic-head" },
      h("div", {}, h("div", { class: "dynamic-comic-kicker", text: "SPINNING MIST · MUSIC LIBRARY" }), h("h3", { text: `音乐库 · ${(currentEpisode && currentEpisode.title) || "当前剧集"}` })),
      closeBtn),
    h("p", { class: "music-library-intro" }, "每首歌都可以在软件里试听、设为当前剧集 BGM 或删除。选中之后重新生成动态漫画，Spinning Mist 会把音乐、配音和环境音效一起混合进 MP4；剪映导出也会使用同一首配乐。"),
    dropBox, status, list,
    h("div", { class: "music-library-foot" },
      h("span", { text: "配乐和音效是动态漫画制作管线的一部分。" }),
      h("span", { text: "文件保存于项目内的 comic/music_library" })));
  const layer = h("div", { class: "dynamic-comic-layer music-library-layer", tabIndex: -1 }, panel);
  document.body.appendChild(layer);

  function close() {
    if (destroyed) return; destroyed = true;
    window.removeEventListener("keydown", onKey, true);
    layer.querySelectorAll("audio").forEach((audio) => { try { audio.pause(); } catch (err) {} });
    layer.remove();
  }
  function onKey(e) { if (e.key === "Escape") { e.preventDefault(); close(); } }
  async function refresh() {
    const data = await api(`/api/projects/${encodeURIComponent(IDE.pid)}/music`);
    tracks = data.tracks || [];
    maxFileBytes = Number(data.max_file_bytes) || maxFileBytes;
    if (IDE.comic && IDE.comic.data && IDE.comic.data.episode) currentEpisode = IDE.comic.data.episode;
    selectedId = String((currentEpisode && currentEpisode.music && currentEpisode.music.track_id) || "");
    renderList();
  }
  function selectTrack(trackId) {
    return setBgm(trackId);
  }
  async function setBgm(trackId) {
    if (busy) return;
    busy = true; status.textContent = trackId ? "正在设置 BGM 并准备音乐时间线…" : "正在切回内置原创配乐…"; renderList();
    try {
      const res = await api(`/api/projects/${encodeURIComponent(IDE.pid)}/music/select`, { method: "POST", body: { episode_id: currentEpisode.id, track_id: trackId } });
      currentEpisode = res.episode; selectedId = trackId;
      if (IDE.comic && IDE.comic.data) IDE.comic.data.episode = res.episode;
      if (typeof ensureComic === "function") {
        await ensureComic(true);
        if (IDE.comic && IDE.comic.data && IDE.comic.data.episode) currentEpisode = IDE.comic.data.episode;
      }
      await refresh();
      status.textContent = trackId ? "已设为当前剧集 BGM。重新生成动态漫画 MP4 后，音乐会和画面、配音、环境音效合成在一起。" : "已切回内置原创配乐。重新生成动态漫画 MP4 即可使用。";
      toast(trackId ? "已设为 BGM；重新生成动态漫画即可合成音乐与视频" : "已切回内置原创配乐", "success");
    } catch (err) { status.textContent = "设置失败：" + err.message; toast("BGM 设置失败：" + err.message, "error"); }
    finally { busy = false; renderList(); }
  }
  async function deleteTrack(track) {
    if (busy) return;
    if (!window.confirm(`从音乐库删除《${track.title || track.original_name || track.id}》？\n如果它正被剧集使用，会同时取消该剧集的 BGM 选择。`)) return;
    busy = true; status.textContent = "正在删除音乐…"; renderList();
    try {
      const res = await api(`/api/projects/${encodeURIComponent(IDE.pid)}/music/delete`, { method: "POST", body: { track_id: track.id } });
      await refresh();
      if (IDE.comic && typeof ensureComic === "function") { await ensureComic(true); if (IDE.comic.data) currentEpisode = IDE.comic.data.episode || currentEpisode; }
      selectedId = String((currentEpisode && currentEpisode.music && currentEpisode.music.track_id) || "");
      status.textContent = (res.cleared_episodes || []).length ? "已删除音乐并清空相关剧集的 BGM 选择。" : "已从音乐库删除。";
      toast("音乐已删除", "success");
    } catch (err) { status.textContent = "删除失败：" + err.message; toast("删除音乐失败：" + err.message, "error"); }
    finally { busy = false; renderList(); }
  }
  function renderList() {
    const defaultSelected = !selectedId;
    const rows = [];
    const defaultActions = defaultSelected
      ? h("span", { class: "music-current-chip", text: "当前 BGM" })
      : h("button", { type: "button", class: "vsc-btn small secondary", text: "使用内置配乐", onclick: () => setBgm("") });
    rows.push(h("div", { class: "music-track" + (defaultSelected ? " current" : "") },
      h("div", { class: "music-track-head" },
        h("div", { class: "music-track-title" }, h("b", { text: "雾钟夜想 · 原创合成氛围配乐" }), h("small", { text: "Spinning Mist 内置 · 自动随镜头时长生成" })),
        h("div", { class: "music-track-actions" }, defaultActions))));
    if (!tracks.length) rows.push(h("div", { class: "music-empty", text: "音乐库还是空的。点击上面「导入外部音频」，或把 MP3/WAV 拖进来。" }));
    for (const track of tracks) {
      const current = track.id === selectedId;
      const audio = h("audio", { controls: "", preload: "metadata", src: galleryMediaUrl(track.path) });
      rows.push(h("div", { class: "music-track" + (current ? " current" : "") },
        h("div", { class: "music-track-head" },
          h("div", { class: "music-track-title" }, h("b", { text: track.title || track.original_name || "未命名音乐" }),
            h("small", { text: `${track.original_name || ""}${track.artist ? " · " + track.artist : ""} · ${musicLibraryFmtDuration(track.duration)} · ${musicLibraryFmtBytes(track.bytes)}` })),
          h("div", { class: "music-track-actions" },
            current ? h("span", { class: "music-current-chip", text: "当前 BGM" })
              : h("button", { type: "button", class: "vsc-btn small secondary", disabled: busy, text: "设为剧集 BGM", onclick: () => selectTrack(track.id) }),
            h("button", { type: "button", class: "vsc-btn small", disabled: busy, text: "删除", onclick: () => deleteTrack(track) }))),
        audio));
    }
    list.replaceChildren(...rows);
  }
  async function importFiles(fileList) {
    if (busy) return;
    const files = Array.from(fileList || []);
    if (!files.length) return;
    const allowed = /\.(mp3|wav|m4a|aac|flac|ogg|opus)$/i;
    const rejected = [];
    const valid = files.filter((file) => {
      if (!allowed.test(file.name)) { rejected.push(file.name); return false; }
      return true;
    });
    if (!valid.length) { status.textContent = rejected.length ? `不支持的文件：${rejected.join("、")}` : "没有选择文件。"; return; }
    busy = true; input.value = "";
    let done = 0;
    try {
      for (const file of valid) {
        if (file.size > maxFileBytes) { status.textContent = `跳过（超过 ${Math.round(maxFileBytes / 1048576)} MB）：${file.name}`; continue; }
        status.textContent = `正在读取 ${file.name}…（${done + 1}/${valid.length}）`;
        const dataB64 = await readFileAsBase64(file);
        status.textContent = `正在导入 ${file.name}…（${done + 1}/${valid.length}）`;
        await api(`/api/projects/${encodeURIComponent(IDE.pid)}/music/import`, { method: "POST", body: { files: [{ name: file.name, data_b64: dataB64 }] } });
        done++;
        await refresh();
      }
      status.textContent = done ? `已导入 ${done} 个音频${rejected.length ? `（跳过 ${rejected.length} 个）` : ""}。` : "没有导入音频。";
      if (done) toast(`已导入 ${done} 个音频到音乐库`, "success");
    } catch (err) { status.textContent = "导入失败：" + err.message; toast("导入音频失败：" + err.message, "error"); }
    finally { busy = false; renderList(); }
  }
  importBtn.addEventListener("click", () => input.click());
  input.addEventListener("change", () => importFiles(input.files));
  dropBox.addEventListener("dragover", (e) => { e.preventDefault(); dropBox.classList.add("dragover"); });
  dropBox.addEventListener("dragleave", () => dropBox.classList.remove("dragover"));
  dropBox.addEventListener("drop", (e) => { e.preventDefault(); dropBox.classList.remove("dragover"); importFiles(e.dataTransfer && e.dataTransfer.files); });
  closeBtn.addEventListener("click", close);
  layer.addEventListener("click", (e) => { if (e.target === layer) close(); });
  window.addEventListener("keydown", onKey, true);
  status.textContent = "正在读取音乐库…";
  refresh().then(() => { if (!busy) status.textContent = tracks.length ? `音乐库 · ${tracks.length} 首外部音频` : "音乐库还是空的，可以导入一首 BGM。"; })
    .catch((err) => { status.textContent = "读取失败：" + err.message; });
  renderList();
}
