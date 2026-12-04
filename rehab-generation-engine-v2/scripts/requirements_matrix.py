#!/usr/bin/env python3
"""Render requirements/MATRIX.md and requirements/REGISTRY.lock from the registry.

    python scripts/requirements_matrix.py            # print drift, exit 1 on drift
    python scripts/requirements_matrix.py --write    # write both files

The lock pins the established requirement set; a change to it is accepted
only with an approved_changes record (tests/unit/test_requirements_registry.py).
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
REGISTRY = ROOT / "requirements" / "uzcure-requirements.json"
LOCK = ROOT / "requirements" / "REGISTRY.lock"
MATRIX = ROOT / "requirements" / "MATRIX.md"


def main(argv: list[str]) -> int:
    sys.path.insert(0, str(ROOT))
    from tests.unit.test_requirements_registry import fingerprint, render_matrix  # noqa: E402

    registry = json.loads(REGISTRY.read_text(encoding="utf-8"))
    matrix = render_matrix(registry)
    lock = {"fingerprint": fingerprint(registry),
            "requirements": {r["id"]: {"status": r["status"], "change_policy": r["change_policy"]} for r in registry["requirements"]}}
    if "--write" in argv:
        MATRIX.write_text(matrix, encoding="utf-8", newline="\n")
        LOCK.write_text(json.dumps(lock, indent=2, sort_keys=True) + "\n", encoding="utf-8", newline="\n")
        print(f"wrote {MATRIX.relative_to(ROOT)} and {LOCK.relative_to(ROOT)} ({len(registry['requirements'])} requirements)")
        return 0
    drift = []
    if not MATRIX.exists() or MATRIX.read_text(encoding="utf-8").replace("\r\n", "\n") != matrix:
        drift.append("MATRIX.md")
    if not LOCK.exists() or json.loads(LOCK.read_text(encoding="utf-8")) != lock:
        drift.append("REGISTRY.lock")
    print("drift: " + (", ".join(drift) if drift else "none"))
    return 1 if drift else 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
