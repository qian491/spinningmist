"""llama.cpp HTTP client: OpenAPI-compatible chat, raw completion, SSE streaming and timings."""

from __future__ import annotations

import json
import os
import re
import time
import urllib.error
import urllib.request
from typing import Any, Callable


class LLMError(RuntimeError):
    """A user-facing model/network error."""


_THINK_BLOCK = re.compile(r"<(think|thinking|reasoning)>.*?</\1>", re.IGNORECASE | re.DOTALL)
_FENCE = re.compile(r"^\s*```[a-zA-Z0-9_-]*\s*\n(.*?)\n\s*```\s*$", re.DOTALL)


def clean_model_text(text: Any) -> str:
    """Normalise model output: drop reasoning blocks, answer fences and outer whitespace."""
    if text is None:
        return ""
    if isinstance(text, list):
        text = "".join(part.get("text", "") if isinstance(part, dict) else str(part) for part in text)
    if not isinstance(text, str):
        text = str(text)
    text = text.replace("\r\n", "\n").replace("\r", "\n").strip()
    text = _THINK_BLOCK.sub("", text).strip()
    # Some reasoning models leave an unclosed opening tag when they run out of tokens.
    text = re.sub(r"^<(?:think|thinking|reasoning)>.*", "", text, flags=re.IGNORECASE | re.DOTALL).strip()
    match = _FENCE.match(text)
    if match:
        text = match.group(1).strip()
    return text.strip()


def _error_detail(exc: urllib.error.HTTPError) -> str:
    try:
        raw = exc.read().decode("utf-8", errors="replace")
        payload = json.loads(raw)
        error = payload.get("error", payload)
        if isinstance(error, dict):
            return str(error.get("message") or error)
        return str(error)
    except Exception:
        return str(exc)


def _chatml(messages: list[dict[str, str]]) -> str:
    parts = [f"<|im_start|>{message['role']}\n{message['content']}<|im_end|>\n" for message in messages]
    parts.append("<|im_start|>assistant\n")
    return "".join(parts)


def _metrics_from_parts(timings: Any, usage: Any) -> dict[str, Any]:
    timings = timings if isinstance(timings, dict) else {}
    usage = usage if isinstance(usage, dict) else {}
    result: dict[str, Any] = {}

    def pick(*values: Any) -> Any:
        for value in values:
            if isinstance(value, (int, float)) and not isinstance(value, bool):
                return value
        return None

    prompt_n = pick(timings.get("prompt_n"))
    cache_n = pick(timings.get("cache_n")) or 0
    prompt_total_from_timings = (prompt_n + cache_n) if prompt_n is not None else None
    prompt_candidates = [v for v in (prompt_total_from_timings, usage.get("prompt_tokens")) if isinstance(v, (int, float))]
    prompt_tokens = max(prompt_candidates) if prompt_candidates else None
    predicted_n = pick(timings.get("predicted_n"))
    completion_candidates = [v for v in (predicted_n, usage.get("completion_tokens")) if isinstance(v, (int, float))]
    completion_tokens = max(completion_candidates) if completion_candidates else None
    prompt_ms = pick(timings.get("prompt_ms"))
    predicted_ms = pick(timings.get("predicted_ms"))
    tps = pick(timings.get("predicted_per_second"))
    if prompt_tokens is not None:
        result["prompt_tokens"] = int(prompt_tokens)
    if completion_tokens is not None:
        result["completion_tokens"] = int(completion_tokens)
    if prompt_ms is not None:
        result["prompt_ms"] = round(float(prompt_ms), 2)
    if predicted_ms is not None:
        result["predicted_ms"] = round(float(predicted_ms), 2)
    if tps is not None:
        result["tokens_per_second"] = round(float(tps), 2)
    return result


def _finish_reason(data: Any) -> str:
    """Return the provider's stop reason so callers can detect length truncation."""
    if not isinstance(data, dict):
        return ""
    choices = data.get("choices")
    if isinstance(choices, list) and choices and isinstance(choices[0], dict):
        reason = choices[0].get("finish_reason")
        if isinstance(reason, str) and reason:
            return reason
    stop_type = data.get("stop_type")  # llama-server /completion
    if isinstance(stop_type, str) and stop_type:
        return {"limit": "length", "eos": "stop"}.get(stop_type, stop_type)
    for key in ("finish_reason", "done_reason"):
        reason = data.get(key)
        if isinstance(reason, str) and reason:
            return reason
    return ""


