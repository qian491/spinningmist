#!/usr/bin/env python3
"""Resumable multi-chunk downloader used to fetch the local Qwen2.5-14B GGUF.

Only Python's standard library is used. Downloads range chunks into a preallocated
file, records completed chunks in a JSON state file, and verifies size + SHA-256
before publishing the final .gguf path.
"""

from __future__ import annotations

import argparse
import concurrent.futures
import hashlib
import json
import os
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path


def sha256_of(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        while True:
            block = handle.read(8 * 1024 * 1024)
            if not block:
                break
            digest.update(block)
    return digest.hexdigest()


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--url", required=True)
    parser.add_argument("--out", required=True)
    parser.add_argument("--sha256", required=True)
    parser.add_argument("--size", type=int, required=True)
    parser.add_argument("--chunk-mb", type=int, default=32)
    parser.add_argument("--workers", type=int, default=4)
    args = parser.parse_args()

    target = Path(args.out)
    target.parent.mkdir(parents=True, exist_ok=True)
    partial = target.with_suffix(target.suffix + ".download")
    state_path = target.with_suffix(target.suffix + ".download.json")
    expected_size = args.size
    chunk_size = args.chunk_mb * 1024 * 1024
    chunk_count = (expected_size + chunk_size - 1) // chunk_size

    def log(message: str) -> None:
        print(f"[{time.strftime('%H:%M:%S')}] {message}", flush=True)

    if target.exists():
        if target.stat().st_size == expected_size:
            log(f"final file exists ({expected_size} bytes); verifying sha256…")
            actual = sha256_of(target)
            if actual == args.sha256:
                log("SHA-256 OK; already complete")
                return 0
            log(f"sha256 mismatch: {actual}")
        else:
            log("existing final file has wrong size; leaving it untouched")
        return 2

    if state_path.exists():
        try:
            state = json.loads(state_path.read_text(encoding="utf-8"))
        except Exception:
            state = {}
    else:
        state = {}
    if state.get("size") != expected_size or state.get("chunk_size") != chunk_size or state.get("sha256") != args.sha256:
        state = {"size": expected_size, "chunk_size": chunk_size, "sha256": args.sha256, "done": []}
    done = set(int(item) for item in state.get("done", []))
    lock = threading.Lock()

    if not partial.exists() or partial.stat().st_size != expected_size:
        # A brand new partial file: remove an inconsistent old one and reset state.
        done.clear()
        with open(partial, "wb") as handle:
            handle.truncate(expected_size)
        state["done"] = []
        state_path.write_text(json.dumps(state), encoding="utf-8")

    def save_state() -> None:
        temp = state_path.with_suffix(state_path.suffix + ".tmp")
        temp.write_text(json.dumps(state), encoding="utf-8")
        os.replace(temp, state_path)

    def fetch_chunk(index: int) -> int:
        start = index * chunk_size
        end = min(expected_size, start + chunk_size) - 1
        expected_len = end - start + 1
        last_error: Exception | None = None
        for attempt in range(8):
            try:
                request = urllib.request.Request(
                    args.url,
                    headers={
                        "Range": f"bytes={start}-{end}",
                        "User-Agent": "Mozilla/5.0 (llama-ccp model downloader)",
                        "Accept-Encoding": "identity",
                    },
                )
                with urllib.request.urlopen(request, timeout=150) as response:
                    data = response.read()
                if len(data) != expected_len:
                    raise IOError(f"short read {len(data)} != {expected_len}")
                with open(partial, "r+b") as handle:
                    handle.seek(start)
                    handle.write(data)
                return index
            except Exception as exc:  # retry with backoff
                last_error = exc
                time.sleep(min(10, 1 + attempt * 1.5))
        raise RuntimeError(f"chunk {index} failed after retries: {last_error!r}")

    pending = [index for index in range(chunk_count) if index not in done]
    log(f"target={target} size={expected_size/1073741824:.2f}GiB chunks={chunk_count} pending={len(pending)} workers={args.workers}")
    started = time.monotonic()
    bytes_at_start = sum(
        (min(expected_size, (index + 1) * chunk_size) - index * chunk_size) for index in done
    )
    finished_chunks = len(done)
    stop_report = threading.Event()

    def report() -> None:
        while not stop_report.wait(20):
            with lock:
                current_done = len(state["done"]), list(state["done"])
            completed_bytes = sum(
                (min(expected_size, (index + 1) * chunk_size) - index * chunk_size) for index in current_done[1]
            )
            elapsed = time.monotonic() - started
            gained = completed_bytes - bytes_at_start
            speed = gained / elapsed if elapsed > 0 else 0
            remaining = expected_size - completed_bytes
            eta = remaining / speed if speed > 0 else -1
            log(
                f"progress {completed_bytes/1073741824:.2f}/{expected_size/1073741824:.2f}GiB "
                f"({100*completed_bytes/expected_size:.1f}%) speed={speed/1048576:.2f}MiB/s "
                f"elapsed={elapsed/60:.1f}min eta={eta/60:.1f}min"
            )

    reporter = threading.Thread(target=report, daemon=True)
    reporter.start()
    failed = False
    try:
        with concurrent.futures.ThreadPoolExecutor(max_workers=args.workers) as executor:
            futures = {executor.submit(fetch_chunk, index): index for index in pending}
            for future in concurrent.futures.as_completed(futures):
                index = future.result()
                with lock:
                    state["done"].append(index)
                    save_state()
                if len(state["done"]) % 10 == 0 or len(state["done"]) == chunk_count:
                    log(f"chunks {len(state['done'])}/{chunk_count}")
    except Exception as exc:
        failed = True
        log(f"ERROR: {exc}")
    finally:
        stop_report.set()
        reporter.join(timeout=2)

    if failed:
        return 1

    actual_size = partial.stat().st_size
    if actual_size != expected_size:
        log(f"size mismatch: {actual_size} != {expected_size}")
        return 1
    log("all chunks downloaded; verifying sha256 (may take a minute)…")
    actual = sha256_of(partial)
    if actual != args.sha256:
        log(f"SHA-256 mismatch: actual={actual} expected={args.sha256}")
        return 3
    log("SHA-256 OK; publishing final file")
    os.replace(partial, target)
    try:
        state_path.unlink()
    except OSError:
        pass
    log(f"DONE {target} ({target.stat().st_size} bytes) total elapsed={(time.monotonic()-started)/60:.1f}min")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
