"""Bridge from Spinning Mist web jobs to the local 30-step DirectML See-through pipeline.

The heavy pipeline lives in the challenge workspace (build/local_s30_generate_psd.py)
because it needs the DirectML venv, Q5_1 GGUF weights and the dense weight cache.
This module only resolves the tool paths and runs it with the proper interpreter.
"""
from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

DEFAULT_S30_TOOLS = Path(r"D:\Users\ASUS\Desktop\新建文件夹\build")


def tools_dir() -> Path:
    return Path(os.environ.get("LLAMA_CCP_S30_TOOLS", str(DEFAULT_S30_TOOLS)))


def work_dir_for(slug: str) -> Path:
    """Intermediate files live beside the tools: the DirectML venv's Python can write there."""
    return tools_dir() / "spinning_mist_work" / slug / "s30"


def generate_psd(*, source_path: Path, name: str, out_psd: Path, work_dir: Path,
                 steps: int = 30, resolution: int = 512, log_path: Path | None = None,
                 profile: str = "v2") -> Path:
    """Run local body+head 30-step See-through and write a semantic PSD.

    Resumable: existing step checkpoints/x0/decode files in work_dir are reused.
    Returns the PSD path or raises RuntimeError.
    """
    tools = tools_dir()
    script = tools / "local_s30_generate_psd.py"
    python = tools / "directml_venv" / "Scripts" / "python.exe"
    if not script.is_file():
        raise RuntimeError(f"本地30步 See-through 编排脚本不存在：{script}")
    if not python.is_file():
        raise RuntimeError(f"DirectML venv Python不存在：{python}")
    out_psd = Path(out_psd); work_dir = Path(work_dir)
    work_dir.mkdir(parents=True, exist_ok=True)
    temp_psd = work_dir / "out" / Path(out_psd).name
    temp_psd.parent.mkdir(parents=True, exist_ok=True)
    log_path = Path(log_path) if log_path else (work_dir / "s30_local.log")
    log_path.parent.mkdir(parents=True, exist_ok=True)
    cmd = [str(python), "-X", "utf8", str(script),
           "--source", str(source_path), "--name", str(name),
           "--out-psd", str(temp_psd), "--work-dir", str(work_dir),
           "--steps", str(steps), "--resolution", str(resolution), "--profile", profile]
    env = os.environ.copy(); env["PYTHONUTF8"] = "1"; env["PYTHONIOENCODING"] = "utf-8"
    with log_path.open("ab") as log:
        log.write(("\nS30_BRIDGE " + " ".join(cmd) + "\n").encode("utf-8", "replace")); log.flush()
        completed = subprocess.run(cmd, stdout=log, stderr=subprocess.STDOUT, env=env)
    if completed.returncode != 0:
        tail = log_path.read_text(encoding="utf-8", errors="replace")[-2000:]
        raise RuntimeError(f"本地30步See-through 失败（exit {completed.returncode}，日志 {log_path}）：\n{tail}")
    if not temp_psd.is_file():
        raise RuntimeError(f"本地30步See-through 结束但没有写出 PSD：{temp_psd}")
    out_psd.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(temp_psd, out_psd)
    return out_psd
