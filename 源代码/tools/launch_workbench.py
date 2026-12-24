#!/usr/bin/env python3
"""Friendly launcher used by the double-click batch file on Windows."""

from __future__ import annotations

import argparse
import json
import os
import socket
import sys
import time
import urllib.request
import webbrowser
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def _workbench_alive(host: str, port: int) -> bool:
    try:
        request = urllib.request.Request(
            f"http://{host}:{port}/api/projects", headers={"Accept": "application/json"}
        )
        with urllib.request.urlopen(request, timeout=1.2) as response:
            if response.status != 200:
                return False
            payload = json.loads(response.read().decode("utf-8"))
            return isinstance(payload, dict) and isinstance(payload.get("projects"), list)
    except Exception:
        return False


def _port_free(host: str, port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.settimeout(0.4)
        try:
            sock.bind((host, port))
            return True
        except OSError:
            return False


def _pick_project(requested: str | None) -> Path | None:
    if requested:
        candidate = Path(requested).expanduser()
        if not candidate.is_absolute():
            candidate = ROOT / candidate
        return candidate.resolve() if candidate.is_dir() else None
    preferred = ROOT / "projects" / "spinning_mist_01"
    if not preferred.is_dir():
        preferred = ROOT / "projects" / "auto_vector_demo"
    if preferred.is_dir():
        return preferred.resolve()
    projects_root = ROOT / "projects"
    if projects_root.is_dir():
        for child in sorted(projects_root.iterdir(), key=lambda item: item.name.lower()):
            if child.is_dir() and (child / "world.json").is_file() and (child / "characters.json").is_file():
                return child.resolve()
    return None


def main() -> int:
    os.chdir(ROOT)
    parser = argparse.ArgumentParser(description="Spinning Mist（llama-ccp）启动器")
    parser.add_argument("--project", default=None, help="要打开的项目（默认 projects/spinning_mist_01，否则 projects 下第一个）")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--no-browser", action="store_true", help="只启动服务，不自动打开浏览器")
    parser.add_argument("--web", action="store_true", help="兼容批处理：强制使用浏览器版（批处理已跳过桌面版）")
    args = parser.parse_args()

    host = args.host
    port = args.port
    if _workbench_alive(host, port):
        url = f"http://{host}:{port}/"
        print(f"Spinning Mist 已经在运行：{url}")
        if args.no_browser:
            print("已检测到运行中的 Spinning Mist，无需重复启动。")
        else:
            print("已为你打开浏览器，无需重复启动。")
        if not args.no_browser:
            try:
                webbrowser.open(url)
            except Exception:
                pass
            time.sleep(1.0)
        return 0

    if not _port_free(host, port):
        # Port occupied by some unrelated program: choose the next free port automatically.
        original = port
        for candidate in range(original + 1, original + 30):
            if _workbench_alive(host, candidate):
                url = f"http://{host}:{candidate}/"
                print(f"端口 {original} 被其他程序占用；发现 Spinning Mist 已在 {url} 运行。")
                if not args.no_browser:
                    try:
                        webbrowser.open(url)
                    except Exception:
                        pass
                    time.sleep(1.0)
                return 0
            if _port_free(host, candidate):
                port = candidate
                print(f"提示：端口 {original} 被其他程序占用，自动改用端口 {port}。")
                break
        else:
            print(f"[启动失败] 端口 {original} 及其后 29 个端口都被占用，请关闭占用程序后重试。")
            return 1

    project = _pick_project(args.project)
    if project is None:
        print("[启动失败] 找不到小说项目。请确认运行的是本文件夹里的启动程序，且 projects 下存在项目。")
        return 1

    print("=" * 58)
    print("  Spinning Mist · 本地小说工作台（llama-ccp）")
    print("=" * 58)
    print(f"项目：{project.name}")
    print(f"界面：http://{host}:{port}/")
    print()
    print("应用启动时不加载本地模型（llama.cpp / bge-m3），界面会立即打开。")
    print("首次生成、模型检查或点击“启动本地模型”时按需加载（约 10–15 秒）。")
    print("就绪后会自动打开浏览器。")
    print("使用期间请保持此窗口打开；按 Ctrl+C 或关闭窗口会停止界面并释放模型。")
    print()

    from llama_ccp.web import run_ui_server

    ui_args = argparse.Namespace(
        project=str(project),
        host=host,
        port=port,
        base_url=None,
        no_auto_start=True,
        auto_start=False,
        no_open=args.no_browser,
    )
    try:
        return run_ui_server(ui_args)
    except KeyboardInterrupt:
        print("\n已停止，模型进程已释放。")
        return 0
    except Exception as exc:
        print()
        print(f"[启动失败] {exc}")
        print("常见原因：模型文件路径变化、端口被占用，或本地模型服务未能加载。")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
