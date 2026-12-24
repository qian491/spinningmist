"""Discover local GGUF models for the model center (v0.4.8).

Scans a small, explicit set of directories (configured model paths, the
project ``models/`` directory and optional ``LLAMA_CCP_MODEL_DIRS``) and reads
lightweight GGUF header metadata without loading the weights.  No network and
no model is started here.
"""

from __future__ import annotations

import hashlib
import io
import json
import os
import re
import struct
from datetime import datetime
from pathlib import Path
from typing import Any, Iterable

_GGUF_MAGIC = b"GGUF"
_QUANT_RE = re.compile(r"(IQ\d+_[A-Z0-9_]+|Q\d+_K_[SML]|Q\d+_K|Q\d+_\d+|F16|BF16|F32|FP16)", re.I)
_PARAM_RE = re.compile(r"(?<![A-Za-z0-9])(\d+(?:\.\d+)?\s*[BM])(?![A-Za-z0-9])", re.I)
_EMBED_HINTS = ("bge", "embed", "text-embedding", "e5-", "gte-", "m3e", "bce-", "snowflake-arctic-embed")
_CHAT_HINTS = ("instruct", "chat", "llama", "qwen", "mistral", "gemma", "phi-", "deepseek", "glm", "yi-", "internlm")

# GGUF value type sizes (little-endian scalar types)
_SCALAR_SIZES = {0: 1, 1: 1, 2: 2, 3: 2, 4: 4, 5: 4, 6: 4, 7: 1, 10: 8, 11: 8, 12: 8}
_FILE_TYPES = {
    0: "F32", 1: "F16", 2: "Q4_0", 3: "Q4_1", 7: "Q8_0", 8: "Q5_0", 9: "Q5_1",
    10: "Q2_K", 11: "Q3_K_S", 12: "Q3_K_M", 13: "Q3_K_L", 14: "Q4_K_S", 15: "Q4_K_M",
    16: "Q5_K_S", 17: "Q5_K_M", 18: "Q6_K", 19: "IQ2_XXS", 20: "IQ2_XS", 21: "Q2_K_S",
    22: "IQ3_XS", 23: "IQ3_XXS", 24: "IQ1_S", 25: "IQ4_NL", 26: "IQ3_S", 27: "IQ3_M",
    28: "IQ2_S", 29: "IQ2_M", 30: "IQ4_XS", 31: "IQ1_M", 32: "BF16",
}


def _read_gguf_meta(path: Path, max_bytes: int = 3 * 1024 * 1024) -> dict[str, Any]:
    """Best-effort read of the leading GGUF metadata keys (never loads tensors)."""
    out: dict[str, Any] = {}
    try:
        with open(path, "rb") as handle:
            head = handle.read(4)
            if head != _GGUF_MAGIC:
                return out
            data = handle.read(max_bytes)
    except OSError:
        return out
    stream = io.BytesIO(data)

    def u32() -> int:
        return struct.unpack("<I", stream.read(4))[0]

    def u64() -> int:
        return struct.unpack("<Q", stream.read(8))[0]

    def read_str() -> str:
        length = u64()
        if length > 16 * 1024 * 1024:
            raise ValueError("string too large")
        return stream.read(length).decode("utf-8", "replace")

    def skip_value(value_type: int, depth: int = 0) -> None:
        if value_type in _SCALAR_SIZES:
            stream.seek(_SCALAR_SIZES[value_type], 1)
            return
        if value_type == 8:
            length = u64()
            stream.seek(length, 1)
            return
        if value_type == 9 and depth < 2:
            element_type = u32()
            count = u64()
            if element_type in _SCALAR_SIZES:
                stream.seek(_SCALAR_SIZES[element_type] * count, 1)
                return
            if element_type == 8:
                if count > 300000:
                    raise ValueError("huge string array")
                for _ in range(count):
                    length = u64()
                    stream.seek(length, 1)
                return
            if element_type == 9:
                for _ in range(count):
                    skip_value(9, depth + 1)
                return
        raise ValueError("unsupported gguf array")

    def read_value(value_type: int) -> Any:
        if value_type == 8:
            return read_str()
        if value_type in _SCALAR_SIZES:
            raw = stream.read(_SCALAR_SIZES[value_type])
            if len(raw) < _SCALAR_SIZES[value_type]:
                raise EOFError
            fmt = {0: "<B", 1: "<b", 2: "<H", 3: "<h", 4: "<I", 5: "<i", 6: "<f", 7: "<B", 10: "<Q", 11: "<q", 12: "<d"}[value_type]
            return struct.unpack(fmt, raw)[0]
        raise ValueError("array value")

    try:
        version = u32()
        tensor_count = u64()
        kv_count = u64()
    except Exception:
        return out
    if version not in (1, 2, 3) or kv_count > 100000:
        return out
    wanted_prefixes = ("general.", "tokenizer.ggml.model", "tokenizer.ggml.padding_token_id")
    for _ in range(int(kv_count)):
        try:
            key = read_str()
            value_type = u32()
            if key.startswith(wanted_prefixes) or key.endswith((".context_length", ".embedding_length", ".block_count", ".attention.head_count")):
                if value_type == 9:
                    skip_value(value_type)
                else:
                    out[key] = read_value(value_type)
            else:
                skip_value(value_type)
        except Exception:
            break
    return out


