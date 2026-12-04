"""No encryption key literal enters the repository unreviewed.

Two tests carried the live mobile ENCRYPTION_KEY_V1 as their "test key" (found
2026-10-06 by hashing every token in the repository's history against the
deployed env files). A round-trip test needs any key, never the real one: those
tests now generate a key at run time. Every Fernet-shaped literal (44 url-safe
base64 characters decoding to 32 bytes) left in tracked files is a reviewed,
throwaway test key, pinned here by sha256 only. A new literal fails this test
until it is reviewed and its hash added with a reason.
"""

from __future__ import annotations

import base64
import hashlib
import re
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]

REVIEWED_TEST_KEYS = {
    # hermetic test env / config-guard fixtures and the module's documented dev key
    "841ca53f4b4cb7322f0752495dcc772c155f3a238c4b8518e435f55ba1b727b6",
    "a44fc4f981bc74b825d3e765a37cfbb1144be136caa24f1c5d0f41aa23202edf",
    "b37116db2b5db3e2d4fc663ebf4d70bac3a2db8f622361dcb337cd2ac9c5bb11",
}

_SUFFIXES = (".py", ".md", ".json", ".yml", ".yaml", ".sh", ".txt", ".toml", ".ini", ".cfg", ".env", ".example")
_FERNET = re.compile(r"(?<![A-Za-z0-9_\-])[A-Za-z0-9_\-]{43}=(?![A-Za-z0-9_\-=])")


def _tracked_files() -> list[Path]:
    try:
        out = subprocess.run(["git", "ls-files"], cwd=ROOT, capture_output=True, text=True, check=True).stdout
        return [ROOT / f for f in out.split("\n") if f.endswith(_SUFFIXES)]
    except (OSError, subprocess.CalledProcessError):
        # An exported tree (assembled release) has no git metadata: scan the files on disk.
        return [p for p in ROOT.rglob("*") if p.is_file() and (p.suffix in _SUFFIXES or p.name.endswith(".example"))]


def _key_literals(text: str) -> set[str]:
    found = set()
    for literal in _FERNET.findall(text):
        try:
            if len(base64.urlsafe_b64decode(literal)) == 32:
                found.add(hashlib.sha256(literal.encode()).hexdigest())
        except ValueError:
            continue
    return found


def test_every_encryption_key_literal_is_a_reviewed_test_key():
    unreviewed: dict[str, set[str]] = {}
    for path in _tracked_files():
        try:
            text = path.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        new = _key_literals(text) - REVIEWED_TEST_KEYS
        if new:
            unreviewed[str(path.relative_to(ROOT))] = {h[:12] for h in new}
    assert not unreviewed, f"unreviewed encryption-key literals (sha256 prefix): {unreviewed}"


def test_the_scanner_finds_a_key_and_ignores_other_base64():
    key = base64.urlsafe_b64encode(bytes(range(32))).decode()
    assert _key_literals(f'x = "{key}"') == {hashlib.sha256(key.encode()).hexdigest()}
    assert _key_literals("y = '" + base64.urlsafe_b64encode(bytes(31)).decode() + "'") == set()
