"""A release never silently drops an accepted commit, or code the running release has.

Measured root (2026-10-09): engine e6fb709 + host d46ba5a1 reached preview and
staging from a lineage that lacked 27 accepted commits (labs RC-030, the D4
write-ahead ledger, the host stop budget, reliability RC-A/RC-B, owner decision 4
host copy, the native review half), several of which preview had already run in
7fb7bfd/c8728dea. host-integration/release-integrity.sh is the owner of that
invariant and assemble.sh runs it; this proves both modes in both directions on
throwaway repositories.
"""
from __future__ import annotations

import re
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "host-integration" / "release-integrity.sh"
MANIFEST = ROOT / "host-integration" / "accepted-commits.txt"

pytestmark = pytest.mark.skipif(shutil.which("git") is None or shutil.which("bash") is None,
                                reason="needs the git and bash binaries")


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True,
                          text=True).stdout.strip()


def _repo(path: Path) -> dict[str, str]:
    """main: base -> accepted -> tip; side: base -> other (lacks `accepted`)."""
    path.mkdir()
    _git(path, "init", "-q", "-b", "main")
    _git(path, "config", "user.email", "fixture@example.invalid")
    _git(path, "config", "user.name", "fixture")
    shas = {}
    for name in ("base", "accepted", "tip"):
        (path / f"{name}.txt").write_text(name, encoding="utf-8")
        _git(path, "add", "-A")
        _git(path, "commit", "-q", "-m", name)
        shas[name] = _git(path, "rev-parse", "HEAD")
    _git(path, "checkout", "-q", "-b", "side", shas["base"])
    (path / "other.txt").write_text("other", encoding="utf-8")
    _git(path, "add", "-A")
    _git(path, "commit", "-q", "-m", "other")
    shas["other"] = _git(path, "rev-parse", "HEAD")
    return shas


def _run(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run([shutil.which("bash"), str(SCRIPT), *args], capture_output=True, text=True)


@pytest.fixture
def repos(tmp_path):
    host, engine = tmp_path / "host", tmp_path / "engine"
    return host, _repo(host), engine, _repo(engine)


def test_an_accepted_commit_missing_from_the_candidate_refuses_the_assembly(repos, tmp_path):
    host, h, engine, e = repos
    manifest = tmp_path / "accepted.txt"
    manifest.write_text(f"# comment\nhost {h['accepted']} labs\nengine {e['accepted']} queue\n", encoding="utf-8")
    dropped = _run("accepted", str(manifest), str(host), h["other"], str(engine), e["other"])
    assert dropped.returncode == 5
    assert h["accepted"] in dropped.stderr and e["accepted"] in dropped.stderr
    kept = _run("accepted", str(manifest), str(host), h["tip"], str(engine), e["tip"])
    assert kept.returncode == 0, kept.stderr


def test_an_unknown_commit_or_repository_is_missing_not_ignored(repos, tmp_path):
    host, h, engine, e = repos
    manifest = tmp_path / "accepted.txt"
    manifest.write_text(f"host {'0' * 40} never-existed\nmobile {h['base']} wrong-repo\n", encoding="utf-8")
    result = _run("accepted", str(manifest), str(host), h["tip"], str(engine), e["tip"])
    assert result.returncode == 5 and "2 commit(s)" in result.stderr


def test_an_absent_manifest_refuses(repos, tmp_path):
    host, h, engine, e = repos
    result = _run("accepted", str(tmp_path / "none.txt"), str(host), h["tip"], str(engine), e["tip"])
    assert result.returncode == 5


def test_a_candidate_must_descend_from_the_running_release(repos, tmp_path):
    host, h, engine, e = repos
    running = tmp_path / "ASSEMBLY.txt"
    running.write_text(f"host_repo_commit={h['tip']}\nv2_commit={e['tip']}\npatch_sha256 x=y\n", encoding="utf-8")
    sideways = _run("lineage", str(running), str(host), h["other"], str(engine), e["other"])
    assert sideways.returncode == 5 and "running host commit" in sideways.stderr
    assert "running engine commit" in sideways.stderr
    (host / "next.txt").write_text("next", encoding="utf-8")
    _git(host, "checkout", "-q", "main")
    _git(host, "add", "-A")
    _git(host, "commit", "-q", "-m", "next")
    forward = _run("lineage", str(running), str(host), _git(host, "rev-parse", "HEAD"), str(engine), e["tip"])
    assert forward.returncode == 0, forward.stderr


def test_the_real_manifest_names_full_commits_of_known_repositories():
    lines = [ln for ln in MANIFEST.read_text(encoding="utf-8").splitlines() if ln.strip() and not ln.startswith("#")]
    assert lines, "the accepted-commit manifest is empty"
    for line in lines:
        repo, sha, reason = line.split(maxsplit=2)
        assert repo in {"host", "engine"}, line
        assert re.fullmatch(r"[0-9a-f]{40}", sha), line
        assert reason.strip(), line


def test_assembly_runs_the_accepted_check():
    text = (ROOT / "host-integration" / "assemble.sh").read_text(encoding="utf-8")
    assert 'release-integrity.sh" accepted' in text and "|| exit 5" in text
    assert 'release-integrity.sh" lineage "$RELEASE_REPLACES_ASSEMBLY"' in text