class _ThinkingStreamFilter:
    """Suppress <think>…</think> content in live token streams without breaking plain text."""

    def __init__(self) -> None:
        self.buffer = ""
        self.in_think = False
        self.at_start = True
        self.tags = ("<think>", "<thinking>", "<reasoning>")

    def feed(self, chunk: str) -> str:
        self.buffer += chunk
        out = ""
        while self.buffer:
            if self.in_think:
                match = re.search(r"</(?:think|thinking|reasoning)>", self.buffer, flags=re.IGNORECASE)
                if not match:
                    if len(self.buffer) > 24:
                        self.buffer = self.buffer[-24:]
                    break
                self.buffer = self.buffer[match.end():]
                self.in_think = False
                continue
            if self.at_start:
                stripped = self.buffer.lstrip()
                if not stripped:
                    self.buffer = ""
                    break
                if stripped.startswith("<"):
                    opening = re.match(r"<(think|thinking|reasoning)>", stripped, flags=re.IGNORECASE)
                    if opening:
                        self.buffer = stripped[opening.end():]
                        self.in_think = True
                        self.at_start = False
                        continue
                    if len(stripped) < 12 and any(tag.startswith(stripped.lower()) for tag in self.tags):
                        self.buffer = stripped
                        break
                self.buffer = stripped
                self.at_start = False
            out += self.buffer
            self.buffer = ""
            break
        return out

    def flush(self) -> str:
        if self.in_think:
            self.buffer = ""
            return ""
        out = self.buffer
        self.buffer = ""
        return out


