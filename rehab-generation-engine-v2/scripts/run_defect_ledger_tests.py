#!/usr/bin/env python3
"""Measure the regression tests named in ledger/resolutions/*.json, both directions, into defect_ledger_testruns.json.

For every test file an entry names:
  head = the file on this checkout's HEAD;
  pre  = the same file (HEAD bytes) copied onto the parent of the entry's first fix commit, in a throwaway worktree;
         an entry with "pre_own_test": true (the defect was in the test or its harness) runs the parent's own file.
Each result is [passed, skipped(+xfailed), failed(+errors)]; `null` means the file could not be collected there.
build_defect_inheritance_ledger.py keeps an ELIMINATED claim only when head passes and pre fails.

Usage: python scripts/run_defect_ledger_tests.py <scratch-dir-for-the-worktree>
PYTHONUTF8 is removed (it would hide platform-encoding defects such as V2-T5/T6). Other environment passes through: set STAGING_REPLAY_CORPUS, STAGING_REPLAY_REGISTRY and
STAGING_FAILED_JOB_RECORDINGS (recordings kept outside the repository), or those files run skip-only and the
generator refuses them as proof. No network.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
RUNS_FILE = ROOT / "scripts" / "defect_ledger_testruns.json"
TEST_PATH = re.compile(r"tests/[\w./-]+?\.py")
SUMMARY = re.compile(r"(\d+) (passed|skipped|failed|errors?|xfailed|xpassed|deselected)")


def git(*args: str, cwd: Path | None = None) -> str:
    # ROOT read at call time: a default bound at definition time pinned every call to this checkout.
    return subprocess.run(["git", "-c", "core.autocrlf=false", *args], cwd=cwd or ROOT, check=True,
                          capture_output=True, text=True, encoding="utf-8").stdout


def pytest(cwd: Path, files: list[str]) -> dict[str, list[int] | None]:
    out: dict[str, list[int] | None] = {}
    for f in files:
        if not (cwd / f).exists():
            out[f] = None
            continue
        proc = subprocess.run(
            [sys.executable, "-m", "pytest", "-o", "addopts=", "-p", "no:xdist", "-p", "no:cacheprovider", "-q", f],
            cwd=cwd, capture_output=True, text=True, encoding="utf-8", errors="replace",
            env={k: v for k, v in {**os.environ, "PYTHONPATH": str(cwd)}.items() if k != "PYTHONUTF8"})
        tail = proc.stdout.strip().splitlines()[-1:] or [""]
        counts = {k: int(n) for n, k in SUMMARY.findall(tail[0])}
        collected = sum(counts.values()) - counts.get("deselected", 0)
        if proc.returncode in (2, 3, 4) or (not collected and proc.returncode != 5):
            out[f] = None
        else:
            out[f] = [counts.get("passed", 0) + counts.get("xpassed", 0),
                      counts.get("skipped", 0) + counts.get("xfailed", 0),
                      counts.get("failed", 0) + counts.get("error", 0) + counts.get("errors", 0)]
        print(f"  {f}: {out[f]}", flush=True)
    return out


def save_progress(path: Path, progress: dict) -> None:
    """Atomic: a kill mid-write leaves the previous checkpoint, never a truncated file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(progress, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    os.replace(tmp, path)


def main() -> None:
    scratch = Path(sys.argv[1]).resolve()
    by_pre: dict[str, set[str]] = {}
    own: set[tuple[str, str]] = set()
    files: set[str] = set()
    for path in sorted((ROOT / "ledger" / "resolutions").glob("*.json")):
        data = json.loads(path.read_text(encoding="utf-8"))
        for e in (data.get("resolutions", []) if isinstance(data, dict) else data):
            named = set(TEST_PATH.findall(e.get("test") or "")) & set(git("ls-files", "tests").split())
            files |= named
            shas = re.findall(r"\b[0-9a-f]{7,40}\b", e.get("fix_commit") or "")
            if shas and named and str(e.get("status", "")).upper().startswith("ELIMINATED"):
                try:
                    pre = git("rev-parse", "--short", shas[0] + "^").strip()
                except subprocess.CalledProcessError:
                    # A root commit (the baseline copy) has no parent: its fix predates v2, so there is no
                    # pre-fix v2 engine to measure; such an entry belongs under NOT APPLICABLE with guards.
                    print("no parent for", shas[0], e.get("ids"), "- pre-fix not measurable")
                    continue
                by_pre.setdefault(pre, set()).update(named)
                if e.get("pre_own_test"):
                    own |= {(pre, f) for f in named}
    runs = json.loads(RUNS_FILE.read_text(encoding="utf-8")) if RUNS_FILE.exists() else {}
    head = git("rev-parse", "HEAD").strip()
    # RESUMABLE (measured 2026-10-05: a low-memory kill after 65 min kept nothing, the results were written
    # only at the end). Every finished step is checkpointed in the scratch directory under this HEAD; a
    # restart on the same HEAD skips what is done. A different HEAD starts over: its tests are other bytes.
    progress_file = scratch / "ledger-progress.json"
    progress = json.loads(progress_file.read_text(encoding="utf-8")) if progress_file.exists() else {}
    if progress.get("head") != head:
        progress = {"head": head, "head_runs": None, "pre_runs": {}}
        save_progress(progress_file, progress)
    print("HEAD", head[:7], len(files), "files", "(resumed)" if progress["head_runs"] or progress["pre_runs"] else "")
    if progress["head_runs"] is None:
        progress["head_runs"] = pytest(ROOT, sorted(files))
        save_progress(progress_file, progress)
    for f, r in progress["head_runs"].items():
        runs.setdefault(f, {})["head"] = r
    for pre, done in progress["pre_runs"].items():
        for f, r in done.items():
            runs.setdefault(f, {}).setdefault("pre_by_commit", {})[pre] = r
    wt = scratch / "ledger-pre-worktree"
    if wt.exists():  # left by a killed run
        subprocess.run(["git", "worktree", "remove", "--force", str(wt)], cwd=ROOT, capture_output=True)
        git("worktree", "prune")
    git("worktree", "add", "--detach", str(wt), "HEAD")
    try:
        for pre, named in sorted(by_pre.items()):
            if pre in progress["pre_runs"]:
                continue
            git("checkout", "--force", "--detach", pre, cwd=wt)
            git("clean", "-fdq", "tests", cwd=wt)
            for f in named:
                if (pre, f) in own:
                    continue
                (wt / f).parent.mkdir(parents=True, exist_ok=True)
                (wt / f).write_bytes(subprocess.run(["git", "show", f"HEAD:{f}"], cwd=ROOT, check=True,
                                                    capture_output=True).stdout)
            print("pre", pre, len(named), "files", flush=True)
            measured = pytest(wt, sorted(named))
            for f, r in measured.items():
                # ONE RESULT PER (FILE, PRE-FIX COMMIT). A single "pre" per file let the last entry measured
                # overwrite another row's proof (2026-10-05: SPEC-X4's run on 01be063 replaced the historical
                # proof of HX E-F2 and HX F-4.2, which share its rewritten test files).
                runs.setdefault(f, {}).setdefault("pre_by_commit", {})[pre] = r
            progress["pre_runs"][pre] = measured
            save_progress(progress_file, progress)
    finally:
        git("worktree", "remove", "--force", str(wt))
    RUNS_FILE.write_text(json.dumps(runs, indent=1, sort_keys=True) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
