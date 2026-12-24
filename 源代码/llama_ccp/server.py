"""Auto-start a local llama-server for one CLI session, based on a small local AI service launcher.

Practical notes:
- The CPU backend is the default and reliable choice for local llama.cpp on ARM64.
- Keep the child's stdin pipe open: llama-server exits if stdin closes.
- Start with --parallel 1, --no-webui and --no-warmup, then wait for /health.
- Reuse an already healthy service instead of launching a second one.
Only a process spawned by this module is ever stopped by it.
"""

from __future__ import annotations

import atexit
import os
import re
import socket
import subprocess
import time
from pathlib import Path
from urllib.parse import urlparse

from .llm import LLMError, probe_server

_ANSI = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")


def _tail(path: Path, limit: int = 1800) -> str:
    try:
        with open(path, "rb") as handle:
            handle.seek(0, os.SEEK_END)
            size = handle.tell()
            handle.seek(max(0, size - limit))
            text = handle.read().decode("utf-8", errors="replace")
    except OSError:
        return ""
    lines = [_ANSI.sub("", line).strip() for line in text.splitlines()]
    lines = [line for line in lines if line]
    if not lines:
        return ""
    errors = [line for line in lines if re.search(r"error|failed|invalid|unable|cannot|denied|refused|not found|bind", line, re.I)]
    picked = errors[-2:] if errors else lines[-3:]
    return " | ".join(picked)[-500:]


class ManagedServer:
    """A llama-server child process started by this framework."""

    def __init__(self, proc: subprocess.Popen, log_path: Path, base_url: str):
        self.proc = proc
        self.log_path = log_path
        self.base_url = base_url
        self._stopped = False
        atexit.register(self.stop)

    def stop(self) -> None:
        if self._stopped:
            return
        self._stopped = True
        try:
            atexit.unregister(self.stop)
        except Exception:
            pass
        proc = self.proc
        if proc.poll() is None:
            try:
                proc.terminate()
            except OSError:
                pass
            try:
                proc.wait(timeout=8)
            except subprocess.TimeoutExpired:
                try:
                    proc.kill()
                    proc.wait(timeout=5)
                except Exception:
                    pass
        if proc.stdin is not None:
            try:
                proc.stdin.close()
            except OSError:
                pass


def _resolve_path(value: str, project_dir: Path) -> Path:
    path = Path(value).expanduser()
    if not path.is_absolute():
        path = project_dir / path
    return path.resolve()


def _port_in_use(host: str, port: int) -> bool:
    try:
        with socket.create_connection((host, port), timeout=0.6):
            return True
    except OSError:
        return False


def ensure_server(
    settings: dict,
    *,
    project_dir: str | Path,
    base_url_override: str | None = None,
    progress=None,
) -> ManagedServer | None:
    """Return a managed server if one was started, or None if an existing/external service is used."""
    emit = progress or (lambda message: None)
    cfg = settings["llm"]
    if base_url_override:
        return None
    if not cfg.get("auto_start"):
        return None
    base_url = str(cfg["base_url"]).strip().rstrip("/")
    parsed = urlparse(base_url)
    host = parsed.hostname or ""
    if parsed.scheme != "http" or host not in ("127.0.0.1", "localhost", "::1"):
        return None
    port = parsed.port or 80
    key = str(cfg.get("api_key") or os.environ.get(str(cfg.get("api_key_env") or ""), "") or "")
    ready, _ = probe_server(base_url, api_key=key, timeout=1.0)
    if ready:
        emit(f"已检测到运行中的模型服务：{base_url}")
        return None

    root = Path(project_dir).resolve()
    engine = _resolve_path(str(cfg["engine_path"]), root)
    model = _resolve_path(str(cfg["model_path"]), root)
    if not engine.is_file():
        raise LLMError(
            f"找不到本机 llama.cpp 引擎：{engine}。请在 settings.json 修改 llm.engine_path，"
            "或把 llm.auto_start 设为 false 并连接已运行的 OpenAI 兼容服务。"
        )
    if not model.is_file():
        raise LLMError(
            f"找不到 GGUF 模型文件：{model}。请在 settings.json 修改 llm.model_path，或关闭 llm.auto_start 后手动启动服务。"
        )
    connect_host = "127.0.0.1" if host == "localhost" else host
    if _port_in_use(connect_host, port):
        raise LLMError(
            f"本机端口 {port} 已被其他程序占用，但它没有返回 llama-server 的健康检查。"
            "请在 settings.json 换一个 llm.base_url 端口，或停止占用该端口的程序。"
        )

    server = cfg["server"]
    args = [
        str(engine),
        "--host", "127.0.0.1",
        "--port", str(port),
        "--model", str(model),
        "--alias", str(cfg.get("model") or "local-model"),
        "--ctx-size", str(server["ctx_size"]),
        "--threads", str(server["threads"]),
        "--parallel", str(server["parallel"]),
        *[str(item) for item in server.get("extra_args", [])],
    ]
    log_path = root / "llama-server.log"
    try:
        with open(log_path, "ab", buffering=0) as log_handle:
            log_handle.write(("\n=== llama-ccp start: " + " ".join(args) + " ===\n").encode("utf-8", errors="replace"))
            flags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
            proc = subprocess.Popen(
                args,
                stdin=subprocess.PIPE,  # keep open: llama-server may exit when stdin closes
                stdout=log_handle,
                stderr=subprocess.STDOUT,
                cwd=str(engine.parent),
                creationflags=flags,
            )
    except OSError as exc:
        raise LLMError(f"启动本机 llama-server 失败：{exc}") from exc
    # Parent's duplicate of the log handle is no longer needed; the child owns its copy.

    emit(f"正在启动本机模型（{model.name}，CPU 后端）…")
    started = time.monotonic()
    timeout = float(server["startup_timeout_seconds"])
    last_report = started
    while True:
        ready, _ = probe_server(base_url, api_key=key, timeout=1.0)
        if ready:
            emit(f"本机模型已就绪（用时 {time.monotonic() - started:.1f} 秒）：{base_url}")
            return ManagedServer(proc, log_path, base_url)
        if proc.poll() is not None:
            hint = _tail(log_path)
            raise LLMError(f"llama-server 启动失败（退出码 {proc.returncode}）{('：' + hint) if hint else ''}。日志：{log_path}")
        now = time.monotonic()
        if now - started > timeout:
            hint = _tail(log_path)
            try:
                proc.terminate()
                proc.wait(timeout=5)
            except Exception:
                pass
            raise LLMError(f"等待 llama-server 就绪超时（{timeout:.0f} 秒）{('：' + hint) if hint else ''}。日志：{log_path}")
        if now - last_report >= 5:
            last_report = now
            emit(f"正在加载模型，已等待 {now - started:.0f} 秒…")
        time.sleep(0.4)


