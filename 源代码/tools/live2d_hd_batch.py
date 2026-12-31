"""Convenience launcher for the local high-fidelity Live2D batch generator."""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from llama_ccp.live2d_hd_batch import main  # noqa: E402

if __name__ == "__main__":
    raise SystemExit(main())
