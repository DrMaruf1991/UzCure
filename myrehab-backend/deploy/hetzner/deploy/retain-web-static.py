#!/usr/bin/env python3
"""Preserve immutable Next assets for tabs opened before a staging release."""

from pathlib import Path
import hashlib
import shutil
import sys


def refuse_symlinks(path: Path, boundary: Path) -> None:
    cursor = boundary
    for part in path.relative_to(boundary).parts:
        cursor = cursor / part
        if cursor.is_symlink():
            raise ValueError(f"immutable asset path must not contain a symlink: {cursor}")


def validate_release(path: Path) -> Path:
    # Resolve only after checking the original spelling: resolve() erases aliases
    # in both the release directory and its parents.
    absolute = path.absolute()
    refuse_symlinks(absolute, Path(absolute.anchor))
    return absolute.resolve()


def retain_static(previous: Path, candidate: Path) -> int:
    previous = validate_release(previous)
    candidate = validate_release(candidate)
    if previous == candidate:
        raise ValueError("previous and candidate releases must differ")
    old = previous / "_next" / "static"
    new = candidate / "_next" / "static"
    refuse_symlinks(old, previous)
    refuse_symlinks(new, candidate)
    if not old.resolve().is_relative_to(previous) or not new.resolve().is_relative_to(candidate):
        raise ValueError("static directory escapes its release")
    if not old.exists():
        return 0
    if old.is_symlink() or new.is_symlink():
        raise ValueError("static roots must not be symlinks")
    pending = []
    for source in sorted(old.rglob("*")):
        if source.is_symlink():
            raise ValueError(f"immutable asset must not be a symlink: {source}")
        if not source.is_file():
            continue
        target = new / source.relative_to(old)
        # exists() follows links and is false for a dangling link. Refuse all
        # destination links first, including aliases that remain inside static.
        refuse_symlinks(target, candidate)
        if not target.resolve().is_relative_to(new.resolve()):
            raise ValueError("asset destination escapes candidate static directory")
        if target.exists():
            if target.is_symlink() or not target.is_file():
                raise ValueError(f"invalid existing asset: {target}")
            if hashlib.sha256(source.read_bytes()).digest() != hashlib.sha256(target.read_bytes()).digest():
                raise ValueError(f"immutable asset collision: {source.relative_to(old)}")
        else:
            pending.append((source, target))
    # Validate all collisions before writing. The candidate is not serving yet.
    for source, target in pending:
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, target)
    return len(pending)


if __name__ == "__main__":
    if sys.argv[1] == "--validate-release":
        validate_release(Path(sys.argv[2]))
    else:
        count = retain_static(Path(sys.argv[1]), Path(sys.argv[2]))
        print(f"Retained {count} immutable assets from the previous staging release")
