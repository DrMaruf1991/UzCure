"""Repository tests audit an actual source checkout, separately from the assembled runtime.

A release must supply its full, clean, commit-pinned source checkout. Archives are
legitimate runtime inputs, but are not substitutes for source history. Ordinary
developer archive runs can report that history is unavailable; release gates fail
instead of silently omitting repository invariants.
"""
from __future__ import annotations

import os
import re
import shutil
import subprocess
from pathlib import Path


def source_root(root: Path) -> Path:
    """Resolve only repository operations; file assertions keep their runtime root."""
    declared = os.environ.get("UZCURE_ENGINE_SOURCE_ROOT")
    return Path(declared) if declared else root


def _unavailable(reason: str) -> str:
    if os.environ.get("RUN_RELEASE_GATES") == "1" or os.environ.get("UZCURE_ENGINE_SOURCE_ROOT"):
        raise RuntimeError(f"required engine source history unavailable: {reason}")
    return reason


def missing_history(root: Path) -> str | None:
    """Validate the source input before any history-dependent assertion can skip."""
    if os.environ.get("RUN_RELEASE_GATES") == "1" and not os.environ.get("UZCURE_ENGINE_SOURCE_ROOT"):
        return _unavailable("release gate must declare its separate pinned source checkout")
    if shutil.which("git") is None:
        return _unavailable("no git binary")
    root = source_root(root)
    if not root.is_absolute() or not root.is_dir():
        return _unavailable("source root must be an existing absolute directory")
    if not (root / ".git").exists():
        return _unavailable("no .git in source checkout")
    run = subprocess.run(["git", "rev-parse", "--verify", "HEAD"], cwd=root,
                         capture_output=True, text=True, check=False, timeout=30)
    if run.returncode != 0:
        return _unavailable("git cannot read source HEAD")
    if os.environ.get("UZCURE_ENGINE_SOURCE_ROOT"):
        pin = os.environ.get("UZCURE_ENGINE_SOURCE_COMMIT", "")
        if re.fullmatch(r"[0-9a-f]{40}", pin) is None or run.stdout.strip() != pin:
            return _unavailable("source HEAD does not match the declared full commit")
        shallow = subprocess.run(["git", "rev-parse", "--is-shallow-repository"], cwd=root,
                                 capture_output=True, text=True, check=False, timeout=30)
        if shallow.returncode != 0 or shallow.stdout.strip() != "false":
            return _unavailable("source history must be complete")
        status = subprocess.run(["git", "status", "--porcelain", "--untracked-files=all"], cwd=root,
                                capture_output=True, text=True, check=False, timeout=30)
        if status.returncode != 0 or status.stdout.strip():
            return _unavailable("declared source checkout must be clean")
    return None


def has_commit(root: Path, rev: str) -> bool:
    """A required historical revision is a release prerequisite, never a waiver."""
    if missing_history(root) is not None:
        return False
    present = subprocess.run(["git", "cat-file", "-e", f"{rev}^{{commit}}"], cwd=source_root(root),
                             capture_output=True, check=False, timeout=30).returncode == 0
    if not present:
        _unavailable(f"required historical commit {rev} absent")
    return present
