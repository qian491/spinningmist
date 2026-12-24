"""Cloud model provider presets, local small-model catalog and resumable downloads."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import threading
import time
import urllib.error
import urllib.request
import uuid
from pathlib import Path
from typing import Any

# OpenAI-compatible providers. Keys are never stored here: the UI/API reads them
# from the named environment variable, or from the user's local settings.json.
PROVIDER_PRESETS: dict[str, dict[str, Any]] = {
    "deepseek": {
        "label": "DeepSeek 官方",
        "base_url": "https://api.deepseek.com/v1",
        "model": "deepseek-chat",
        "models": ["deepseek-chat", "deepseek-reasoner"],
        "api_key_env": "DEEPSEEK_API_KEY",
        "mode": "chat",
        "timeout_seconds": 180,
        "docs_url": "https://platform.deepseek.com/api_keys",
        "note": "DeepSeek V3 / R1，OpenAI 兼容接口；deepseek-chat 适合角色表演与旁白，deepseek-reasoner 适合导演构思。",
    },
    "openai": {
        "label": "OpenAI",
        "base_url": "https://api.openai.com/v1",
        "model": "gpt-4o-mini",
        "models": ["gpt-4o-mini", "gpt-4o", "gpt-4.1-mini"],
        "api_key_env": "OPENAI_API_KEY",
        "mode": "chat",
        "timeout_seconds": 180,
        "docs_url": "https://platform.openai.com/api-keys",
        "note": "需要可访问 api.openai.com 的网络环境与 OpenAI API Key。",
    },
    "siliconflow": {
        "label": "硅基流动 SiliconFlow",
        "base_url": "https://api.siliconflow.cn/v1",
        "model": "deepseek-ai/DeepSeek-V3",
        "models": ["deepseek-ai/DeepSeek-V3", "deepseek-ai/DeepSeek-R1", "Qwen/Qwen2.5-72B-Instruct"],
        "api_key_env": "SILICONFLOW_API_KEY",
        "mode": "chat",
        "timeout_seconds": 180,
        "docs_url": "https://cloud.siliconflow.cn/account/ak",
        "note": "国内可直连的 OpenAI 兼容网关，可选用 DeepSeek / Qwen 等模型。",
    },
    "dashscope": {
        "label": "阿里云百炼（通义千问）",
        "base_url": "https://dashscope.aliyuncs.com/compatible-mode/v1",
        "model": "qwen-plus",
        "models": ["qwen-plus", "qwen-max", "qwen-turbo"],
        "api_key_env": "DASHSCOPE_API_KEY",
        "mode": "chat",
        "timeout_seconds": 180,
        "docs_url": "https://bailian.console.aliyun.com/",
        "note": "百炼 OpenAI 兼容模式；适合作为导演/演员/旁白的另一家模型来源。",
    },
    "moonshot": {
        "label": "Kimi / Moonshot",
        "base_url": "https://api.moonshot.cn/v1",
        "model": "moonshot-v1-8k",
        "models": ["moonshot-v1-8k", "moonshot-v1-32k", "kimi-latest"],
        "api_key_env": "MOONSHOT_API_KEY",
        "mode": "chat",
        "timeout_seconds": 180,
        "docs_url": "https://platform.moonshot.cn/console/api-keys",
        "note": "Kimi 长上下文模型，OpenAI 兼容接口。",
    },
    "openrouter": {
        "label": "OpenRouter",
        "base_url": "https://openrouter.ai/api/v1",
        "model": "deepseek/deepseek-chat-v3-0324",
        "models": ["deepseek/deepseek-chat-v3-0324", "deepseek/deepseek-r1", "qwen/qwen-2.5-72b-instruct"],
        "api_key_env": "OPENROUTER_API_KEY",
        "mode": "chat",
        "timeout_seconds": 180,
        "docs_url": "https://openrouter.ai/keys",
        "note": "一个 Key 调多家模型；按模型计价，适合对比不同模型的演技。",
    },
    "openai_compatible": {
        "label": "自定义 OpenAI 兼容接口",
        "base_url": "",
        "model": "",
        "models": [],
        "api_key_env": "CUSTOM_LLM_API_KEY",
        "mode": "chat",
        "timeout_seconds": 180,
        "docs_url": "",
        "note": "任何提供 /chat/completions 的本地或云端服务：vLLM、Ollama、LM Studio、企业网关等。",
    },
}

PROVIDER_SECRET_ENV = "LLAMA_CCP_PROVIDER_KEYS"

# Small local GGUF models that fit comfortably on this 16GB machine. URLs verified
# against hf-mirror.com (China-friendly Hugging Face mirror); sizes are exact.
# Generation presets default to role="llm"; embedding presets set role="embedding"
# plus their preferred pooling / context size (used by llama-server --embedding).
SMALL_MODEL_PRESETS: list[dict[str, Any]] = [
    {
        "id": "qwen25-05b",
        "name": "Qwen2.5 0.5B Instruct",
        "alias": "qwen25-05b",
        "description": "最小可用中文模型（Q4_K_M，约 469MB），CPU 上也能较快响应；适合测试、短对白与小机器。",
        "filename": "qwen2.5-0.5b-instruct-q4_k_m.gguf",
        "size_bytes": 491400032,
        "license": "Apache-2.0",
        "source": "Qwen/Qwen2.5-0.5B-Instruct-GGUF",
        "url": "https://hf-mirror.com/Qwen/Qwen2.5-0.5B-Instruct-GGUF/resolve/main/qwen2.5-0.5b-instruct-q4_k_m.gguf",
        "ctx_size": 4096,
        "recommended_for": "快速试跑 / 低配设备 / 云端导演 + 本地小演员",
    },
    {
        "id": "llama32-1b",
        "name": "Llama 3.2 1B Instruct",
        "alias": "llama32-1b",
        "description": "Meta 小参数指令模型（Q4_K_M，约 770MB），英文更稳，中文可读；适合作为对照演员。",
        "filename": "Llama-3.2-1B-Instruct-Q4_K_M.gguf",
        "size_bytes": 807694464,
        "license": "Llama 3.2 Community License",
        "source": "bartowski/Llama-3.2-1B-Instruct-GGUF",
        "url": "https://hf-mirror.com/bartowski/Llama-3.2-1B-Instruct-GGUF/resolve/main/Llama-3.2-1B-Instruct-Q4_K_M.gguf",
        "ctx_size": 4096,
        "recommended_for": "多模型对照 / 短台词角色",
    },
    {
        "id": "qwen25-15b",
        "name": "Qwen2.5 1.5B Instruct",
        "alias": "qwen25-15b",
        "description": "中文能力更均衡的小模型（Q4_K_M，约 1.04GB），可承担一部分角色与导演工作。",
        "filename": "qwen2.5-1.5b-instruct-q4_k_m.gguf",
        "size_bytes": 1117320736,
        "license": "Apache-2.0",
        "source": "Qwen/Qwen2.5-1.5B-Instruct-GGUF",
        "url": "https://hf-mirror.com/Qwen/Qwen2.5-1.5B-Instruct-GGUF/resolve/main/qwen2.5-1.5b-instruct-q4_k_m.gguf",
        "ctx_size": 4096,
        "recommended_for": "主力小模型 / 离线长篇草稿",
    },
    # ---- embedding / vector-memory models (v0.5.0 download support) ----
    {
        "id": "bge-small-zh-q8",
        "role": "embedding",
        "name": "BGE Small 中文 v1.5（Q8_0）",
        "alias": "bge-small-zh-v15",
        "description": "超小中文嵌入模型（约 25.2MB，512 维，上下文 512）；下载最快，适合低配机器、快速补索引与测试长期记忆。",
        "filename": "bge-small-zh-v1.5-q8_0.gguf",
        "size_bytes": 26472640,
        "license": "MIT",
        "source": "CompendiumLabs/bge-small-zh-v1.5-gguf（BAAI/bge-small-zh-v1.5）",
        "url": "https://hf-mirror.com/CompendiumLabs/bge-small-zh-v1.5-gguf/resolve/main/bge-small-zh-v1.5-q8_0.gguf",
        "ctx_size": 512,
        "pooling": "cls",
        "embedding_dim": 512,
        "recommended_for": "最快下载 / 低配设备 / 中文短章记忆检索",
    },
    {
        "id": "nomic-embed-v15-q4",
        "role": "embedding",
        "name": "Nomic Embed Text v1.5（Q4_K_M）",
        "alias": "nomic-embed-v15",
        "description": "英文为主的小巧嵌入模型（约 80.2MB，768 维，上下文 8192）；英文小说/英文资料检索性价比高。",
        "filename": "nomic-embed-text-v1.5.Q4_K_M.gguf",
        "size_bytes": 84106624,
        "license": "Apache-2.0",
        "source": "nomic-ai/nomic-embed-text-v1.5-GGUF",
        "url": "https://hf-mirror.com/nomic-ai/nomic-embed-text-v1.5-GGUF/resolve/main/nomic-embed-text-v1.5.Q4_K_M.gguf",
        "ctx_size": 8192,
        "pooling": "mean",
        "embedding_dim": 768,
        "recommended_for": "英文作品 / 轻量长期记忆",
    },
    {
        "id": "bge-m3-q8",
        "role": "embedding",
        "name": "BGE-M3（Q8_0）",
        "alias": "bge-m3",
        "description": "中文/多语言嵌入主力（约 605.2MB，1024 维，上下文 8192）；本项目默认向量记忆模型，与 D:\\DeepSeek\\models\\bge-m3-Q8_0.gguf 为同一文件，已配置则无需重复下载。",
        "filename": "bge-m3-Q8_0.gguf",
        "size_bytes": 634553760,
        "license": "MIT",
        "source": "gpustack/bge-m3-GGUF（BAAI/bge-m3）",
        "url": "https://hf-mirror.com/gpustack/bge-m3-GGUF/resolve/main/bge-m3-Q8_0.gguf",
        "ctx_size": 8192,
        "pooling": "cls",
        "embedding_dim": 1024,
        "recommended_for": "中文长篇长期记忆 / 默认推荐",
    },
    {
        "id": "qwen3-embed-06b-q8",
        "role": "embedding",
        "name": "Qwen3 Embedding 0.6B（Q8_0）",
        "alias": "qwen3-embedding-06b",
        "description": "新一代多语言嵌入模型（约 609.5MB，1024 维，上下文 32768，运行时用 8192）；中英文及跨语言检索能力强，适合替换 bge-m3。",
        "filename": "Qwen3-Embedding-0.6B-Q8_0.gguf",
        "size_bytes": 639150592,
        "license": "Apache-2.0",
        "source": "Qwen/Qwen3-Embedding-0.6B-GGUF",
        "url": "https://hf-mirror.com/Qwen/Qwen3-Embedding-0.6B-GGUF/resolve/main/Qwen3-Embedding-0.6B-Q8_0.gguf",
        "ctx_size": 8192,
        "pooling": "last",
        "embedding_dim": 1024,
        "recommended_for": "多语言 / 更强语义检索（替代 bge-m3）",
    },
]


def preset_catalog() -> list[dict[str, Any]]:
    result = []
    for preset_id, preset in PROVIDER_PRESETS.items():
        item = {"id": preset_id, **preset}
        item["preset"] = True
        result.append(item)
    return result


def provider_llm_config(base_llm: dict[str, Any], name: str, profile: dict[str, Any]) -> dict[str, Any]:
    """Merge a provider profile over the project's primary llm config for LlamaClient."""
    cfg = json.loads(json.dumps(base_llm, ensure_ascii=False))
    preset = PROVIDER_PRESETS.get(name, {})
    cfg["mode"] = str(profile.get("mode") or "chat")
    cfg["base_url"] = str(profile.get("base_url") or preset.get("base_url") or "").strip().rstrip("/")
    cfg["model"] = str(profile.get("model") or preset.get("model") or "").strip()
    if not cfg["base_url"] or not cfg["model"]:
        raise ValueError(f"模型接口「{profile.get('label') or name}」缺少 base_url 或 model")
    env_name = str(profile.get("api_key_env") or preset.get("api_key_env") or "").strip()
    cfg["api_key_env"] = env_name
    cfg["api_key"] = str(profile.get("api_key") or "")
    if profile.get("timeout_seconds") is not None:
        cfg["timeout_seconds"] = profile["timeout_seconds"]
    elif preset.get("timeout_seconds"):
        cfg["timeout_seconds"] = preset["timeout_seconds"]
    for key in ("temperature", "top_p", "top_k", "min_p", "repeat_penalty", "max_retries"):
        if profile.get(key) is not None:
            cfg[key] = profile[key]
    if isinstance(profile.get("max_tokens"), dict):
        merged = dict(cfg.get("max_tokens") or {})
        merged.update({k: v for k, v in profile["max_tokens"].items() if isinstance(v, int) and v > 0})
        cfg["max_tokens"] = merged
    if isinstance(profile.get("extra_body"), dict):
        merged = dict(cfg.get("extra_body") or {})
        merged.update(profile["extra_body"])
        cfg["extra_body"] = merged
    cfg["prompt_format"] = "chatml"
    return cfg


