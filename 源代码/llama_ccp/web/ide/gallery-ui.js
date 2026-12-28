/* 图库：分镜图片时间轴、候选主图选择、角色 TTS 配音与合成。 */
function galleryMediaUrl(relative) {
  return `/api/projects/${encodeURIComponent(IDE.pid)}/comic/media?path=${encodeURIComponent(relative || "")}`;
}
function openGalleryWorkbench() {
  if (!IDE.pid) { toast("请先打开项目", "error"); return; }
  addSpecialTab("gallery", true); renderTabs(); renderActiveEditor(); ensureComic();
}
function galleryCandidates(entry) {
  const clean = (entry.clean_images || []).filter((x) => x && x.path);
  const raw = (entry.images || []).map((x) => typeof x === "string" ? { path: x } : x).filter((x) => x && x.path);
  return clean.length ? clean : raw;
}
function galleryVoiceRow(name, info, editable, voices, gallery, language = "zh") {
  const selected = gallery.voiceOverrides[name] || info.voice;
  const wantJa = language === "ja";
  const pool = voices.filter((v) => String(v.id).startsWith("ja-") === wantJa);
  const select = h("select", { class: "vsc-select gallery-voice-select", title: "选择 TTS 声线" }, ...(pool.length ? pool : voices).map((v) => h("option", { value: v.id, text: `${v.name} · ${v.gender} · ${v.style}` })));
  select.value = selected; if (!select.value) select.value = info.voice;
  select.addEventListener("change", () => { gallery.voiceOverrides[name] = select.value; });
  return h("div", { class: "gallery-voice-row" }, h("div", { class: "gallery-voice-name" }, h("b", { text: name }), h("small", { class: "side-hint", text: info.reason || "" })), select);
}
async function galleryPick(ep, shotId, index) {
  const g = IDE.gallery; if (g.dubbingBusy || g.selectBusy) return;
  g.selectBusy = true; g.error = "";
  try {
    const res = await api(`/api/projects/${encodeURIComponent(IDE.pid)}/comic/gallery/select`, { method: "POST", body: { episode_id: ep.id, shot_id: shotId, index } });
    IDE.comic.data.episode = res.episode; toast(`${shotId} 主图候选 ${index + 1} 已选中`, "success");
  } catch (err) { g.error = err.message; toast("选择主图失败：" + err.message, "error"); }
  g.selectBusy = false; renderActiveEditor();
}
async function galleryDub(ep) {
  const g = IDE.gallery, c = IDE.comic; if (g.dubbingBusy || g.layerBusy || g.jianyingBusy) return;
  g.dubbingBusy = true; g.error = ""; renderActiveEditor();
  try {
    const language = g.dubLanguage === "ja" ? "ja" : "zh";
    const res = await api(`/api/projects/${encodeURIComponent(IDE.pid)}/comic/dubbing`, { method: "POST", body: { episode_id: ep.id, include_narration: g.includeNarration, force: g.forceVoice, voices: g.voiceOverrides, language } });
    c.data.episode = res.episode;
    g.dubLanguage = res.dubbing.language === "ja" ? "ja" : "zh"; g.dubLanguageTouched = true;
    const warnings = Array.isArray(res.dubbing.warnings) ? res.dubbing.warnings : [];
    if (warnings.length) toast(`配音合成完成，但有 ${warnings.length} 条提醒：${warnings[0]}`, "info");
    else toast(`配音合成完成：${res.dubbing.lines.length} 句 · ${res.dubbing.total_duration} 秒 · ${res.dubbing.seconds} 秒生成`, "success");
    await ensureComic(true);
  } catch (err) { g.error = err.message; c.error = err.message; toast("角色配音失败：" + err.message, "error"); }
  g.dubbingBusy = false; renderActiveEditor();
}
async function gallerySplitLayers(ep) {
  const g = IDE.gallery, c = IDE.comic; if (g.layerBusy || g.jianyingBusy || g.dubbingBusy) return;
  g.layerBusy = true; g.error = ""; renderActiveEditor();
  try {
    const res = await api(`/api/projects/${encodeURIComponent(IDE.pid)}/comic/layers/split`, { method: "POST", body: { episode_id: ep.id } });
    c.data.episode = res.episode;
    toast(`自动拆层完成：${res.result.shots} 镜 · 新生成 ${res.result.generated} 镜 · ${res.result.seconds} 秒`, "success");
    await ensureComic(true);
  } catch (err) { g.error = err.message; c.error = err.message; toast("自动拆层失败：" + err.message, "error"); }
  g.layerBusy = false; renderActiveEditor();
}
async function galleryExportJianying(ep) {
  const g = IDE.gallery, c = IDE.comic; if (g.jianyingBusy || g.layerBusy) return;
  g.jianyingBusy = true; g.error = ""; renderActiveEditor();
  try {
    const res = await api(`/api/projects/${encodeURIComponent(IDE.pid)}/comic/jianying/export`, { method: "POST", body: { episode_id: ep.id, include_subtitles: true } });
    g.jianyingResult = res.result; c.data.episode = res.episode;
    toast(`剪映草稿已导出：${res.result.draft_name} · ${res.result.clip_count} 镜 · ${res.result.subtitle_count} 条字幕 · ${Number(res.result.layer_tracks) >= 5 ? "分层景深" : "自动成片"}`, "success");
    await ensureComic(true);
  } catch (err) { g.error = err.message; toast("导出剪映草稿失败：" + err.message, "error"); }
  g.jianyingBusy = false; renderActiveEditor();
}
function buildGalleryPane() {
  const pane = h("div", { class: "editor-pane active" }), wrap = h("div", { class: "special-pane gallery-pane" }), c = IDE.comic, g = IDE.gallery;
  const ep = c.data && c.data.episode, dubbing = (ep && ep.dubbing) || {};
  const shotCount = ((ep && ep.storyboard && ep.storyboard.shots) || []).length;
  const layerCount = Object.keys(((ep && ep.layers) || {}).shots || {}).length;
  const layerReady = shotCount > 0 && layerCount >= shotCount && !!((ep && ep.layers) || {}).atmosphere;
  wrap.appendChild(h("div", { class: "special-head" },
    h("div", {}, h("h2", { text: "图库 · 分镜时间轴与配音" }), h("p", { text: "生成的图片自动按分镜顺序入轨；每镜可选主图候选。支持中文/日本語配音：日语模式自动翻译台词并合成整段音轨。" })),
    h("div", { class: "gallery-head-actions" },
      shotCount ? h("button", { type: "button", class: "vsc-btn comic-primary", disabled: g.layerBusy || g.jianyingBusy || g.dubbingBusy, onclick: () => openDynamicComic(ep, c.data.dynamic_comic) }, icon("play"), "动态漫画") : null,
      shotCount ? h("button", { type: "button", class: "vsc-btn small secondary", disabled: g.dubbingBusy || g.layerBusy || g.jianyingBusy, onclick: () => openMusicLibrary(ep) }, icon("files"), "音乐库") : null,
      shotCount ? h("button", { type: "button", class: "vsc-btn small secondary", disabled: g.layerBusy || g.jianyingBusy || g.dubbingBusy, onclick: () => gallerySplitLayers(ep) }, icon("folder"), g.layerBusy ? "正在自动拆层…" : layerReady ? "重做自动拆层" : "自动拆层") : null,
      dubbing.mix ? h("button", { type: "button", class: "vsc-btn comic-primary", disabled: g.jianyingBusy || g.layerBusy || g.dubbingBusy, onclick: () => galleryExportJianying(ep) }, icon("export"), g.jianyingBusy ? (layerReady ? "正在导出…" : "自动拆层并导出中…") : layerReady ? "导出剪映草稿" : "自动拆层并导出剪映草稿") : null,
      h("button", { type: "button", class: "vsc-btn small secondary", onclick: () => { ensureComic(true); } }, icon("refresh"), "刷新"), h("button", { type: "button", class: "vsc-btn small secondary", onclick: openComicWorkbench }, icon("book"), "短剧工坊"))));
  if (g.error || c.error) wrap.appendChild(h("div", { class: "form-error comic-error", text: g.error || c.error }));
  if ((c.loading && !c.data) || !c.data) { wrap.appendChild(h("div", { class: "empty-note", text: "正在读取分镜与图片…" })); pane.appendChild(wrap); return pane; }
  if (!ep || !ep.storyboard) {
    wrap.appendChild(h("div", { class: "empty-note" }, h("p", { text: "还没有分镜。先在「短剧工坊」生成中间剧本和分镜，再回来这里。", style: "margin:0 0 10px" }), h("button", { type: "button", class: "vsc-btn", onclick: openComicWorkbench }, icon("edit"), "去生成分镜")));
    pane.appendChild(wrap); return pane;
  }
  const shots = ep.storyboard.shots || [], generated = ep.generated_images || {}, selections = (ep.gallery && ep.gallery.selections) || {};
  const haveImages = shots.filter((s) => galleryCandidates(generated[s.id] || {}).length).length;
  let cursor = 0; const timeline = [];
  for (const s of shots) { const dur = Number(s.duration) || 0; timeline.push({ shot: s, start: cursor, end: cursor + dur, duration: dur }); cursor += dur; }
  const total = cursor;
  wrap.appendChild(h("div", { class: "gallery-stats" },
    h("span", { class: "meta-chip", text: `${shots.length} 镜` }), h("span", { class: "meta-chip", text: `时间轴 ${total.toFixed(1)} 秒` }), h("span", { class: "meta-chip " + (haveImages === shots.length ? "gallery-ok" : ""), text: `已出图 ${haveImages}/${shots.length}` }), h("span", { class: "meta-chip " + (dubbing.mix ? "gallery-ok" : ""), text: dubbing.mix ? `已配音 ${dubbing.lines.length} 句` : "未配音" }), h("span", { class: "meta-chip " + (layerReady ? "gallery-ok" : ""), text: layerReady ? `已拆层 ${layerCount}/${shotCount}` : `未拆层 0/${shotCount}` })));
  if (g.jianyingResult) wrap.appendChild(h("div", { class: "gallery-export-result" }, h("b", { text: "剪映草稿已生成：" + g.jianyingResult.draft_name }),
    h("code", { text: g.jianyingResult.draft_dir }), h("span", { class: "side-hint", text: `${g.jianyingResult.clip_count} 镜 · ${Number(g.jianyingResult.layer_tracks) >= 5 ? "分层景深" : "自动单轨成片"} · ${g.jianyingResult.subtitle_count} 条字幕 · ${g.jianyingResult.duration} 秒 · 1080×1920 / 30fps` })));

  const pxPerSec = 30;
  const scroller = h("div", { class: "gallery-scroller" }), track = h("div", { class: "gallery-track", style: `width:${Math.max(720, total * pxPerSec)}px;min-width:100%` });
  const ruler = h("div", { class: "gallery-ruler" });
  for (let sec = 0; sec <= Math.ceil(total); sec += 5) ruler.appendChild(h("span", { class: "gallery-tick", style: `left:${sec * pxPerSec}px`, text: `${sec}s` }));
  track.appendChild(ruler);
  const clips = h("div", { class: "gallery-clips" });
  const selectedId = shots.some((s) => s.id === g.selectedShotId) ? g.selectedShotId : shots[0].id;
  let selectedInfo = timeline[0], selectedCandidates = [], selectedIndex = 0;
  for (const item of timeline) {
    const s = item.shot, cands = galleryCandidates(generated[s.id] || {}), index = Math.min(Math.max(0, Number(selections[s.id] || 0)), Math.max(0, cands.length - 1));
    if (s.id === selectedId) { selectedInfo = item; selectedCandidates = cands; selectedIndex = index; }
    const clip = h("button", { type: "button", class: "gallery-clip" + (s.id === selectedId ? " active" : "") + (cands.length ? "" : " gallery-clip-empty"), style: `width:${Math.max(64, item.duration * pxPerSec - 3)}px`, title: `${s.id} · ${item.duration}s · ${(s.action || "").slice(0, 70)}`,
      onclick: () => { g.scrollLeft = scroller.scrollLeft; g.selectedShotId = s.id; renderActiveEditor(); setTimeout(() => { const sc = $(".gallery-scroller"); if (sc) sc.scrollLeft = g.scrollLeft; }, 0); } },
      cands.length ? h("img", { src: galleryMediaUrl((cands[index] || cands[0]).path), alt: s.id, loading: "lazy", draggable: false }) : h("span", { class: "gallery-clip-wait", text: "待生图" }),
      h("span", { class: "gallery-clip-label" }, h("b", { text: s.id }), h("small", { text: `${Number(item.duration).toFixed(1)}s` })), s.dialogue ? h("span", { class: "gallery-clip-dialogue", text: "💬" }) : null);
    clips.appendChild(clip);
  }
  track.appendChild(clips); scroller.appendChild(track); wrap.appendChild(scroller); setTimeout(() => { scroller.scrollLeft = g.scrollLeft || 0; }, 0);

  const sel = timeline.find((x) => x.shot.id === selectedId) || selectedInfo, shot = sel.shot;
  const candidateEls = h("div", { class: "gallery-candidates" });
  if (selectedCandidates.length) {
    selectedCandidates.forEach((cand, index) => candidateEls.appendChild(h("button", { type: "button", class: "gallery-candidate" + (index === selectedIndex ? " active" : ""), title: `设为主图候选 ${index + 1}`,
      onclick: () => galleryPick(ep, shot.id, index) }, h("img", { src: galleryMediaUrl(cand.path), alt: `${shot.id} 候选${index + 1}`, loading: "lazy", draggable: false }), h("span", { text: index === selectedIndex ? "当前主图" : `候选 ${index + 1}` }))));
  } else candidateEls.appendChild(h("p", { class: "side-hint", text: "这个镜头还没有生成图片。可在「短剧工坊」的生图调度里补跑。" }));
  const detail = h("div", { class: "gallery-detail" },
    h("div", { class: "gallery-preview-wrap" }, selectedCandidates.length ? h("img", { class: "gallery-preview", src: galleryMediaUrl(selectedCandidates[selectedIndex].path), alt: shot.id }) : h("div", { class: "gallery-preview gallery-preview-empty", text: "尚未生图" })),
    h("div", { class: "gallery-info" },
      h("div", { class: "gallery-info-head" }, h("h3", { text: `${shot.id} · ${Number(sel.duration).toFixed(1)} 秒` }), h("span", { class: "side-hint", text: `${sel.start.toFixed(1)}s → ${sel.end.toFixed(1)}s · ${shot.shot_size || ""} · ${shot.camera || ""}` })),
      h("div", { class: "gallery-info-meta" }, h("span", { class: "meta-chip", text: `角色 ${(shot.characters || []).join("、") || "—"}` })),
      h("p", { class: "gallery-action", text: shot.action || "" }),
      shot.dialogue ? h("p", { class: "gallery-dialogue" }, h("b", { text: (shot.speaker || "角色") + "：" }), shot.dialogue) : null,
      shot.narration ? h("p", { class: "side-hint" }, "旁白：" + shot.narration) : null,
      h("div", { class: "gallery-candidates-title", text: selectedCandidates.length ? `主图候选 · ${selectedCandidates.length} 张（点击选择）` : "主图候选" }), candidateEls));
  wrap.appendChild(detail);

  const language = g.dubLanguage === "ja" ? "ja" : "zh";
  const dubbingLanguage = dubbing.language === "ja" ? "ja" : "zh";
  const fallbackPreview = language === "ja" ? (c.data.dubbing_preview_ja || {}) : (c.data.dubbing_preview || {});
  const preview = (dubbing.voices && language === dubbingLanguage) ? dubbing.voices : fallbackPreview;
  const voices = c.data.dubbing_voices || [], usedNames = [];
  for (const s of shots) { if (!s.dialogue) continue; for (const name of Object.keys(preview)) if (String(s.speaker || "").includes(name) && !usedNames.includes(name)) usedNames.push(name); }
  const assignBox = h("details", { class: "chapter-details gallery-dubbing", open: false });
  assignBox.appendChild(h("summary", { text: dubbing.mix ? "角色配音 · 已合成，可调整声线后重新生成" : "角色配音 · 按角色卡自动匹配声线，生成并合成" }));
  const controls = h("div", { class: "gallery-dub-controls" });
  const narrationLabel = h("label", { class: "gallery-check" }, h("input", { type: "checkbox" }), "包含旁白");
  const narrationInput = narrationLabel.querySelector("input"); narrationInput.checked = Boolean(g.includeNarration); narrationInput.addEventListener("change", () => { g.includeNarration = narrationInput.checked; });
  const forceLabel = h("label", { class: "gallery-check" }, h("input", { type: "checkbox" }), "强制重合成（忽略缓存）"); const forceInput = forceLabel.querySelector("input"); forceInput.checked = Boolean(g.forceVoice); forceInput.addEventListener("change", () => { g.forceVoice = forceInput.checked; });
  const langSelect = h("select", { class: "vsc-select gallery-voice-select", title: "配音语言" },
    h("option", { value: "zh", text: "中文原声配音" }), h("option", { value: "ja", text: "日本語配音（自动翻译）" }));
  langSelect.value = language; langSelect.disabled = g.dubbingBusy;
  langSelect.addEventListener("change", () => { g.dubLanguage = langSelect.value === "ja" ? "ja" : "zh"; g.dubLanguageTouched = true; g.voiceOverrides = {}; renderActiveEditor(); });
  controls.appendChild(langSelect);
  const sameLanguage = (dubbing.language || "zh") === language;
  const busyLabel = language === "ja" ? "正在翻译并合成日语配音…" : "正在并发配音与合成…";
  const idleLabel = dubbing.mix && sameLanguage ? "按当前声线重新生成配音" : language === "ja" ? "自动翻译并生成日语配音" : "生成角色配音并合成";
  controls.appendChild(h("button", { type: "button", class: "vsc-btn " + (dubbing.mix && sameLanguage ? "secondary" : "comic-primary"), disabled: g.dubbingBusy, onclick: () => galleryDub(ep) }, icon("play"), g.dubbingBusy ? busyLabel : idleLabel));
  controls.appendChild(narrationLabel); controls.appendChild(forceLabel);
  assignBox.appendChild(controls);
  const mainVoices = h("div", { class: "gallery-voice-list" });
  for (const name of usedNames) { const info = preview[name] || fallbackPreview[name]; if (info) mainVoices.appendChild(galleryVoiceRow(name, info, true, voices, g, language)); }
  if (g.includeNarration) { const ninfo = (sameLanguage && dubbing.narrator) || { voice: language === "ja" ? "ja-JP-KeitaNeural" : "zh-CN-YunyangNeural", reason: language === "ja" ? "日语旁白声线" : "旁白专用沉稳声线" }; mainVoices.appendChild(galleryVoiceRow("旁白", ninfo, true, voices, g, language)); }
  assignBox.appendChild(mainVoices);
  if (Object.keys(preview).length) {
    const allBox = h("details", { class: "gallery-all-voices" }, h("summary", { text: `全部角色声线分配 · ${Object.keys(preview).length} 人` }));
    const allList = h("div", { class: "gallery-voice-list" }); for (const [name, info] of Object.entries(preview)) allList.appendChild(galleryVoiceRow(name, info, true, voices, g, language)); allBox.appendChild(allList); assignBox.appendChild(allBox);
  }
  wrap.appendChild(assignBox);

  if (dubbing.mix) {
    const dbox = h("div", { class: "vsc-card gallery-audio-card" }, h("div", { class: "gallery-audio-head" }, h("b", { text: `配音音轨 · ${dubbing.lines.length} 句 · ${dubbing.total_duration} 秒` }), h("span", { class: "side-hint", text: `本地合成 · ${dubbing.engine || "TTS"} · 本阶段 ${dubbing.seconds || "—"} 秒` })), h("audio", { class: "gallery-audio-player", controls: "", preload: "metadata", src: galleryMediaUrl(dubbing.mix) }));
    if (dubbing.gen_note) dbox.appendChild(h("p", { class: "side-hint", text: dubbing.gen_note }));
    const lineBox = h("details", { class: "gallery-line-details" }, h("summary", { text: `逐句试听 · ${dubbing.lines.length} 句` }));
    for (const line of dubbing.lines || []) lineBox.appendChild(h("div", { class: "gallery-line" }, h("button", { type: "button", class: "icon-btn", title: "播放这一句", onclick: () => { try { new Audio(galleryMediaUrl(line.path)).play(); } catch (err) { toast("播放失败：" + err.message, "error"); } } }, icon("play")), h("span", { class: "gallery-line-who", text: `${line.shot_id} · ${line.speaker}（${line.voice_name}）` }), h("span", { class: "gallery-line-text", text: line.text }), line.source_text && line.source_text !== line.text ? h("small", { class: "side-hint", text: "原：" + line.source_text }) : null, h("small", { class: "side-hint", text: `${Number(line.duration).toFixed(1)}s` })));
    dbox.appendChild(lineBox); wrap.appendChild(dbox);
  }
  pane.appendChild(wrap); return pane;
}
