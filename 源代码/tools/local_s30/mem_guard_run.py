"""Launch a command under a simple available-memory guard.

If physical memory available (psutil) falls below --min-available-gb, kill the
whole process tree. This is deliberately used for minimal experiments after the
earlier memory-pressure incident.
"""
from __future__ import annotations

import argparse
import subprocess
import sys
import time

import psutil


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--min-available-gb", type=float, default=2.0)
    ap.add_argument("--poll-seconds", type=float, default=0.25)
    ap.add_argument("--below-normal", action=argparse.BooleanOptionalAction, default=True,
                    help="lower child process priority so the desktop stays responsive (default: on)")
    ap.add_argument("--max-cpu-percent", type=float, default=0.0,
                    help="kill child when system-wide CPU stays above this for --cpu-sustain-seconds (0=off)")
    ap.add_argument("--cpu-sustain-seconds", type=float, default=3.0)
    ap.add_argument("command", nargs=argparse.REMAINDER)
    args = ap.parse_args()
    cmd = args.command
    if cmd and cmd[0] == "--":
        cmd = cmd[1:]
    if not cmd:
        print("usage: mem_guard_run.py --min-available-gb 2 -- <command...>", file=sys.stderr)
        return 2
    started = time.time()
    # Windows CreateProcess flag BELOW_NORMAL_PRIORITY_CLASS (0x4000) must be
    # supplied at creation; changing it after spawn is denied (AccessDenied).
    creationflags = 0x4000 if (args.below_normal and sys.platform == "win32") else 0
    proc = subprocess.Popen(cmd, creationflags=creationflags)
    peak_rss = 0
    min_avail_gb = 1e9
    killed = False
    killed_by_cpu = False
    peak_cpu = 0.0
    cpu_high_since = None
    psutil.cpu_percent(interval=None)  # prime the sampler
    try:
        while proc.poll() is None:
            try:
                root = psutil.Process(proc.pid)
                rss = root.memory_info().rss + sum(c.memory_info().rss for c in root.children(recursive=True))
            except psutil.Error:
                rss = 0
            peak_rss = max(peak_rss, rss)
            avail_gb = psutil.virtual_memory().available / 1024**3
            min_avail_gb = min(min_avail_gb, avail_gb)
            cpu_pct = psutil.cpu_percent(interval=None)
            peak_cpu = max(peak_cpu, cpu_pct)
            if args.max_cpu_percent > 0 and cpu_pct > args.max_cpu_percent:
                if cpu_high_since is None:
                    cpu_high_since = time.time()
                elif time.time() - cpu_high_since >= args.cpu_sustain_seconds:
                    killed_by_cpu = True
                    print(f"CPU_GUARD: system CPU {cpu_pct:.1f}% > {args.max_cpu_percent}% for {args.cpu_sustain_seconds}s; terminating child", flush=True)
                    try:
                        for c in psutil.Process(proc.pid).children(recursive=True):
                            c.kill()
                    except psutil.Error:
                        pass
                    proc.kill()
                    break
            else:
                cpu_high_since = None
            if avail_gb < args.min_available_gb:
                killed = True
                print(f"GUARD: available={avail_gb:.2f}GB below {args.min_available_gb}GB; terminating child", flush=True)
                try:
                    for c in psutil.Process(proc.pid).children(recursive=True):
                        c.kill()
                except psutil.Error:
                    pass
                proc.kill()
                break
            time.sleep(args.poll_seconds)
        code = proc.wait(timeout=30)
    except Exception:
        proc.kill()
        raise
    print(f"GUARD_RESULT exit={code} killed_by_guard={killed} killed_by_cpu_guard={killed_by_cpu} peak_system_cpu_pct={peak_cpu:.1f} peak_rss_MB={peak_rss/1024**2:.1f} min_available_GiB={min_avail_gb:.2f} seconds={time.time()-started:.1f}", flush=True)
    if killed or killed_by_cpu:
        return 124
    return code


if __name__ == "__main__":
    raise SystemExit(main())
