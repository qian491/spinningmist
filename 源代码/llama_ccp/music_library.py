"""Project-scoped music library and audio decoding helpers.

Imported music lives inside the project under ``comic/music_library/`` so it is
served by the ordinary comic-media endpoint and survives project moves.
The library is metadata-only plus original audio bytes; encoding/mixing into
the dynamic comic happens later in the render stage.
"""
from __future__ import annotations

import base64
import binascii
import json
import time
import uuid
from pathlib import Path
from typing import Any

import numpy as np

LIBRARY_REL = "comic/music_library"
MANIFEST_NAME = "library.json"
MANIFEST_VERSION = 1
ALLOWED_EXTENSIONS = (".mp3", ".wav", ".m4a", ".aac", ".flac", ".ogg", ".opus")
MAX_FILE_BYTES = 80 * 1024 * 1024
MAX_FILES_PER_IMPORT = 8


class MusicLibraryError(RuntimeError):
    pass


def library_dir(project_dir: Path) -> Path:
    return Path(project_dir) / "comic" / "music_library"


def manifest_path(project_dir: Path) -> Path:
    return library_dir(project_dir) / MANIFEST_NAME


def _now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%S%z")


def _empty_manifest() -> dict[str, Any]:
    return {"version": MANIFEST_VERSION, "tracks": [], "updated_at": _now()}


def load_manifest(project_dir: Path) -> dict[str, Any]:
    path = manifest_path(project_dir)
    if not path.is_file():
        return _empty_manifest()
    try:
        obj = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return _empty_manifest()
    if not isinstance(obj, dict) or not isinstance(obj.get("tracks"), list):
        return _empty_manifest()
    obj["version"] = MANIFEST_VERSION
    return obj


def save_manifest(project_dir: Path, manifest: dict[str, Any]) -> None:
    directory = library_dir(project_dir)
    directory.mkdir(parents=True, exist_ok=True)
    manifest["updated_at"] = _now()
    temporary = manifest_path(project_dir).with_name(MANIFEST_NAME + ".tmp")
    temporary.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    temporary.replace(manifest_path(project_dir))


def _text(value: Any) -> str:
    if isinstance(value, bytes):
        return value.decode("utf-8", errors="replace").strip()
    return str(value or "").strip()


def probe_audio(path: Path) -> dict[str, Any]:
    """Read format facts for an imported file.  Importing is rejected if decoding fails."""
    try:
        import av
        container = av.open(str(path))
    except Exception as exc:
        raise MusicLibraryError(f"不是可识别的音频文件（{type(exc).__name__}: {exc}）") from exc
    try:
        if not container.streams.audio:
            raise MusicLibraryError("文件中没有音频流")
        stream = container.streams.audio[0]
        duration = 0.0
        try:
            if container.duration is not None:
                duration = float(container.duration) / 1_000_000.0
        except Exception:
            duration = 0.0
        if duration <= 0:
            try:
                if stream.duration is not None:
                    duration = float(stream.duration * stream.time_base)
            except Exception:
                duration = 0.0
        metadata = container.metadata or {}
        try:
            rate = int(getattr(stream, "sample_rate", 0) or stream.codec_context.sample_rate or 0)
        except Exception:
            rate = 0
        try:
            channels = int(getattr(stream, "channels", 0) or stream.codec_context.channels or 0)
        except Exception:
            channels = 0
        return {"duration": round(max(0.0, duration), 3), "sample_rate": rate, "channels": channels,
                "meta_title": _text(metadata.get("title")), "meta_artist": _text(metadata.get("artist"))}
    finally:
        container.close()


def list_tracks(project_dir: Path) -> list[dict[str, Any]]:
    manifest = load_manifest(project_dir)
    tracks = [x for x in manifest.get("tracks") or [] if isinstance(x, dict) and x.get("id") and x.get("path")]
    # Hide entries whose file disappeared (e.g. manual deletion in Explorer).
    tracks = [x for x in tracks if (Path(project_dir) / str(x["path"])).is_file()]
    return tracks


def get_track(project_dir: Path, track_id: str) -> dict[str, Any] | None:
    wanted = str(track_id or "")
    if not wanted:
        return None
    for track in list_tracks(project_dir):
        if str(track.get("id")) == wanted:
            return track
    return None


def _decode_b64(value: Any) -> bytes:
    text = str(value or "").strip()
    if text.startswith("data:") and "," in text:
        text = text.split(",", 1)[1]
    text = "".join(text.split())
    try:
        return base64.b64decode(text, validate=True)
    except (ValueError, binascii.Error) as exc:
        raise MusicLibraryError(f"音频数据不是合法 base64：{exc}") from exc