def _iso_time(ts: float | None = None) -> str:
    try:
        return datetime.fromtimestamp(ts if ts is not None else 0).astimezone().isoformat(timespec="seconds")
    except Exception:
        return ""


def _alias_for(stem: str) -> str:
    alias = re.sub(r"[^a-z0-9]+", "-", stem.lower()).strip("-")
    return (alias[:44].strip("-") or "local-model")


def describe_model(path: Path, *, source: str = "扫描目录", configured: dict[str, str] | None = None, preset_map: dict[str, str] | None = None) -> dict[str, Any]:
    path = Path(path).resolve()
    meta = _read_gguf_meta(path)
    stem = path.stem
    arch = str(meta.get("general.architecture") or "").strip()
    gguf_name = str(meta.get("general.name") or "").strip()
    label = gguf_name or stem
    lower = f"{path.name} {gguf_name} {arch}".lower()
    embedding_hint = any(token in lower for token in _EMBED_HINTS) or arch.lower() in ("bert", "nomic-bert", "mbert")
    chat_hint = any(token in lower for token in _CHAT_HINTS)
    if embedding_hint and not chat_hint:
        roles = ["embedding"]
    elif embedding_hint:
        roles = ["embedding"]
    else:
        roles = ["llm"]
    quant_match = _QUANT_RE.search(stem)
    quant = quant_match.group(1).upper() if quant_match else ""
    if not quant and isinstance(meta.get("general.file_type"), int):
        quant = _FILE_TYPES.get(int(meta["general.file_type"]), "")
    param_match = _PARAM_RE.search(stem.replace("_", " "))
    params = param_match.group(1).upper().replace(" ", "") if param_match else ""
    context_length = None
    embedding_length = None
    for key, value in meta.items():
        if key.endswith(".context_length") and isinstance(value, int) and value > 0:
            context_length = int(value)
        if key.endswith(".embedding_length") and isinstance(value, int) and value > 0:
            embedding_length = int(value)
    size_bytes = path.stat().st_size if path.exists() else 0
    configured = configured or {}
    configured_for: list[str] = []
    for role, configured_path in configured.items():
        try:
            if configured_path and Path(configured_path).expanduser().resolve() == path:
                configured_for.append(role)
        except Exception:
            continue
    preset_id = ""
    if preset_map:
        preset_id = preset_map.get(path.name, "")
    try:
        modified = _iso_time(path.stat().st_mtime)
    except OSError:
        modified = ""
    digest = hashlib.sha1(str(path).lower().encode("utf-8")).hexdigest()[:12]
    kind = "embedding" if roles == ["embedding"] else "chat"
    return {
        "id": "lm-" + digest,
        "name": label,
        "filename": path.name,
        "path": str(path),
        "size_bytes": size_bytes,
        "size_gb": round(size_bytes / (1024 ** 3), 2) if size_bytes else 0,
        "size_mb": round(size_bytes / (1024 ** 2), 1) if size_bytes else 0,
        "modified_at": modified,
        "quant": quant,
        "params": params,
        "architecture": arch,
        "context_length": context_length,
        "embedding_length": embedding_length,
        "kind": kind,
        "roles": roles,
        "role_label": "向量 / 嵌入模型" if kind == "embedding" else "生成 / 对话模型",
        "alias": _alias_for(stem),
        "source": source,
        "configured_for": configured_for,
        "preset_id": preset_id,
        "gguf_name": gguf_name,
    }