def ensure_embedding_server(
    settings: dict,
    *,
    project_dir: str | Path,
    progress=None,
) -> ManagedServer | None:
    """Start/reuse the local CPU bge-m3 embedding llama-server (dedicated port 18092 by default)."""
    emit = progress or (lambda message: None)
    cfg = settings["embedding"]
    if not cfg.get("enabled") or not cfg.get("auto_start"):
        return None
    base_url = str(cfg["base_url"]).strip().rstrip("/")
    parsed = urlparse(base_url)
    host = parsed.hostname or ""
    if parsed.scheme != "http" or host not in ("127.0.0.1", "localhost", "::1"):
        return None
    port = parsed.port or 80
    key = str(cfg.get("api_key") or os.environ.get(str(cfg.get("api_key_env") or ""), "") or "")
    ready, _ = probe_server(base_url, api_key=key, timeout=1.0)
    if ready:
        emit(f"已检测到运行中的向量服务：{base_url}")
        return None
    root = Path(project_dir).resolve()
    engine = _resolve_path(str(cfg["engine_path"]), root)
    model = _resolve_path(str(cfg["model_path"]), root)
    if not engine.is_file():
        raise LLMError(f"找不到向量引擎：{engine}。请检查 settings.json 的 embedding.engine_path，或关闭 embedding.enabled。")
    if not model.is_file():
        raise LLMError(f"找不到向量/嵌入模型：{model}。请检查 settings.json 的 embedding.model_path。")
    connect_host = "127.0.0.1" if host == "localhost" else host
    if _port_in_use(connect_host, port):
        raise LLMError(
            f"本机端口 {port} 已被其他程序占用，但它没有返回 llama-server 的健康检查。请修改 embedding.base_url 的端口。"
        )
    emb_ctx = int(cfg.get("ctx_size") or 8192)
    pooling = str(cfg.get("pooling") or "cls").strip().lower()
    if pooling not in ("mean", "cls", "last", "rank", "none"):
        pooling = "cls"
    server_batch = min(2048, max(256, emb_ctx))
    args = [
        str(engine),
        "--host", "127.0.0.1",
        "--port", str(port),
        "--model", str(model),
        "--alias", str(cfg.get("model") or "bge-m3"),
        "--embedding", "--pooling", pooling,
        "--batch-size", str(server_batch), "--ubatch-size", str(server_batch),
        "--ctx-size", str(emb_ctx),
        "--threads", str(cfg["threads"]),
        "--parallel", "1",
        "--no-webui", "--no-warmup", "--log-colors", "off",
    ]
    log_path = root / "embedding-server.log"
    try:
        with open(log_path, "ab", buffering=0) as log_handle:
            log_handle.write(("\n=== llama-ccp embedding start: " + " ".join(args) + " ===\n").encode("utf-8", errors="replace"))
            flags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
            proc = subprocess.Popen(
                args,
                stdin=subprocess.PIPE,
                stdout=log_handle,
                stderr=subprocess.STDOUT,
                cwd=str(engine.parent),
                creationflags=flags,
            )
    except OSError as exc:
        raise LLMError(f"启动本地向量服务失败：{exc}") from exc
    emit(f"正在启动本机向量模型（{model.name}）…")
    started = time.monotonic()
    timeout = float(cfg["startup_timeout_seconds"])
    last_report = started
    while True:
        ready, _ = probe_server(base_url, api_key=key, timeout=1.0)
        if ready:
            emit(f"向量模型已就绪（用时 {time.monotonic() - started:.1f} 秒）：{base_url}")
            return ManagedServer(proc, log_path, base_url)
        if proc.poll() is not None:
            hint = _tail(log_path)
            raise LLMError(f"向量服务启动失败（退出码 {proc.returncode}）{('：' + hint) if hint else ''}。日志：{log_path}")
        now = time.monotonic()
        if now - started > timeout:
            hint = _tail(log_path)
            try:
                proc.terminate()
                proc.wait(timeout=5)
            except Exception:
                pass
            raise LLMError(f"等待向量服务就绪超时（{timeout:.0f} 秒）{('：' + hint) if hint else ''}。日志：{log_path}")
        if now - last_report >= 5:
            last_report = now
            emit(f"正在加载向量模型，已等待 {now - started:.0f} 秒…")
        time.sleep(0.4)
