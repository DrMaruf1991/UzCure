"""Migration data files have the same bytes on every checkout.

Several migrations (v1139-v1143, v1156) refuse to run unless their data file's SHA-256 matches a constant.
A file without a pinned `eol` attribute is written with CRLF by a Windows checkout under core.autocrlf=true and
with LF everywhere else, so its hash depends on who checked it out. Measured twice: v1139 broke the real schema
build, and v1156 was committed with the hash of a CRLF worktree copy while its blob (and every Linux deploy
archive) is LF, so the migration would have refused on deploy. Every file under alembic/data must pin `eol`, and
every hashed file must match a declared constant byte-for-byte as checked out with its pinned endings.
"""
import hashlib
import re
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DIGEST = re.compile(r"""["']([0-9a-f]{64})["']""")
DATA_NAME = re.compile(r"""["']([\w.-]+\.(?:json|md))["']""")


import pytest

# A property of how this repository is checked out (attributes, blobs), so it needs the repository: the
# assembled backend is a `git archive` export with none (`git ls-files` exit 128 there, measured
# 2026-10-06). The engine checkout runs it.
from tests._git_history import missing_history, source_root

_NO_HISTORY = missing_history(ROOT)
pytestmark = pytest.mark.skipif(_NO_HISTORY is not None, reason=f"needs this repository: {_NO_HISTORY}")


def _git(*args: str) -> bytes:
    return subprocess.run(["git", *args], cwd=source_root(ROOT), check=True, capture_output=True).stdout


def _data_files() -> list[str]:
    return _git("ls-files", "alembic/data").decode().split()


def _eol(path: str) -> str:
    return _git("check-attr", "eol", "--", path).decode().strip().rsplit(": ", 1)[-1]


def test_every_migration_data_file_pins_its_line_endings():
    unpinned = [f for f in _data_files() if _eol(f) == "unspecified"]
    assert unpinned == [], f"pin `eol` in .gitattributes for: {unpinned}"


def test_every_hashed_data_file_matches_a_declared_hash_as_checked_out_with_its_pinned_endings():
    sources = [m.read_text(encoding="utf-8") for m in sorted((ROOT / "alembic" / "versions").glob("*.py"))]
    hashing = [s for s in sources if "hashlib.sha256" in s]
    digests = {d for s in hashing for d in DIGEST.findall(s)}
    named = {n for s in hashing for n in DATA_NAME.findall(s)}
    mismatched = []
    for path in _data_files():
        if path.rsplit("/", 1)[-1] not in named:
            continue
        blob = _git("show", f"HEAD:{path}")
        eol = _eol(path)
        checked_out = blob.replace(b"\n", b"\r\n") if eol == "crlf" else blob
        if hashlib.sha256(checked_out).hexdigest() not in digests:
            mismatched.append(f"{path} (eol {eol})")
    assert mismatched == [], f"no migration declares the hash of these files as checked out: {mismatched}"
