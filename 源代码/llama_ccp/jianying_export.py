"""Export a completed Spinning Mist episode as an editable Jianying draft.

Timeline: one still image per storyboard shot, followed by the locally mixed
voice track and optional dialogue/narration subtitle track. Requires Jianying
(剪映) or CapCut compatible with pyJianYingDraft plain draft JSON.
"""
from __future__ import annotations

import json
import os
import shutil
import time
import uuid
from pathlib import Path
from typing import Any

from . import soundtrack


class JianyingExportError(RuntimeError):
    pass


def default_draft_root() -> Path:
    override = os.environ.get("SPINNINGMIST_JIANYING_DRAFT_ROOT")
    if override:
        return Path(override).expanduser()
    local = os.environ.get("LOCALAPPDATA")
    if local:
        return Path(local) / "JianyingPro" / "User Data" / "Projects" / "com.lveditor.draft"
    return Path.home() / "JianyingProDrafts"


def _layers_ready(project_dir: Path, chosen: list[dict[str, Any]], layers: dict[str, Any]) -> bool:
    """True when every chosen shot has a usable plate/actors pair and atmosphere."""
    shot_layers = layers.get("shots") if isinstance(layers.get("shots"), dict) else {}
    atmosphere = layers.get("atmosphere") if isinstance(layers.get("atmosphere"), dict) else {}
    if not all(str(item["shot"].get("id")) in shot_layers for item in chosen):
        return False
    for item in chosen:
        layer = shot_layers.get(str(item["shot"].get("id"))) or {}
        for key in ("plate", "actors"):
            if not layer.get(key) or not (project_dir / str(layer[key])).is_file():
                return False
    for key in ("mist", "dust", "vignette"):
        if not atmosphere.get(key) or not (project_dir / str(atmosphere[key])).is_file():
            return False
    return True


def _patch_meta(draft_dir: Path, root: Path, name: str, duration_us: int, cover: Path | None) -> None:
    meta_path = draft_dir / "draft_meta_info.json"
    meta = json.loads(meta_path.read_text(encoding="utf-8"))
    now = int(time.time() * 1_000_000)
    meta.update({"draft_id": str(uuid.uuid4()).upper(), "draft_name": name, "draft_fold_path": str(draft_dir),
                 "draft_root_path": str(root), "tm_duration": int(duration_us), "tm_draft_create": now,
                 "tm_draft_modified": now, "draft_type": "normal"})
    if cover and cover.is_file(): meta["draft_cover"] = str(cover)
    meta_path.write_text(json.dumps(meta, ensure_ascii=False), encoding="utf-8")


