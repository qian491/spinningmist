"""Repeatable read-path benchmark: python tools/benchmark_api.py --project spinning_mist_04.

Warm = consecutive reads with no intervening writes; cold = first read after TTL.
Reports medians/min/max in milliseconds and response bytes. No model calls are made.
"""
from __future__ import annotations

import argparse
import json
import statistics
import time
import urllib.request
from pathlib import Path


def _get(url: str) -> bytes:
    with urllib.request.urlopen(url, timeout=30) as response:
        return response.read()


def _timed(url: str) -> tuple[float, int]:
    start = time.perf_counter()
    body = _get(url)
    return (time.perf_counter() - start) * 1000.0, len(body)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--base", default="http://127.0.0.1:8765")
    parser.add_argument("--project", default="spinning_mist_04")
    parser.add_argument("--samples", type=int, default=10)
    parser.add_argument("--gap", type=float, default=0.45, help="seconds between samples")
    parser.add_argument("--out", default="build/api-benchmark.json")
    args = parser.parse_args()
    paths = [
        f"/api/projects/{args.project}",
        f"/api/projects/{args.project}/shorthand",
        f"/api/projects/{args.project}/comic",
        "/api/projects",
    ]
    report = {}
    for path in paths:
        url = args.base.rstrip("/") + path
        _, size = _timed(url)  # warm the cache / JIT-independent state
        samples = []
        for _ in range(args.samples):
            if args.gap:
                time.sleep(args.gap)
            ms, size = _timed(url)
            samples.append(ms)
        report[path] = {
            "median_ms": round(statistics.median(samples), 3),
            "min_ms": round(min(samples), 3),
            "max_ms": round(max(samples), 3),
            "bytes": size,
            "samples_ms": [round(value, 3) for value in samples],
        }
        print(f"{path}: median {report[path]['median_ms']} ms, {size} bytes")
    Path(args.out).parent.mkdir(parents=True, exist_ok=True)
    Path(args.out).write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