def collect_roots(
    *,
    configured_paths: Iterable[str | Path] = (),
    models_dir: str | Path | None = None,
    extra_dirs: Iterable[str | Path] = (),
    home: Path | None = None,
) -> list[dict[str, Any]]:
    """Build a de-duplicated, bounded list of directories to scan for .gguf files."""
    candidates: list[tuple[str, str]] = []
    for item in configured_paths:
        try:
            path = Path(str(item)).expanduser()
            if path.is_file():
                path = path.parent
            candidates.append((str(path), "已配置模型目录"))
        except Exception:
            continue
    env_dirs = [part.strip() for part in str(os.environ.get("LLAMA_CCP_MODEL_DIRS") or "").split(os.pathsep) if part.strip()]
    for item in env_dirs:
        candidates.append((str(Path(item).expanduser()), "LLAMA_CCP_MODEL_DIRS"))
    for item in extra_dirs:
        candidates.append((str(Path(item).expanduser()), "已发现模型目录"))
    if models_dir:
        candidates.append((str(Path(models_dir)), "项目 models/ 目录"))
    home_dir = Path(home) if home is not None else Path.home()
    for guess in (home_dir / "models", home_dir / ".cache" / "llama.cpp", home_dir / "llama.cpp" / "models"):
        candidates.append((str(guess), "用户模型目录"))
    seen: set[str] = set()
    roots: list[dict[str, Any]] = []
    for raw, label in candidates:
        try:
            resolved = Path(raw).expanduser().resolve()
        except Exception:
            continue
        key = str(resolved).lower()
        if key in seen:
            continue
        seen.add(key)
        roots.append({"path": str(resolved), "label": label, "exists": resolved.is_dir()})
    return roots


def scan_roots(roots: Iterable[dict[str, Any]], *, max_depth: int = 3, limit: int = 300, configured: dict[str, str] | None = None, preset_map: dict[str, str] | None = None) -> list[dict[str, Any]]:
    """Walk the scan roots for *.gguf files (depth limited) and describe each model."""
    skip_dirs = {".git", "node_modules", "__pycache__", ".cache", "dist", "dist-installer", "build"}
    found: list[tuple[Path, str]] = []
    seen: set[str] = set()
    for root in roots:
        base = Path(str(root.get("path") or ""))
        if not root.get("exists") or not base.is_dir():
            continue
        root_depth = len(base.parts)
        for current, dirs, files in os.walk(base):
            current_path = Path(current)
            depth = len(current_path.parts) - root_depth
            dirs[:] = [d for d in dirs if d not in skip_dirs and not d.startswith(".")]
            if depth >= max_depth:
                dirs[:] = []
            for filename in files:
                if not filename.lower().endswith(".gguf"):
                    continue
                candidate = (current_path / filename).resolve()
                key = str(candidate).lower()
                if key in seen:
                    continue
                seen.add(key)
                found.append((candidate, str(root.get("label") or "扫描目录")))
                if len(found) >= limit:
                    break
            if len(found) >= limit:
                break
        if len(found) >= limit:
            break
    models: list[dict[str, Any]] = []
    for path, source in found:
        try:
            models.append(describe_model(path, source=source, configured=configured, preset_map=preset_map))
        except Exception:
            continue

    def sort_key(item: dict[str, Any]):
        configured_rank = 0 if item.get("configured_for") else 1
        kind_rank = 0 if item.get("kind") == "chat" else 1
        return (configured_rank, kind_rank, str(item.get("filename") or "").lower())

    models.sort(key=sort_key)
    return models