class LlamaClient:
    """Talks to a running `llama-server` or any OpenAI-compatible endpoint."""

    supports_streaming = True

    def __init__(self, settings: dict[str, Any], base_url: str | None = None, api_key: str | None = None):
        cfg = dict(settings["llm"])
        self.cfg = cfg
        self.base_url = (base_url or cfg["base_url"]).strip().rstrip("/")
        if not self.base_url:
            raise LLMError("llm.base_url 不能为空")
        if api_key is not None:
            self.api_key = api_key
        elif cfg.get("api_key"):
            self.api_key = str(cfg["api_key"])
        elif cfg.get("api_key_env"):
            self.api_key = os.environ.get(str(cfg["api_key_env"]), "")
        else:
            self.api_key = ""
        self.timeout = float(cfg["timeout_seconds"])
        self.max_retries = int(cfg["max_retries"])
        self.model_name = str(cfg.get("model") or "local-model")
        self.last_metrics: dict[str, Any] = {}

    # ---- HTTP plumbing -------------------------------------------------
    def _headers(self, accept: str = "application/json") -> dict[str, str]:
        headers = {"Content-Type": "application/json", "Accept": accept}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        return headers

    def _request(self, method: str, url: str, payload: dict[str, Any] | None, timeout: float | None = None) -> Any:
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8") if payload is not None else None
        request = urllib.request.Request(url, data=data, headers=self._headers(), method=method)
        with urllib.request.urlopen(request, timeout=timeout or self.timeout) as response:
            raw = response.read().decode("utf-8", errors="replace")
        try:
            return json.loads(raw)
        except json.JSONDecodeError as exc:
            raise LLMError(f"模型服务返回的不是 JSON：{raw[:160]!r}") from exc

    def _post_with_retries(self, url: str, payload: dict[str, Any]) -> Any:
        attempts = self.max_retries + 1
        last_error: Exception | None = None
        for attempt in range(attempts):
            try:
                return self._request("POST", url, payload)
            except urllib.error.HTTPError as exc:
                detail = _error_detail(exc)
                last_error = LLMError(f"模型服务返回 HTTP {exc.code}：{detail}")
                if exc.code not in (429, 500, 502, 503, 504):
                    raise last_error from exc
            except (urllib.error.URLError, TimeoutError, ConnectionError, OSError) as exc:
                reason = getattr(exc, "reason", exc)
                last_error = LLMError(
                    f"连接模型服务失败（{self.base_url}）：{reason}。"
                    "请确认 llama-server 已启动、地址和端口与 settings.json 一致。"
                )
            if attempt + 1 < attempts:
                time.sleep(0.6 * (attempt + 1))
        assert last_error is not None
        raise last_error

    def _extract_text(self, data: Any, expect_completion: bool) -> str:
        if not isinstance(data, dict):
            raise LLMError(f"模型服务响应格式异常：{str(data)[:200]}")
        if expect_completion:
            if "content" in data:
                return clean_model_text(data["content"])
            if data.get("choices"):
                return clean_model_text(data["choices"][0].get("text", ""))
            raise LLMError(f"模型服务响应格式异常：{str(data)[:200]}")
        choices = data.get("choices")
        if not choices:
            if "content" in data:
                return clean_model_text(data["content"])
            raise LLMError(f"模型服务响应格式异常：{str(data)[:200]}")
        return clean_model_text(choices[0].get("message", {}).get("content"))

    # ---- streaming -----------------------------------------------------
    def _stream_with_retries(
        self,
        url: str,
        payload: dict[str, Any],
        *,
        expect_completion: bool,
        on_delta: Callable[[str], None],
    ) -> str:
        attempts = self.max_retries + 1
        last_error: Exception | None = None
        for attempt in range(attempts):
            emitted = False
            started = time.perf_counter()
            raw_text = ""
            metrics: dict[str, Any] = {}
            try:
                data_bytes = json.dumps(payload, ensure_ascii=False).encode("utf-8")
                request = urllib.request.Request(
                    url, data=data_bytes, headers=self._headers("text/event-stream"), method="POST"
                )
                with urllib.request.urlopen(request, timeout=self.timeout) as response:
                    content_type = (response.headers.get("Content-Type") or "").lower()
                    if "text/event-stream" not in content_type:
                        raw_body = response.read().decode("utf-8", errors="replace")
                        try:
                            data = json.loads(raw_body)
                        except json.JSONDecodeError as exc:
                            raise LLMError(f"模型服务返回的不是 JSON：{raw_body[:160]!r}") from exc
                        if isinstance(data, dict) and data.get("error"):
                            error = data["error"]
                            raise LLMError(str(error.get("message", error) if isinstance(error, dict) else error))
                        text = self._extract_text(data, expect_completion)
                        if text:
                            on_delta(text)
                            emitted = True
                            raw_text = text
                        metrics = _metrics_from_parts(data.get("timings"), data.get("usage"))
                        finish_reason = _finish_reason(data)
                        if finish_reason:
                            metrics["finish_reason"] = finish_reason
                        self.last_metrics = {**metrics, "wall_ms": round((time.perf_counter() - started) * 1000, 2)}
                        return text
                    for raw_line in response:
                        line = raw_line.decode("utf-8", errors="replace").strip()
                        if not line or line.startswith(":"):
                            continue
                        if line.startswith("data:"):
                            data_str = line[5:].strip()
                            if data_str == "[DONE]":
                                break
                            try:
                                event = json.loads(data_str)
                            except json.JSONDecodeError:
                                continue
                            if not isinstance(event, dict):
                                continue
                            if event.get("error"):
                                error = event["error"]
                                raise LLMError(str(error.get("message", error) if isinstance(error, dict) else error))
                            piece = ""
                            if expect_completion:
                                if isinstance(event.get("content"), str):
                                    piece = event["content"]
                                elif event.get("choices"):
                                    piece = str(event["choices"][0].get("text") or "")
                            else:
                                choices = event.get("choices") or []
                                if choices:
                                    delta = choices[0].get("delta") or {}
                                    content = delta.get("content")
                                    if content is None and "text" in choices[0]:
                                        content = choices[0].get("text")
                                    if isinstance(content, list):
                                        content = "".join(
                                            part.get("text", "") if isinstance(part, dict) else str(part) for part in content
                                        )
                                    if content:
                                        piece = str(content)
                            if piece:
                                raw_text += piece
                                emitted = True
                                on_delta(piece)
                            if event.get("timings") or event.get("usage"):
                                metrics.update(_metrics_from_parts(event.get("timings"), event.get("usage")))
                            finish_reason = _finish_reason(event)
                            if finish_reason:
                                metrics["finish_reason"] = finish_reason
                text = clean_model_text(raw_text)
                metrics["wall_ms"] = round((time.perf_counter() - started) * 1000, 2)
                self.last_metrics = metrics
                return text
            except urllib.error.HTTPError as exc:
                detail = _error_detail(exc)
                last_error = LLMError(f"模型服务返回 HTTP {exc.code}：{detail}")
                if emitted or exc.code not in (429, 500, 502, 503, 504):
                    raise last_error from exc
            except LLMError:
                raise
            except (urllib.error.URLError, TimeoutError, ConnectionError, OSError) as exc:
                reason = getattr(exc, "reason", exc)
                last_error = LLMError(
                    f"流式连接模型服务失败（{self.base_url}）：{reason}。"
                    "请确认 llama-server 已启动、地址和端口与 settings.json 一致。"
                )
                if emitted:
                    raise last_error from exc
            if attempt + 1 < attempts:
                time.sleep(0.6 * (attempt + 1))
        assert last_error is not None
        raise last_error

    # ---- generation ----------------------------------------------------
    def chat(
        self,
        messages: list[dict[str, str]],
        *,
        purpose: str,
        temperature: float | None = None,
        max_tokens: int | None = None,
        on_token: Callable[[str], None] | None = None,
    ) -> str:
        self.last_metrics = {}
        started = time.perf_counter()
        cfg = self.cfg
        temperature = float(cfg["temperature"] if temperature is None else temperature)
        max_tokens = int(cfg["max_tokens"][purpose] if max_tokens is None else max_tokens)
        completion_mode = cfg["mode"] == "completion"

        if completion_mode:
            url = self.base_url + "/completion"
            payload: dict[str, Any] = {
                "prompt": _chatml(messages),
                "n_predict": max_tokens,
                "temperature": temperature,
                "top_p": cfg["top_p"],
                "top_k": cfg["top_k"],
                "min_p": cfg["min_p"],
                "repeat_penalty": cfg["repeat_penalty"],
                "stop": ["<|im_end|>", "<|endoftext|>"],
                "stream": False,
            }
        else:
            url = self.base_url + "/chat/completions"
            payload = {
                "model": cfg.get("model") or "local-model",
                "messages": messages,
                "temperature": temperature,
                "top_p": cfg["top_p"],
                "top_k": cfg["top_k"],
                "min_p": cfg["min_p"],
                "repeat_penalty": cfg["repeat_penalty"],
                "max_tokens": max_tokens,
                "stream": False,
            }
        payload.update(cfg.get("extra_body") or {})

        if on_token is not None:
            payload["stream"] = True
            stream_filter = _ThinkingStreamFilter()
            filtered_text = ""

            def forward(piece: str) -> None:
                nonlocal filtered_text
                visible = stream_filter.feed(piece)
                if visible:
                    filtered_text += visible
                    on_token(visible)

            text = self._stream_with_retries(url, payload, expect_completion=completion_mode, on_delta=forward)
            tail = stream_filter.flush()
            if tail:
                on_token(tail)
            # Reasoning-only replies produce no visible prose.
            if not text and not filtered_text.strip():
                self.last_metrics = getattr(self, "last_metrics", {})
            return text

        data = self._post_with_retries(url, payload)
        if isinstance(data, dict) and data.get("error"):
            error = data["error"]
            raise LLMError(str(error.get("message", error) if isinstance(error, dict) else error))
        text = self._extract_text(data, completion_mode)
        metrics = _metrics_from_parts(data.get("timings"), data.get("usage"))
        finish_reason = _finish_reason(data)
        if finish_reason:
            metrics["finish_reason"] = finish_reason
        metrics["wall_ms"] = round((time.perf_counter() - started) * 1000, 2)
        self.last_metrics = metrics
        if not text and not completion_mode:
            message = (data.get("choices") or [{}])[0].get("message", {}) if isinstance(data, dict) else {}
            if message.get("reasoning_content"):
                raise LLMError(
                    "模型只返回了思考过程，没有最终正文。若是 Qwen3 等混合推理模型，"
                    '可在 settings.json 的 llm.extra_body 中加入 {"chat_template_kwargs": {"enable_thinking": false}}，'
                    "或改用非推理模型。"
                )
        return text


def health_url(base_url: str) -> str:
    base = base_url.strip().rstrip("/")
    if base.endswith("/v1"):
        base = base[:-3]
    return base + "/health"


def probe_server(base_url: str, api_key: str = "", timeout: float = 4.0) -> tuple[bool, str]:
    """Best-effort health check used by `novel.py check` and server auto-start."""
    url = health_url(base_url)
    headers = {"Accept": "application/json"}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
    request = urllib.request.Request(url, headers=headers, method="GET")
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            raw = response.read().decode("utf-8", errors="replace")
            try:
                payload = json.loads(raw)
            except json.JSONDecodeError:
                payload = {"status": raw[:80]}
            status = payload.get("status", "ok") if isinstance(payload, dict) else "ok"
            return True, f"llama-server 可达（{url}，status={status}）"
    except urllib.error.HTTPError as exc:
        if exc.code == 503:
            return False, "llama-server 正在加载模型（HTTP 503），请稍等片刻再试"
        return False, f"模型服务返回 HTTP {exc.code}：{_error_detail(exc)}"
    except (urllib.error.URLError, TimeoutError, ConnectionError, OSError) as exc:
        reason = getattr(exc, "reason", exc)
        return False, f"无法连接 {url}：{reason}"
