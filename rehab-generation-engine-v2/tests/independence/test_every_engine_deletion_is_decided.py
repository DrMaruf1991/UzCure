"""Every file the engine deleted since its baseline is decided for the assembled backend.

The assembled backend is the host at 6a240767 with this repository laid over it, so a file the engine
deletes survives there as the host's copy. Measured 2026-10-06: five host tests of symbols the engine
removed (D-1, HX F-G14) stopped the assembled suite at collection, the word-list language detector the
engine deleted (X1-X3) was importable again, and a stale uncollected test copy (B08-2) failed the
collection guard -- assemble.sh's hand-written removal list had not been told about any of them.

host-integration/engine-removed-files.txt now names each deleted path as `remove` (assemble.sh deletes
the host copy) or `keep` (a host file the engine does not carry, which stays). A deletion that is in
neither fails here, so the decision is made when the file is deleted, not found later in the host run.
"""
from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from tests._git_history import has_commit, missing_history, source_root

ROOT = Path(__file__).resolve().parents[2]
LIST = ROOT / "host-integration" / "engine-removed-files.txt"
BASELINE = "44d9f78"  # "Baseline: rehab-generation engine closure copied from myrehab-backend 6a240767"


def _entries() -> list[tuple[str, str]]:
    rows = []
    for line in LIST.read_text(encoding="utf-8").splitlines():
        if line and not line.startswith("#"):
            kind, path, _commit, reason = line.split("\t")
            assert kind in {"remove", "keep"} and reason.strip(), line
            rows.append((kind, path))
    return rows


def _git(*args: str) -> list[str]:
    run = subprocess.run(["git", *args], cwd=source_root(ROOT), capture_output=True,
                         text=True, check=True, timeout=30)
    return run.stdout.split()


def test_every_deletion_since_the_baseline_is_listed():
    if not has_commit(ROOT, BASELINE):
        pytest.skip(f"needs this repository's history: {missing_history(ROOT) or BASELINE + ' absent'}")
    deleted = set(_git("diff", "--name-only", "--diff-filter=D", BASELINE, "HEAD", "--", "app", "tests") or [])
    listed = {path for _kind, path in _entries()}
    assert sorted(deleted - listed) == [], "deleted since the baseline, not decided in engine-removed-files.txt"


def test_a_removed_path_is_not_carried_here():
    carried = [path for kind, path in _entries() if kind == "remove" and (ROOT / path).exists()]
    assert carried == [], "listed for removal from the assembly but present in this tree"


def test_assemble_reads_the_list():
    script = (ROOT / "host-integration" / "assemble.sh").read_text(encoding="utf-8")
    assert "host-integration/engine-removed-files.txt" in script and '"$kind" = remove' in script
