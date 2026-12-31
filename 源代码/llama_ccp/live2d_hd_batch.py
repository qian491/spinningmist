"""Local batch generator for high-fidelity Spinning Mist Live2D models.

Pipeline (all local; this module never uploads a character to a server)::

    high-resolution illustration
      -> local See-through PSD (GPU)  ── or ── an existing layered PSD
      -> image2live2d auto-rig (CPU)
      -> native Cubism .moc3 + model3/cdi3/physics3/motion3 + textures
      -> manifest.json in <project>/live2d_hd/<id>/
      -> the already-installed Live2D studio prefers it as HD

Usage examples::

    python -m llama_ccp.live2d_hd_batch --project <project> --dry-run
    python -m llama_ccp.live2d_hd_batch --project <project> --psd-root <psd_dir>
    python -m llama_ccp.live2d_hd_batch --project <project> --see-through-dir <repo> \
        --see-through-python <venv python> --group-offload

The batch is resumable: finished characters are skipped unless --force is given.
See docs/live2d-hd-batch.md for the local See-through prerequisites and the
exact status values.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
import time
from dataclasses import dataclass, asdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

# Stable ASCII ids for the standard Spinning Mist cast. Unknown/new characters
# receive a deterministic hash id instead of an unsafe path fragment.
KNOWN_SLUGS: dict[str, str] = {
    "博丽灵梦": "reimu", "雾雨魔理沙": "marisa", "古明地觉": "satori",
    "上白泽慧音": "keine", "圣白莲": "byakuren", "东风谷早苗": "sanae",
    "丰聪耳神子": "miko", "八云紫": "yukari", "八意永琳": "eirin",
    "十六夜咲夜": "sakuya", "射命丸文": "aya", "帕秋莉·诺蕾姬": "patchouli",
    "爱丽丝·玛格特罗伊德": "alice", "琪露诺": "cirno", "蓬莱山辉夜": "kaguya",
    "蕾米莉亚·斯卡蕾特": "remilia", "藤原妹红": "mokou", "西行寺幽幽子": "yuyuko",
    "风见幽香": "yuuka", "魂魄妖梦": "youmu",
}

VENDOR = Path(__file__).resolve().parent / "hd_vendor"
VENDOR_IMAGE2LIVE2D = VENDOR / "image2live2d_src"
VENDOR_SITE = VENDOR / "site"
LIVE2D_HD_DIR = "live2d_hd"
WORK_DIR = "live2d_hd_work"


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _read_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8-sig"))


def _write_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def ensure_runtime() -> None:
    """Put the vendored pure-Python + psd-tools runtime on sys.path."""
    for path in (VENDOR_SITE, VENDOR_IMAGE2LIVE2D):
        text = str(path)
        if text not in sys.path:
            sys.path.insert(0, text)
    try:
        import image2live2d  # noqa: F401
        import psd_tools  # noqa: F401
    except ImportError as exc:  # pragma: no cover - only happens on incomplete installs
        raise RuntimeError(
            "本地高保真生成器缺少内置依赖；请确认 llama_ccp/hd_vendor 完整。原始错误："
            + repr(exc)
        ) from exc


def character_names(project_dir: Path) -> list[str]:
    """Read target names from characters.json (fallback: character cards)."""
    cards = project_dir / "characters.json"
    names: list[str] = []
    if cards.is_file():
        try:
            data = _read_json(cards)
            if isinstance(data, list):
                names = [str(item.get("name") or "").strip() for item in data if isinstance(item, dict)]
            elif isinstance(data, dict):
                maybe = data.get("characters") or data.get("items") or []
                if isinstance(maybe, list):
                    names = [str(item.get("name") or "").strip() for item in maybe if isinstance(item, dict)]
        except Exception:
            names = []
    if not names and (project_dir / "characters").is_dir():
        for card in sorted((project_dir / "characters").glob("*/character.json")):
            try:
                names.append(str(_read_json(card).get("name") or "").strip())
            except Exception:
                continue
    return [name for name in dict.fromkeys(names) if name]


def existing_hd_by_name(project_dir: Path) -> dict[str, dict[str, Any]]:
    """Return valid live2d_hd bundles keyed by character name."""
    root = project_dir / LIVE2D_HD_DIR
    result: dict[str, dict[str, Any]] = {}
    if not root.is_dir():
        return result
    for manifest in sorted(root.glob("*/manifest.json")):
        try:
            data = _read_json(manifest)
        except Exception:
            continue
        name = str(data.get("character") or data.get("name") or "")
        model_file = str(data.get("model_file") or "")
        moc_file = str(data.get("moc_file") or "")
        if name and model_file and moc_file and (manifest.parent / model_file).is_file() and (manifest.parent / moc_file).is_file():
            result[name] = {**data, "id": manifest.parent.name, "_dir": str(manifest.parent)}
    return result


def slug_for(name: str, existing: dict[str, dict[str, Any]] | None = None) -> str:
    if existing and name in existing:
        return str(existing[name].get("id") or existing[name].get("_dir", "").split("\\")[-1])
    if name in KNOWN_SLUGS:
        return KNOWN_SLUGS[name]
    return "char_" + hashlib.sha1(name.encode("utf-8")).hexdigest()[:10]


# ---------------------------------------------------------------------------
# Source discovery: use the project's already-generated high-quality art first.
# ---------------------------------------------------------------------------

def discover_sources(project_dir: Path) -> dict[str, list[dict[str, Any]]]:
    """Map character -> ordered single-character clean illustration candidates.

    Only shots whose storyboard says exactly one character and whose clean
    candidate image exists are returned.  A manual --source-map can override
    the first candidate when several shots exist.
    """
    episodes = project_dir / "comic" / "episodes"
    found: dict[str, list[dict[str, Any]]] = {}
    if not episodes.is_dir():
        return found
    for episode_file in sorted(episodes.glob("ep-*.json")):
        try:
            episode = _read_json(episode_file)
        except Exception:
            continue
        # Storyboard JSON lives beside its image folder: ep-001.json -> ep-001/images/.
        episode_dir = episodes / str(episode.get("id") or episode_file.stem)
        shots = (episode.get("storyboard") or {}).get("shots") or episode.get("shots") or []
        for shot in shots:
            if not isinstance(shot, dict):
                continue
            cast = shot.get("characters") or shot.get("cast") or shot.get("participants") or []
            if isinstance(cast, str):
                cast = [part.strip() for part in cast.replace("，", ",").split(",") if part.strip()]
            if len(cast) != 1:
                continue
            name = str(cast[0]).strip()
            sid = str(shot.get("id") or shot.get("shot_id") or "").strip()
            if not name or not sid:
                continue
            clean_dir = episode_dir / "images" / "clean"
            candidates: list[Path] = []
            for i in range(1, 9):
                for ext in (".png", ".webp", ".jpg"):
                    p = clean_dir / f"{sid}-clean-{i}{ext}"
                    if p.is_file():
                        candidates.append(p)
            if not candidates:
                # Some projects keep only the non-clean variant.
                for i in range(1, 9):
                    p = episode_dir / "images" / f"{sid}-candidate-{i}.png"
                    if p.is_file():
                        candidates.append(p)
            if candidates:
                found.setdefault(name, []).append({
                    "source": str(candidates[0].relative_to(project_dir)),
                    "shot": sid, "episode": episode_file.stem,
                    "width": 0, "height": 0, "candidates": len(candidates),
                })
    return found


def resolve_sources(project_dir: Path, source_map_path: Path | None = None) -> tuple[dict[str, str], dict[str, list[dict[str, Any]]]]:
    """Return chosen source path per character and the raw candidate map."""
    candidates = discover_sources(project_dir)
    chosen: dict[str, str] = {}
    for name, items in candidates.items():
        if items:
            chosen[name] = str(project_dir / items[0]["source"])
    if source_map_path and source_map_path.is_file():
        data = _read_json(source_map_path)
        if isinstance(data, dict):
            for name, path in data.items():
                if isinstance(path, str) and path.strip():
                    p = Path(path)
                    chosen[str(name)] = str(p if p.is_absolute() else (project_dir / p))
    return chosen, candidates


def _resolve_psd(name: str, slug: str, psd_root: Path | None, work: Path, explicit: Path | None) -> Path | None:
    if explicit is not None and explicit.is_file():
        return explicit
    if psd_root is not None and psd_root.is_dir():
        for stem in (name, slug):
            for pattern in (f"{stem}.psd", f"*{stem}*.psd"):
                hits = sorted(psd_root.glob(pattern))
                if hits:
                    return hits[0]
    cached = work / "layers.psd"
    return cached if cached.is_file() else None


# ---------------------------------------------------------------------------
# Optional local See-through decompisition backend (GPU).
# ---------------------------------------------------------------------------

def _find_new_psd(root: Path, started: float) -> Path | None:
    candidates = [p for p in root.rglob("*.psd") if p.is_file() and p.stat().st_mtime >= started - 2]
    if not candidates:
        candidates = [p for p in root.rglob("*.psd") if p.is_file()]
    if not candidates:
        return None
    return max(candidates, key=lambda p: p.stat().st_mtime)


def run_local_see_through(
    *,
    see_through_dir: Path,
    python_exe: Path,
    source_path: Path,
    out_root: Path,
    seed: int,
    resolution: int,
    group_offload: bool,
    tblr_split: bool,
    extra_args: Iterable[str] = (),
) -> Path:
    """Run an installed See-through checkout locally and return the new PSD.

    The upstream CLI is ``inference/scripts/inference_psd.py``.  See-through
    requires a CUDA GPU (roughly 8–16 GB VRAM depending on mode); this helper is
    deliberately local-only and never substitutes a remote demo.
    """
    script = see_through_dir / "inference" / "scripts" / "inference_psd.py"
    if not script.is_file():
        raise RuntimeError(f"没有找到 See-through 推理入口：{script}")
    if not python_exe.is_file():
        raise RuntimeError(f"See-through Python 解释器不存在：{python_exe}")
    out_root.mkdir(parents=True, exist_ok=True)
    log_path = out_root.parent / "see_through.log"
    cmd = [
        str(python_exe), str(script), "--srcp", str(source_path),
        "--save_to_psd", "--save_dir", str(out_root), "--seed", str(seed),
        "--resolution", str(resolution), "--disable_progressbar",
    ]
    if group_offload:
        cmd.append("--group_offload")
    if tblr_split:
        cmd.append("--tblr_split")
    cmd.extend(str(x) for x in extra_args)
    started = time.time()
    env = os.environ.copy()
    env.setdefault("PYTHONUTF8", "1")
    with log_path.open("wb") as log:
        log.write(("CMD: " + " ".join(cmd) + "\n").encode("utf-8", "replace"))
        log.flush()
        completed = subprocess.run(cmd, cwd=str(see_through_dir), stdout=log, stderr=subprocess.STDOUT, env=env)
    if completed.returncode != 0:
        tail = log_path.read_text(encoding="utf-8", errors="replace")[-1500:]
        raise RuntimeError(f"See-through 退出码 {completed.returncode}（日志 {log_path}）：\n{tail}")
    psd = _find_new_psd(out_root, started)
    if psd is None:
        raise RuntimeError(f"See-through 已结束但没有产出 PSD（查看日志 {log_path}）")
    return psd


# ---------------------------------------------------------------------------
# CPU auto-rig -> real Cubism .moc3.
# ---------------------------------------------------------------------------

@dataclass
class BuildResult:
    name: str
    id: str
    status: str
    message: str = ""
    source: str = ""
    psd: str = ""
    manifest: str = ""
    model_url: str = ""
    parts: int = 0
    parameters: int = 0
    motions: int = 0
    seconds: float = 0.0


def rig_psd_to_hd(
    *,
    project_dir: Path,
    name: str,
    slug: str,
    psd_path: Path,
    source_label: str,
    work: Path,
    force: bool = False,
) -> dict[str, Any]:
    """Convert one layered PSD to a complete native Live2D HD bundle locally."""
    ensure_runtime()
    from image2live2d.api import rig_from_psd
    from image2live2d.backends.live2d.emitter import Live2DEmitter
    from image2live2d.backends.live2d.moc3_emit import native_moc_writer
    from image2live2d.core.qa import evaluate

    project_dir = project_dir.resolve()
    hd_root = project_dir / LIVE2D_HD_DIR
    final_dir = hd_root / slug
    staging_root = hd_root / ".staging"
    staging = staging_root / slug
    if staging.exists():
        shutil.rmtree(staging)
    staging_root.mkdir(parents=True, exist_ok=True)

    layer_dir = work / "layers"
    if layer_dir.exists():
        shutil.rmtree(layer_dir)
    rig = rig_from_psd(psd_path, layer_dir, name=slug)
    qa = evaluate(rig, slug)
    warnings: list[str] = []
    for field in ("lint_warnings", "landmark_warnings", "motion_warnings", "plausibility_warnings"):
        warnings.extend(str(item) for item in (getattr(qa, field, None) or []))
    for issue in (getattr(getattr(qa, "sweep", None), "issues", None) or []):
        warnings.append(str(issue))

    bundle = Live2DEmitter(asset_root=layer_dir, moc_writer=native_moc_writer).build(rig, staging)
    if not bundle.moc_written:
        raise RuntimeError("native_moc_writer 没有写出 .moc3")

    model_path = staging / f"{slug}.model3.json"
    moc_path = staging / f"{slug}.moc3"
    cdi_path = staging / f"{slug}.cdi3.json"
    if not model_path.is_file() or not moc_path.is_file():
        raise RuntimeError("生成结果缺少 model3.json 或 .moc3")
    model3 = _read_json(model_path)
    groups = list((model3.get("FileReferences", {}).get("Motions") or {}).keys())
    params = len(rig.parameters)
    parts = len(rig.parts)

    manifest = {
        "schema": 1, "character": name, "name": name, "id": slug,
        "engine": "Live2D Cubism 5-r.5 / Cubism Web",
        "model_file": model_path.name, "moc_file": moc_path.name,
        "physics": bool(rig.physics), "part_count": parts,
        "parameter_count": params, "motion_count": len(groups),
        "motion_groups": groups,
        "files": sum(1 for p in staging.rglob("*") if p.is_file()) + 1,
        "auto_rig": "image2live2d 0.2.0 · native_moc_writer (vendored)",
        "quality": "high-fidelity auto-rig",
        "generated_at": _utc_now(), "source": source_label,
        "pipeline": "local See-through/PSD -> image2live2d auto-rig -> native Cubism moc3",
        "qa_warnings": warnings[:80],
        "qa_warning_count": len(warnings),
    }
    _write_json(staging / "manifest.json", manifest)

    # Replace only after a full build succeeds.  A failed conversion never
    # removes an existing model for this character.
    if final_dir.exists():
        old = work / "previous_bundle"
        if old.exists():
            shutil.rmtree(old)
        shutil.move(str(final_dir), str(old))
    final_dir.parent.mkdir(parents=True, exist_ok=True)
    os.replace(staging, final_dir)
    try:
        staging_root.rmdir()
    except OSError:
        pass
    return manifest


def _looks_complete(project_dir: Path, bundle: dict[str, Any]) -> bool:
    path = Path(bundle.get("_dir", ""))
    return bool(bundle.get("id") and (path / str(bundle.get("model_file") or "")).is_file() and (path / str(bundle.get("moc_file") or "")).is_file())


def run_batch(
    *,
    project_dir: Path,
    only: list[str] | None = None,
    force: bool = False,
    psd_root: Path | None = None,
    see_through_dir: Path | None = None,
    see_through_python: Path | None = None,
    resolution: int = 1024,
    seed: int = 42,
    group_offload: bool = False,
    tblr_split: bool = False,
    source_map: Path | None = None,
    dry_run: bool = False,
    limit: int | None = None,
    report_path: Path | None = None,
) -> dict[str, Any]:
    """Run/resume the batch.  No network is used by this function."""
    project_dir = project_dir.resolve()
    if not (project_dir / "characters.json").is_file() and not (project_dir / "characters").is_dir():
        raise RuntimeError(f"不像 Spinning Mist 项目目录：{project_dir}")
    all_names = character_names(project_dir)
    wanted = [n for n in all_names if not only or n in only]
    if only:
        unknown = [n for n in only if n not in all_names]
        if unknown:
            raise RuntimeError("角色不存在：" + "，".join(unknown))
    existing = existing_hd_by_name(project_dir)
    source_chosen, candidates = resolve_sources(project_dir, source_map)

    work_root = project_dir / WORK_DIR
    report: dict[str, Any] = {
        "project": str(project_dir), "started_at": _utc_now(),
        "dry_run": bool(dry_run), "tasks": [], "counts": {},
    }

    done = 0
    for name in wanted:
        if limit is not None and done >= limit:
            break
        done += 1
        t0 = time.time()
        hd = existing.get(name)
        if hd and _looks_complete(project_dir, hd) and not force:
            report["tasks"].append(asdict(BuildResult(name=name, id=hd["id"], status="skipped_existing", message="已有完整 HD bundle；--force 可重建", manifest=str(Path(hd["_dir"]) / "manifest.json"), model_url=f"/live2d-hd-file/{hd['id']}/{hd.get('model_file','')}")))
            continue
        slug = slug_for(name, existing)
        work = work_root / slug
        psd = _resolve_psd(name, slug, psd_root, work, None)

        task = BuildResult(name=name, id=slug, status="queued", source=source_chosen.get(name, ""))
        if psd is None and source_chosen.get(name) and see_through_dir:
            source = Path(source_chosen[name])
            if not source.is_file():
                task.status, task.message = "failed", f"原始插画不存在：{source}"
            elif dry_run:
                task.status, task.message = "would_decompose", "dry-run：预计本地 See-through 分层"
            elif see_through_python is None:
                task.status, task.message = "needs_gpu_decomposer", "需要 --see-through-python 指向装了 See-through 的 Python"
            else:
                try:
                    out_see = work / "see_through"
                    psd = run_local_see_through(see_through_dir=see_through_dir, python_exe=see_through_python,
                        source_path=source, out_root=out_see, seed=seed, resolution=resolution,
                        group_offload=group_offload, tblr_split=tblr_split)
                    shutil.copy2(psd, work / "layers.psd")
                    psd = work / "layers.psd"
                    print(f"[{name}] local See-through 完成：{psd}", flush=True)
                except Exception as exc:
                    task.status, task.message = "failed", str(exc)[:900]
        if psd is None and task.status == "queued":
            if not source_chosen.get(name):
                task.status, task.message = "needs_source", "项目中没有该角色的单角色高分辨率 clean 插画；请提供 --source-map"
            elif not see_through_dir:
                task.status, task.message = "needs_layers", "没有本地 PSD，也没有配置 --see-through-dir（仅支持本地，不回落在线演示）"
            else:
                pass
        if psd is not None and task.status == "queued":
            task.psd = str(psd)
            if dry_run:
                task.status, task.message = "would_build", "dry-run：预计自动绑骨并写入 live2d_hd"
            else:
                try:
                    work.mkdir(parents=True, exist_ok=True)
                    # Cache PSD in the work folder for reproducible local resume.
                    cache = work / "layers.psd"
                    if Path(psd).resolve() != cache.resolve():
                        shutil.copy2(psd, cache)
                    manifest = rig_psd_to_hd(project_dir=project_dir, name=name, slug=slug, psd_path=cache,
                        source_label=source_chosen.get(name, ""), work=work, force=force)
                    task.status = "built"
                    task.manifest = str(project_dir / LIVE2D_HD_DIR / slug / "manifest.json")
                    task.model_url = f"/live2d-hd-file/{slug}/{manifest['model_file']}"
                    task.parts, task.parameters, task.motions = manifest["part_count"], manifest["parameter_count"], manifest["motion_count"]
                    task.message = "真实 .moc3 已生成并写入项目"
                except Exception as exc:
                    import traceback
                    traceback.print_exc()
                    task.status, task.message = "failed", f"{type(exc).__name__}: {exc}"[:1200]
        task.seconds = round(time.time() - t0, 1)
        report["tasks"].append(asdict(task))
        print(f"[{name}] {task.status}: {task.message}", flush=True)

    counts: dict[str, int] = {}
    for item in report["tasks"]:
        counts[item["status"]] = counts.get(item["status"], 0) + 1
    report["counts"] = counts
    report["finished_at"] = _utc_now()
    if report_path is None:
        report_path = project_dir / LIVE2D_HD_DIR / "_batch_report.json"
    try:
        report_path.parent.mkdir(parents=True, exist_ok=True)
        _write_json(report_path, report)
    except Exception:
        pass
    return report


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="python -m llama_ccp.live2d_hd_batch", description="Spinning Mist 本地高保真 Live2D 批量生成器（PSD → 真 .moc3）")
    p.add_argument("--project", required=True, type=Path, help="Spinning Mist 项目目录（含 characters.json）")
    p.add_argument("--only", action="append", default=[], help="只处理指定角色；可重复或逗号分隔")
    p.add_argument("--force", action="store_true", help="已有 HD 模型也重建")
    p.add_argument("--dry-run", action="store_true", help="只输出计划，不运行模型")
    p.add_argument("--limit", type=int, default=None, help="本次最多检查几个角色")
    p.add_argument("--psd-root", type=Path, default=None, help="已有分层 PSD 目录：<角色名>.psd / <id>.psd")
    p.add_argument("--source-map", type=Path, default=None, help="可选 JSON：{角色名: 相对/绝对高分辨率插画路径}")
    p.add_argument("--see-through-dir", type=Path, default=None, help="本地 See-through 仓库目录（含 inference/scripts/inference_psd.py）")
    p.add_argument("--see-through-python", type=Path, default=None, help="See-through 所在虚拟环境的 python.exe")
    p.add_argument("--resolution", type=int, default=1024, help="本地 See-through 分层分辨率（默认 1024）")
    p.add_argument("--seed", type=int, default=42)
    p.add_argument("--group-offload", action="store_true", help="低显存：启用 See-through group offload")
    p.add_argument("--tblr-split", action="store_true", help="把左右衣物/手等拆为单独图层")
    p.add_argument("--report", type=Path, default=None, help="批量报告写入路径（默认 live2d_hd/_batch_report.json）")
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    only: list[str] = []
    for item in args.only:
        only.extend(part.strip() for part in item.replace("，", ",").split(",") if part.strip())
    try:
        report = run_batch(project_dir=args.project, only=only or None, force=args.force,
            psd_root=args.psd_root, see_through_dir=args.see_through_dir,
            see_through_python=args.see_through_python, resolution=args.resolution,
            seed=args.seed, group_offload=args.group_offload, tblr_split=args.tblr_split,
            source_map=args.source_map, dry_run=args.dry_run, limit=args.limit, report_path=args.report)
    except Exception as exc:
        print("ERROR:", exc, file=sys.stderr)
        return 2
    print("\n汇总:", json.dumps(report.get("counts", {}), ensure_ascii=False))
    for t in report["tasks"]:
        if t["status"] not in ("built", "skipped_existing", "would_build"):
            print(f"  {t['name']}: {t['status']} — {t['message']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
