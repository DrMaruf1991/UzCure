"""Which files are the engine's, in this checkout or in the assembled backend.

In this repository every file under app/ (and tests/, scripts/, ...) is the engine's. The assembled
backend (host-integration/assemble.sh) is the host tree with this repository laid over it, so app/
there also holds host modules the engine's guards do not govern: measured 2026-10-06, the four-language
server-string guard, the clinical-data guard, the lexicon guard and the text-I/O guard each failed in
the assembled tree on host modules only. assemble.sh writes ENGINE_FILES.txt, the engine commit's own
file list; when it is present the guards read exactly those files.
"""
from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MANIFEST = ROOT / "ENGINE_FILES.txt"


def engine_python_files(top: str) -> list[Path]:
    """Every .py file under `top` that belongs to the engine, sorted."""
    if MANIFEST.exists():
        names = MANIFEST.read_text(encoding="utf-8").splitlines()
        return sorted(ROOT / n for n in names if n.startswith(f"{top}/") and n.endswith(".py") and (ROOT / n).exists())
    return sorted((ROOT / top).rglob("*.py"))
