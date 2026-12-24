#!/usr/bin/env python3
"""Download a small local GGUF model (resumable, multi-connection) from the CLI.

The same ModelDownloadManager powers the in-app “模型中心 → 小模型下载”.
Usage: python tools/download_small_model.py --list | --preset qwen25-05b
"""

from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from llama_ccp.model_hub import SMALL_MODEL_PRESETS, ModelDownloadManager


def main() -> int:
    parser = argparse.ArgumentParser(description="下载 llama-ccp 内置的小模型（hf-mirror，可断点续传）")
    parser.add_argument("--preset", default="qwen25-05b", help="模型预设 id：" + "、".join(p["id"] for p in SMALL_MODEL_PRESETS))
    parser.add_argument("--list", action="store_true")
    args = parser.parse_args()
    if args.list:
        for preset in SMALL_MODEL_PRESETS:
            role = "嵌入/向量" if preset.get("role") == "embedding" else "生成/对话"
            print(f"[{role}] {preset['id']:20} {preset['name']:30} {preset['size_bytes']/1024/1024:7.1f} MB  {preset['description']}")
        return 0
    manager = ModelDownloadManager(ROOT / "models")
    try:
        snapshot = manager.start(args.preset)
    except ValueError as exc:
        print(f"[出错] {exc}", file=sys.stderr)
        return 1
    print(f"开始下载 {snapshot['name']} → {snapshot['path']}（可随时 Ctrl+C 暂停，下次继续续传）")
    try:
        while True:
            job = manager.jobs[snapshot["job_id"]].snapshot()
            print(
                f"\r{job['status']:11} {job['progress_pct']:5.1f}%  {job['downloaded_bytes']/1024/1024:7.1f}/{job['total_bytes']/1024/1024:.1f} MB  "
                f"{job['speed_bps']/1024/1024:5.2f} MB/s  ETA {job['eta_seconds'] if job['eta_seconds'] is not None else '—'}s   ",
                end="",
                flush=True,
            )
            if job["status"] == "completed":
                print(f"\n[完成] {job['path']}")
                return 0
            if job["status"] in ("error", "cancelled"):
                print(f"\n[失败] {job['error'] or job['status']}")
                return 1
            time.sleep(1.0)
    except KeyboardInterrupt:
        print("\n暂停中，保存分块进度…")
        manager.cancel(snapshot["job_id"])
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
