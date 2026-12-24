"""OpenAI-compatible embedding client for the local bge-m3 llama-server."""

from __future__ import annotations

import json
import os
import time
import urllib.error
import urllib.request
from typing import Any

from .llm import LLMError, _error_detail


class EmbeddingClient:
    supports_streaming = False

    def __init__(self, settings: dict[str, Any], base_url: str | None = None, api_key: str | None = None):
        cfg = dict(settings["embedding"])
        self.cfg = cfg
        self.base_url = (base_url or cfg["base_url"]).strip().rstrip("/")
        if not self.base_url:
            raise LLMError("embedding.base_url 不能为空")
        if api_key is not None:
            self.api_key = api_key
        elif cfg.get("api_key"):
            self.api_key = str(cfg["api_key"])
        elif cfg.get("api_key_env"):
            self.api_key = os.environ.get(str(cfg["api_key_env"]), "")
        else:
            self.api_key = ""
        self.model_name = str(cfg.get("model") or "bge-m3")
        self.timeout = float(cfg["timeout_seconds"])
        self.batch_size = int(cfg.get("batch_size", 16))
        self.last_metrics: dict[str, Any] = {}

    def embed(self, texts: list[str]) -> list[list[float]]:
        if not texts:
            return []
        self.last_metrics = {}
        started = time.perf_counter()
        vectors: list[list[float]] = []
        tokens = 0
        url = self.base_url + "/embeddings"
        for offset in range(0, len(texts), self.batch_size):
            batch = [str(text) for text in texts[offset:offset + self.batch_size]]
            payload = {"model": self.model_name, "input": batch}
            headers = {"Content-Type": "application/json", "Accept": "application/json"}
            if self.api_key:
                headers["Authorization"] = f"Bearer {self.api_key}"
            data = None
            last_error: Exception | None = None
            for attempt in range(2):
                try:
                    request = urllib.request.Request(
                        url, data=json.dumps(payload, ensure_ascii=False).encode("utf-8"), headers=headers, method="POST"
                    )
                    with urllib.request.urlopen(request, timeout=self.timeout) as response:
                        data = json.loads(response.read().decode("utf-8", errors="replace"))
                    last_error = None
                    break
                except urllib.error.HTTPError as exc:
                    detail = _error_detail(exc)
                    last_error = LLMError(f"向量服务返回 HTTP {exc.code}：{detail}")
                    if exc.code not in (429, 500, 502, 503, 504):
                        break
                except (urllib.error.URLError, TimeoutError, ConnectionError, OSError) as exc:
                    reason = getattr(exc, "reason", exc)
                    last_error = LLMError(
                        f"连接向量服务失败（{self.base_url}）：{reason}。请检查 embedding 路径、端口或 bge-m3 服务。"
                    )
                if attempt == 0:
                    time.sleep(0.5)
            if last_error is not None:
                raise last_error
            if not isinstance(data, dict) or not isinstance(data.get("data"), list):
                raise LLMError(f"向量服务响应格式异常：{str(data)[:200]}")
            items = sorted(data["data"], key=lambda item: item.get("index", 0))
            if len(items) != len(batch):
                raise LLMError(f"向量服务返回了 {len(items)} 个向量，预期 {len(batch)} 个")
            for item in items:
                vector = item.get("embedding")
                if not isinstance(vector, list) or not vector or not all(isinstance(value, (int, float)) for value in vector):
                    raise LLMError("向量服务返回的 embedding 不是数字数组")
                vectors.append([float(value) for value in vector])
            usage = data.get("usage") or {}
            tokens += int(usage.get("prompt_tokens") or usage.get("total_tokens") or 0)
        self.last_metrics = {
            "prompt_tokens": tokens,
            "wall_ms": round((time.perf_counter() - started) * 1000, 2),
            "model": self.model_name,
        }
        return vectors


def cosine_similarity(a: list[float], b: list[float]) -> float:
    if not a or not b or len(a) != len(b):
        return 0.0
    dot = sum(x * y for x, y in zip(a, b))
    norm_a = sum(x * x for x in a) ** 0.5
    norm_b = sum(y * y for y in b) ** 0.5
    if norm_a == 0.0 or norm_b == 0.0:
        return 0.0
    return dot / (norm_a * norm_b)