def sanitize_provider(name: str, profile: dict[str, Any]) -> dict[str, Any]:
    """Public provider view: never return the raw API key."""
    preset = PROVIDER_PRESETS.get(name, {})
    env_name = str(profile.get("api_key_env") or preset.get("api_key_env") or "")
    has_key = bool(str(profile.get("api_key") or "").strip() or (env_name and os.environ.get(env_name)))
    return {
        "name": name,
        "label": str(profile.get("label") or preset.get("label") or name),
        "base_url": str(profile.get("base_url") or preset.get("base_url") or ""),
        "model": str(profile.get("model") or preset.get("model") or ""),
        "mode": str(profile.get("mode") or "chat"),
        "api_key_env": env_name,
        "has_api_key": has_key,
        "key_stored_locally": bool(str(profile.get("api_key") or "").strip()),
        "timeout_seconds": profile.get("timeout_seconds") or preset.get("timeout_seconds") or 180,
        "models": profile.get("models") or preset.get("models") or [],
        "docs_url": profile.get("docs_url") or preset.get("docs_url") or "",
        "note": profile.get("note") or preset.get("note") or "",
        "is_preset": name in PROVIDER_PRESETS,
    }


def _hash_file(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        while True:
            block = handle.read(4 * 1024 * 1024)
            if not block:
                break
            digest.update(block)
    return digest.hexdigest()


class ModelDownloadJob:
    def __init__(self, manager: "ModelDownloadManager", preset: dict[str, Any]):
        self.manager = manager
        self.id = uuid.uuid4().hex[:12]
        self.preset = dict(preset)
        self.preset_id = str(preset["id"])
        self.target = manager.models_dir / str(preset["filename"])
        self.part = self.target.with_suffix(self.target.suffix + ".part")
        self.meta_path = self.target.with_suffix(self.target.suffix + ".part.json")
        self.status = "queued"
        self.error = ""
        self.downloaded = 0
        self.total = int(preset.get("size_bytes") or 0)
        self.started_at = time.time()
        self.finished_at: float | None = None
        self._stop = threading.Event()
        self._lock = threading.Lock()
        self._thread: threading.Thread | None = None
        self._last_time = time.time()
        self._last_bytes = 0
        self._speed_bps = 0.0

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            downloaded, total, status, error = self.downloaded, self.total, self.status, self.error
            speed = self._speed_bps
        elapsed = max(0.0, time.time() - self.started_at)
        eta = int((total - downloaded) / speed) if speed > 100 and total > downloaded else None
        return {
            "job_id": self.id,
            "preset_id": self.preset_id,
            "role": self.preset.get("role", "llm"),
            "filename": self.preset["filename"],
            "name": self.preset["name"],
            "status": status,
            "downloaded_bytes": downloaded,
            "total_bytes": total,
            "progress_pct": round(min(100.0, 100.0 * downloaded / total), 1) if total > 0 else 0.0,
            "speed_bps": round(speed, 1),
            "eta_seconds": eta,
            "error": error,
            "path": str(self.target),
            "started_at": self.started_at,
            "finished_at": self.finished_at,
            "elapsed_seconds": round(elapsed, 1),
        }

    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self.status = "downloading"
        self.started_at = time.time()
        self._last_time = self.started_at
        self._last_bytes = self.downloaded
        self._thread = threading.Thread(target=self._run, name="llama-ccp-model-download", daemon=True)
        self._thread.start()

    def cancel(self) -> dict[str, Any]:
        self._stop.set()
        with self._lock:
            if self.status in ("downloading", "queued", "verifying"):
                self.status = "cancelled"
                self.finished_at = time.time()
        return self.snapshot()

    def _run(self) -> None:
        url = str(self.preset["url"])
        file_size = int(self.preset.get("size_bytes") or 0)
        target = self.target
        part = self.part
        target.parent.mkdir(parents=True, exist_ok=True)
        try:
            if target.exists() and target.stat().st_size == file_size:
                with open(target, "rb") as handle:
                    magic = handle.read(4)
                if magic == b"GGUF":
                    with self._lock:
                        self.downloaded = file_size
                        self.total = file_size
                        self.status = "completed"
                        self.finished_at = time.time()
                    return
            chunk_size = 8 * 1024 * 1024
            workers = 4
            # Discover / resume state and total size.
            meta = {"url": url, "size": file_size, "chunks": {}, "sha256": ""}
            if self.meta_path.exists() and part.exists():
                try:
                    loaded = json.loads(self.meta_path.read_text(encoding="utf-8"))
                    if isinstance(loaded, dict) and loaded.get("size") == file_size and isinstance(loaded.get("chunks"), dict):
                        meta = loaded
                except Exception:
                    meta = {"url": url, "size": file_size, "chunks": {}, "sha256": ""}
            if file_size <= 0:
                file_size = self._probe_size(url)
                meta["size"] = file_size
            if file_size <= 0:
                raise RuntimeError("无法获取模型文件大小")
            self.total = file_size
            if not part.exists():
                with open(part, "wb") as handle:
                    handle.truncate(file_size)
            chunks_total = (file_size + chunk_size - 1) // chunk_size
            with self._lock:
                self.downloaded = sum(int(v) for v in meta["chunks"].values())
            # Simple worker pool (threading) with a shared mutable timestamp container.
            last_save_box = [time.time()]
            pending = [i for i in range(chunks_total) if meta["chunks"].get(str(i)) != min(chunk_size, file_size - i * chunk_size)]
            errors: list[BaseException] = []

            def worker() -> None:
                while pending and not self._stop.is_set():
                    try:
                        index = pending.pop(0)
                    except IndexError:
                        break
                    start = index * chunk_size
                    end = min(file_size - 1, start + chunk_size - 1)
                    expected = end - start + 1
                    if meta["chunks"].get(str(index)) == expected:
                        continue
                    try:
                        req = urllib.request.Request(url, headers={"Range": f"bytes={start}-{end}", "User-Agent": "Mozilla/5.0 llama-ccp"})
                        with urllib.request.urlopen(req, timeout=90) as resp:
                            data = resp.read()
                        if len(data) != expected:
                            raise RuntimeError(f"分块 {index} 长度异常：{len(data)} != {expected}")
                        with self._lock:
                            with open(part, "r+b") as handle:
                                handle.seek(start)
                                handle.write(data)
                            meta["chunks"][str(index)] = expected
                            self.downloaded = sum(int(v) for v in meta["chunks"].values())
                            now = time.time()
                            if now - last_save_box[0] >= 1.5:
                                self.meta_path.write_text(json.dumps(meta), encoding="utf-8")
                                last_save_box[0] = now
                            elapsed = max(0.001, now - self._last_time)
                            self._speed_bps = (self.downloaded - self._last_bytes) / elapsed
                            self._last_time = now
                            self._last_bytes = self.downloaded
                    except BaseException as exc:  # noqa: BLE001
                        errors.append(exc)
            threads = [threading.Thread(target=worker, daemon=True) for _ in range(min(workers, max(1, len(pending))))]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join()
            if self._stop.is_set():
                self.meta_path.write_text(json.dumps(meta), encoding="utf-8")
                with self._lock:
                    self.status = "cancelled"
                    self.finished_at = time.time()
                return
            if errors:
                raise RuntimeError(str(errors[0]))
            with self._lock:
                self.status = "verifying"
                self.downloaded = file_size
            with open(part, "rb") as handle:
                magic = handle.read(4)
            if magic != b"GGUF":
                raise RuntimeError("下载完成但文件不是有效的 GGUF 模型（magic 校验失败）")
            if part.stat().st_size != file_size:
                raise RuntimeError("下载文件大小与预期不一致")
            os.replace(part, target)
            try:
                self.meta_path.unlink()
            except OSError:
                pass
            with self._lock:
                self.status = "completed"
                self.finished_at = time.time()
                self._speed_bps = 0.0
        except Exception as exc:  # noqa: BLE001
            with self._lock:
                self.status = "error"
                self.error = str(exc)
                self.finished_at = time.time()
            try:
                if part.exists():
                    self.meta_path.write_text(json.dumps(meta), encoding="utf-8")
            except Exception:
                pass

    @staticmethod
    def _probe_size(url: str) -> int:
        req = urllib.request.Request(url, method="HEAD", headers={"User-Agent": "Mozilla/5.0 llama-ccp"})
        with urllib.request.urlopen(req, timeout=30) as resp:
            value = resp.headers.get("Content-Length") or "0"
        return int(value)


class ModelDownloadManager:
    def __init__(self, models_dir: Path):
        self.models_dir = Path(models_dir)
        self.models_dir.mkdir(parents=True, exist_ok=True)
        self.jobs: dict[str, ModelDownloadJob] = {}
        self._lock = threading.Lock()

    def preset(self, preset_id: str) -> dict[str, Any] | None:
        return next((item for item in SMALL_MODEL_PRESETS if item["id"] == preset_id), None)

    def start(self, preset_id: str) -> dict[str, Any]:
        preset = self.preset(preset_id)
        if preset is None:
            raise ValueError("未知的小模型：" + str(preset_id))
        with self._lock:
            for job in self.jobs.values():
                if job.preset_id == preset_id and job.status in ("queued", "downloading", "verifying"):
                    return job.snapshot()
            target = self.models_dir / preset["filename"]
            if target.exists() and target.stat().st_size == preset["size_bytes"]:
                with open(target, "rb") as handle:
                    if handle.read(4) == b"GGUF":
                        job = ModelDownloadJob(self, preset)
                        job.downloaded = job.total = preset["size_bytes"]
                        job.status = "completed"
                        job.finished_at = time.time()
                        self.jobs[job.id] = job
                        return job.snapshot()
            job = ModelDownloadJob(self, preset)
            self.jobs[job.id] = job
            job.start()
            return job.snapshot()

    def cancel(self, job_id: str) -> dict[str, Any]:
        job = self.jobs.get(job_id)
        if job is None:
            raise ValueError("下载任务不存在")
        return job.cancel()

    def snapshot(self) -> dict[str, Any]:
        jobs = [job.snapshot() for job in self.jobs.values()]
        jobs.sort(key=lambda item: item.get("started_at") or 0, reverse=True)
        local_models = []
        for preset in SMALL_MODEL_PRESETS:
            path = self.models_dir / preset["filename"]
            available = path.exists() and path.stat().st_size == preset["size_bytes"]
            local_models.append({
                "preset_id": preset["id"],
                "name": preset["name"],
                "filename": preset["filename"],
                "path": str(path),
                "downloaded": available,
                "size_bytes": path.stat().st_size if path.exists() else 0,
                "expected_bytes": preset["size_bytes"],
                "ctx_size": preset["ctx_size"],
                "role": preset.get("role", "llm"),
                "pooling": preset.get("pooling", ""),
                "embedding_dim": preset.get("embedding_dim", 0),
            })
        return {"models_dir": str(self.models_dir), "presets": SMALL_MODEL_PRESETS, "jobs": jobs, "local_models": local_models}