def export_jianying(project_dir: Path, episode: dict[str, Any], draft_root: Path | None = None, *, name: str | None = None, overwrite: bool = True, include_subtitles: bool = True) -> dict[str, Any]:
    try:
        import pyJianYingDraft as jy
        from PIL import Image
    except Exception as exc:
        raise JianyingExportError(f"剪映草稿组件不可用：{exc}") from exc
    project_dir = Path(project_dir).resolve()
    shots = (episode.get("storyboard") or {}).get("shots") or []
    dubbing = episode.get("dubbing") or {}
    if not shots: raise JianyingExportError("还没有分镜，不能导出剪映草稿")
    if not dubbing.get("mix"): raise JianyingExportError("还没有配音合成音轨，请先生成配音")
    mix_path = project_dir / str(dubbing["mix"])
    if not mix_path.is_file(): raise JianyingExportError("配音混音文件不存在，请先生成配音")
    soundtrack_data = soundtrack.ensure_soundtrack(project_dir, episode)
    chosen: list[dict[str, Any]] = []
    generated = episode.get("generated_images") or {}
    selections = (episode.get("gallery") or {}).get("selections") or {}
    cursor = 0
    for shot in shots:
        sid = str(shot.get("id") or "")
        entry = generated.get(sid) or {}
        candidates = [x for x in (entry.get("clean_images") or []) if isinstance(x, dict) and x.get("path")]
        if not candidates: candidates = [x for x in (entry.get("images") or []) if isinstance(x, dict) and x.get("path")]
        if not candidates: raise JianyingExportError(f"{sid} 还没有生成图片")
        idx = min(max(0, int(selections.get(sid, 0) or 0)), len(candidates) - 1)
        img_path = project_dir / candidates[idx]["path"]
        if not img_path.is_file(): raise JianyingExportError(f"{sid} 主图文件缺失：{img_path}")
        duration_us = int(round(float(shot.get("duration") or 0) * 1_000_000))
        if duration_us <= 0: raise JianyingExportError(f"{sid} 时长无效")
        chosen.append({"shot": shot, "image": img_path, "candidate": idx + 1, "start_us": cursor, "duration_us": duration_us})
        cursor += duration_us
    total_us = cursor
    layers = episode.get("layers") or {}
    layer_shots = layers.get("shots") if isinstance(layers.get("shots"), dict) else {}
    atmosphere = layers.get("atmosphere") if isinstance(layers.get("atmosphere"), dict) else {}
    has_layers = _layers_ready(project_dir, chosen, layers)
    suffix = "分层景深导演版" if has_layers else "剪映自动成片版"
    root = Path(draft_root) if draft_root else default_draft_root()
    root.mkdir(parents=True, exist_ok=True)
    draft_name = (name or str(episode.get("title") or "SpinningMist") + "-" + suffix).strip()
    # Windows folder name hygiene and no accidental path traversal.
    for bad in '<>:"/\\|?*': draft_name = draft_name.replace(bad, "_")
    draft_name = draft_name.strip(" .") or "SpinningMist-" + suffix
    try:
        folder = jy.DraftFolder(str(root))
        script = folder.create_draft(draft_name, 1080, 1920, 30, allow_replace=bool(overwrite))
        motions=[]
        if has_layers:
            t_bg="背景·慢推"; t_fg="人物·视差呼吸"; t_mist="前景·流雾"; t_dust="前景·浮尘"; t_vig="前景·暗角"
            for track_name in (t_bg,t_fg,t_mist,t_dust,t_vig): script.append_track(jy.TrackSpec(jy.TrackType.video,track_name))
            for idx,item in enumerate(chosen):
                shot=item["shot"]; sid=str(shot["id"]); cam=str(shot.get("camera") or ""); start=item["start_us"]; dur=item["duration_us"]; end_t=max(1,dur-33333); lm=layer_shots[sid]
                bg=jy.VideoSegment(str(project_dir/lm["plate"]),jy.Timerange(start,dur)); fg=jy.VideoSegment(str(project_dir/lm["actors"]),jy.Timerange(start,dur))
                # Gentle fade at both cuts + subtle dip-to-black instead of hard cuts.
                for seg in (bg,fg):
                    seg.add_keyframe(jy.KeyframeProperty.alpha,0,0.0).add_keyframe(jy.KeyframeProperty.alpha,min(230000,dur//4),1.0).add_keyframe(jy.KeyframeProperty.alpha,max(dur-260000,dur//2),1.0).add_keyframe(jy.KeyframeProperty.alpha,end_t,0.0)
                direction=1 if idx%2==0 else -1; desc_bg="慢推 103%→112%"; desc_fg="轻微前推 100%→104.5%"
                if "拉远" in cam:
                    bg.add_keyframe(jy.KeyframeProperty.uniform_scale,0,1.13).add_keyframe(jy.KeyframeProperty.uniform_scale,end_t,1.03); fg.add_keyframe(jy.KeyframeProperty.uniform_scale,0,1.045).add_keyframe(jy.KeyframeProperty.uniform_scale,end_t,1.0); desc_bg="慢拉 113%→103%"; desc_fg="反向收回 104.5%→100%"
                elif "横移" in cam:
                    bg.add_keyframe(jy.KeyframeProperty.uniform_scale,0,1.11).add_keyframe(jy.KeyframeProperty.uniform_scale,end_t,1.11); fg.add_keyframe(jy.KeyframeProperty.uniform_scale,0,1.02).add_keyframe(jy.KeyframeProperty.uniform_scale,end_t,1.02); bg.add_keyframe(jy.KeyframeProperty.position_x,0,-.035*direction).add_keyframe(jy.KeyframeProperty.position_x,end_t,.035*direction); fg.add_keyframe(jy.KeyframeProperty.position_x,0,.016*direction).add_keyframe(jy.KeyframeProperty.position_x,end_t,-.016*direction); desc_bg="背景"+("向右" if direction>0 else "向左")+"摇移"; desc_fg="人物反向小位移视差"
                elif "上移" in cam:
                    bg.add_keyframe(jy.KeyframeProperty.uniform_scale,0,1.10).add_keyframe(jy.KeyframeProperty.uniform_scale,end_t,1.10); bg.add_keyframe(jy.KeyframeProperty.position_y,0,-.04).add_keyframe(jy.KeyframeProperty.position_y,end_t,.04); fg.add_keyframe(jy.KeyframeProperty.position_y,0,.016).add_keyframe(jy.KeyframeProperty.position_y,end_t,-.016); desc_bg="背景向上摇移110%"; desc_fg="人物轻微反向跟随"
                elif "下移" in cam:
                    bg.add_keyframe(jy.KeyframeProperty.uniform_scale,0,1.10).add_keyframe(jy.KeyframeProperty.uniform_scale,end_t,1.10); bg.add_keyframe(jy.KeyframeProperty.position_y,0,.04).add_keyframe(jy.KeyframeProperty.position_y,end_t,-.04); fg.add_keyframe(jy.KeyframeProperty.position_y,0,-.016).add_keyframe(jy.KeyframeProperty.position_y,end_t,.016); desc_bg="背景向下摇移110%"; desc_fg="人物轻微反向跟随"
                elif "推近" in cam:
                    bg.add_keyframe(jy.KeyframeProperty.uniform_scale,0,1.03).add_keyframe(jy.KeyframeProperty.uniform_scale,end_t,1.125); fg.add_keyframe(jy.KeyframeProperty.uniform_scale,0,1.0).add_keyframe(jy.KeyframeProperty.uniform_scale,end_t,1.045); desc_bg="推近 103%→112.5%"; desc_fg="人物轻推 100%→104.5%"
                elif "俯拍" in cam or "仰拍" in cam:
                    bg.add_keyframe(jy.KeyframeProperty.uniform_scale,0,1.04).add_keyframe(jy.KeyframeProperty.uniform_scale,end_t,1.09); fg.add_keyframe(jy.KeyframeProperty.uniform_scale,0,1.0).add_keyframe(jy.KeyframeProperty.uniform_scale,end_t,1.04); desc_bg="俯仰视角慢推 104%→109%"; desc_fg="人物浅层微推 100%→104%"
                else:
                    bg.add_keyframe(jy.KeyframeProperty.uniform_scale,0,1.02).add_keyframe(jy.KeyframeProperty.uniform_scale,end_t,1.065); fg.add_keyframe(jy.KeyframeProperty.uniform_scale,0,1.0).add_keyframe(jy.KeyframeProperty.uniform_scale,end_t,1.018); desc_bg="静止镜头背景呼吸 102%→106.5%"; desc_fg="人物微呼吸 100%→101.8%"
                script.add_segment(bg,t_bg); script.add_segment(fg,t_fg)
                mist=jy.VideoSegment(str(project_dir/atmosphere["mist"]),jy.Timerange(start,dur)); mist.add_keyframe(jy.KeyframeProperty.uniform_scale,0,1.12).add_keyframe(jy.KeyframeProperty.uniform_scale,end_t,1.12); mist.add_keyframe(jy.KeyframeProperty.position_x,0,-.055*direction).add_keyframe(jy.KeyframeProperty.position_x,end_t,.055*direction); mist.add_keyframe(jy.KeyframeProperty.alpha,0,.48).add_keyframe(jy.KeyframeProperty.alpha,min(280000,dur//3),.82).add_keyframe(jy.KeyframeProperty.alpha,max(dur-280000,dur//2),.82).add_keyframe(jy.KeyframeProperty.alpha,end_t,.5); script.add_segment(mist,t_mist)
                dust=jy.VideoSegment(str(project_dir/atmosphere["dust"]),jy.Timerange(start,dur)); dust.add_keyframe(jy.KeyframeProperty.uniform_scale,0,1.035).add_keyframe(jy.KeyframeProperty.uniform_scale,end_t,1.045); dust.add_keyframe(jy.KeyframeProperty.position_y,0,.018).add_keyframe(jy.KeyframeProperty.position_y,end_t,-.028); dust.add_keyframe(jy.KeyframeProperty.position_x,0,-.012*direction).add_keyframe(jy.KeyframeProperty.position_x,end_t,.012*direction); script.add_segment(dust,t_dust)
                script.add_segment(jy.VideoSegment(str(project_dir/atmosphere["vignette"]),jy.Timerange(start,dur)),t_vig)
                motions.append({"shot_id":sid,"source_camera":cam,"background":desc_bg,"foreground":desc_fg,"atmosphere":"流雾横向漂移；浮尘下沉微摆；暗角固定；淡入淡出"})
        else:
            # No layer split was ever generated by the app; previously export died
            # here.  Auto-fallback to a finished single-track draft instead of asking
            # the user to perform a nonexistent manual step.
            t_main = "主图·镜头运动"
            script.append_track(jy.TrackSpec(jy.TrackType.video, t_main))
            for idx, item in enumerate(chosen):
                shot=item["shot"]; sid=str(shot["id"]); cam=str(shot.get("camera") or ""); start=item["start_us"]; dur=item["duration_us"]; end_t=max(1,dur-33333)
                seg=jy.VideoSegment(str(item["image"]),jy.Timerange(start,dur))
                seg.add_keyframe(jy.KeyframeProperty.alpha,0,0.0).add_keyframe(jy.KeyframeProperty.alpha,min(230000,dur//4),1.0).add_keyframe(jy.KeyframeProperty.alpha,max(dur-260000,dur//2),1.0).add_keyframe(jy.KeyframeProperty.alpha,end_t,0.0)
                direction=1 if idx%2==0 else -1
                if "拉远" in cam:
                    seg.add_keyframe(jy.KeyframeProperty.uniform_scale,0,1.10).add_keyframe(jy.KeyframeProperty.uniform_scale,end_t,1.0); desc="自动镜头缓拉 110%→100%"
                elif "横移" in cam:
                    seg.add_keyframe(jy.KeyframeProperty.uniform_scale,0,1.08).add_keyframe(jy.KeyframeProperty.uniform_scale,end_t,1.08); seg.add_keyframe(jy.KeyframeProperty.position_x,0,-.025*direction).add_keyframe(jy.KeyframeProperty.position_x,end_t,.025*direction); desc="自动横移镜头"
                elif "上移" in cam:
                    seg.add_keyframe(jy.KeyframeProperty.uniform_scale,0,1.08).add_keyframe(jy.KeyframeProperty.uniform_scale,end_t,1.08); seg.add_keyframe(jy.KeyframeProperty.position_y,0,-.025).add_keyframe(jy.KeyframeProperty.position_y,end_t,.025); desc="自动向上摇移"
                elif "下移" in cam:
                    seg.add_keyframe(jy.KeyframeProperty.uniform_scale,0,1.08).add_keyframe(jy.KeyframeProperty.uniform_scale,end_t,1.08); seg.add_keyframe(jy.KeyframeProperty.position_y,0,.025).add_keyframe(jy.KeyframeProperty.position_y,end_t,-.025); desc="自动向下摇移"
                elif "推近" in cam or "俯拍" in cam or "仰拍" in cam:
                    seg.add_keyframe(jy.KeyframeProperty.uniform_scale,0,1.02).add_keyframe(jy.KeyframeProperty.uniform_scale,end_t,1.085); desc="自动推近镜头 102%→108.5%"
                else:
                    seg.add_keyframe(jy.KeyframeProperty.uniform_scale,0,1.0).add_keyframe(jy.KeyframeProperty.uniform_scale,end_t,1.04); desc="自动呼吸镜头 100%→104%"
                script.add_segment(seg,t_main)
                motions.append({"shot_id":sid,"source_camera":cam,"background":desc,"foreground":"无拆层（自动单轨直出）","atmosphere":"淡入淡出"})
        script.append_track(jy.TrackSpec(jy.TrackType.audio, "配音合成"))
        script.add_segment(jy.AudioSegment(str(mix_path), jy.Timerange(0, total_us)), "配音合成")
        script.append_track(jy.TrackSpec(jy.TrackType.audio, "环境音效"))
        sfx_by_id = {str(x.get("shot_id")): x for x in soundtrack_data.get("sfx") or []}
        sfx_count = 0
        for item in chosen:
            sf = sfx_by_id.get(str(item["shot"]["id"]))
            if not sf: continue
            sfx_path = project_dir / str(sf["path"])
            if not sfx_path.is_file(): continue
            sfx_dur = min(item["duration_us"], int(round(float(sf["duration"]) * 1_000_000)))
            sfx_seg = jy.AudioSegment(str(sfx_path), jy.Timerange(item["start_us"], sfx_dur), volume=0.52)
            script.add_segment(sfx_seg, "环境音效"); sfx_count += 1
        bgm_label = "BGM · " + (str(soundtrack_data.get("bgm_title") or "雾钟夜想").split(" · ")[0][:20] or "雾钟夜想")
        try: bgm_volume = float(soundtrack_data.get("bgm_volume", 0.16))
        except (TypeError, ValueError): bgm_volume = 0.16
        script.append_track(jy.TrackSpec(jy.TrackType.audio, bgm_label))
        bgm_path = project_dir / str(soundtrack_data["bgm"])
        bgm_seg = jy.AudioSegment(str(bgm_path), jy.Timerange(0, total_us), volume=bgm_volume)
        bgm_seg.add_fade(1_500_000, 2_000_000)
        script.add_segment(bgm_seg, bgm_label)
        caption_count = 0
        if include_subtitles:
            script.append_track(jy.TrackSpec(jy.TrackType.text, "字幕"))
            for item in chosen:
                shot = item["shot"]
                text = str(shot.get("narration") or shot.get("dialogue") or "").strip()
                if str(dubbing.get("language") or "zh") == "ja":
                    spoken = [str(line.get("text") or "").strip() for line in dubbing.get("lines") or [] if str(line.get("shot_id") or "") == str(shot.get("id") or "") and str(line.get("text") or "").strip()]
                    if spoken: text = "\n".join(spoken)
                if not text: continue
                style = jy.TextStyle(size=6.5, bold=True, align=1, auto_wrapping=True)
                position = jy.ClipSettings(transform_y=-0.78)
                script.add_segment(jy.TextSegment(text, jy.Timerange(item["start_us"], item["duration_us"]), style=style, clip_settings=position), "字幕")
                caption_count += 1
        script.save()
    except Exception as exc:
        raise JianyingExportError(f"生成剪映草稿失败：{type(exc).__name__}: {exc}") from exc
    draft_dir = root / draft_name
    cover = draft_dir / "draft_cover.jpg"
    try:
        with Image.open(chosen[0]["image"]) as im:
            im.convert("RGB").resize((360, 640)).save(cover, quality=86)
    except Exception:
        cover = None
    _patch_meta(draft_dir, root, draft_name, total_us, cover)
    result = {"draft_name": draft_name, "draft_dir": str(draft_dir), "draft_root": str(root), "width": 1080, "height": 1920,
              "fps": 30, "duration": round(total_us / 1_000_000, 3), "clip_count": len(chosen), "candidate_count": 4,
              "shot_ids": [x["shot"]["id"] for x in chosen], "audio_track": str(mix_path), "subtitle_count": caption_count,
              "has_audio": True, "motion_count": len(motions), "motions": motions, "sfx_count": sfx_count,
              "layer_tracks": 5 if has_layers else 1, "split_engine": layers.get("engine") if has_layers else None,
              "mode": "layered" if has_layers else "single_track_auto",
              "bgm_title": soundtrack_data.get("bgm_title"), "audio_tracks": ["配音合成", "环境音效", bgm_label],
              "exported_at": time.strftime("%Y-%m-%dT%H:%M:%S%z")}
    episode.setdefault("jianying", {}).update({k: result[k] for k in ("draft_name", "duration", "clip_count", "subtitle_count", "exported_at", "width", "height")})
    episode["jianying"].update({"motion_count": len(motions), "sfx_count": sfx_count, "bgm_title": soundtrack_data.get("bgm_title"), "layer_tracks": 5 if has_layers else 1, "mode": "layered" if has_layers else "single_track_auto"})
    return result