def import_files(project_dir: Path, files: list[dict[str, Any]]) -> list[dict[str, Any]]:
    if not isinstance(files, list) or not files:
        raise MusicLibraryError("没有收到要导入的音频文件")
    if len(files) > MAX_FILES_PER_IMPORT:
        raise MusicLibraryError(f"单次最多导入 {MAX_FILES_PER_IMPORT} 个音频文件")
    manifest = load_manifest(project_dir)
    directory = library_dir(project_dir); directory.mkdir(parents=True, exist_ok=True)
    created: list[dict[str, Any]] = []
    written: list[Path] = []
    try:
        for item in files:
            if not isinstance(item, dict):
                raise MusicLibraryError("导入项目格式不正确")
            original = Path(str(item.get("name") or "music")).name.strip() or "music"
            extension = Path(original).suffix.lower()
            if extension not in ALLOWED_EXTENSIONS:
                raise MusicLibraryError(f"不支持的音频格式：{extension or '无扩展名'}；支持 {', '.join(ALLOWED_EXTENSIONS)}")
            data = _decode_b64(item.get("data_b64") or item.get("data"))
            if not data:
                raise MusicLibraryError(f"音频文件为空：{original}")
            if len(data) > MAX_FILE_BYTES:
                raise MusicLibraryError(f"音频文件超过 {MAX_FILE_BYTES // (1024 * 1024)} MB：{original}")
            track_id = f"mus_{uuid.uuid4().hex[:12]}"
            filename = track_id + extension
            destination = directory / filename
            destination.write_bytes(data); written.append(destination)
            facts = probe_audio(destination)
            title = facts.get("meta_title") or Path(original).stem or "未命名音乐"
            if len(title) > 120:
                title = title[:120].rstrip()
            record = {
                "id": track_id, "title": title, "original_name": original[:200],
                "artist": facts.get("meta_artist") or "",
                "path": f"comic/music_library/{filename}",
                "bytes": len(data), "duration": facts.get("duration") or 0.0,
                "sample_rate": facts.get("sample_rate") or 0, "channels": facts.get("channels") or 0,
                "added_at": _now(), "source": "imported",
            }
            manifest.setdefault("tracks", []).append(record); created.append(record)
        save_manifest(project_dir, manifest)
        return created
    except Exception:
        for path in written:
            try: path.unlink()
            except OSError: pass
        raise


def delete_track(project_dir: Path, track_id: str) -> dict[str, Any] | None:
    manifest = load_manifest(project_dir)
    found = None; keep = []
    for item in manifest.get("tracks") or []:
        if isinstance(item, dict) and str(item.get("id")) == str(track_id):
            found = item
        else:
            keep.append(item)
    if found is None:
        return None
    manifest["tracks"] = keep; save_manifest(project_dir, manifest)
    candidate = (Path(project_dir) / str(found.get("path") or "")).resolve()
    root = library_dir(project_dir).resolve()
    try:
        candidate.relative_to(root); candidate.unlink()
    except (ValueError, OSError):
        pass
    return found


def decode_audio_mono(path: Path, sample_rate: int = 48000) -> np.ndarray:
    """Decode MP3/WAV/M4A/FLAC/OGG/OPUS to mono float32 with PyAV's resampler."""
    import av
    try:
        container = av.open(str(path))
    except Exception as exc:
        raise MusicLibraryError(f"无法打开音频文件：{path.name}（{type(exc).__name__}: {exc}）") from exc
    chunks: list[np.ndarray] = []
    try:
        if not container.streams.audio:
            raise MusicLibraryError(f"音频文件没有音频流：{path.name}")
        resampler = av.AudioResampler(format="fltp", layout="mono", rate=int(sample_rate))
        for frame in container.decode(container.streams.audio[0]):
            for resampled in resampler.resample(frame):
                chunks.append(resampled.to_ndarray().reshape(-1).astype(np.float32, copy=False))
        for resampled in resampler.resample(None):
            chunks.append(resampled.to_ndarray().reshape(-1).astype(np.float32, copy=False))
    finally:
        container.close()
    if not chunks:
        raise MusicLibraryError(f"音频解码结果为空：{path.name}")
    return np.concatenate(chunks).astype(np.float32, copy=False)


def loop_to_duration(audio: np.ndarray, sample_rate: int, duration: float) -> np.ndarray:
    """Loop a background track to timeline length, with gentle global fades."""
    n = max(1, int(round(float(duration) * sample_rate)))
    if audio is None or len(audio) == 0:
        return np.zeros(n, dtype=np.float32)
    if len(audio) < n:
        audio = np.tile(audio, int(np.ceil(n / max(1, len(audio)))))[:n]
    else:
        audio = audio[:n]
    env = np.ones(n, dtype=np.float32)
    fade_in = min(int(1.5 * sample_rate), n // 4)
    fade_out = min(int(2.0 * sample_rate), n // 4)
    if fade_in > 0:
        env[:fade_in] = np.linspace(0.0, 1.0, fade_in, endpoint=False, dtype=np.float32)
    if fade_out > 0:
        env[-fade_out:] = np.linspace(1.0, 0.0, fade_out, endpoint=False, dtype=np.float32)
    return (audio.astype(np.float32, copy=False) * env).astype(np.float32, copy=False)

