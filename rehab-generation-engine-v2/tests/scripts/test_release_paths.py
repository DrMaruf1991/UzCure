"""Only the reviewed release paths may move an image or a slot.

scratchpad/be-stage-run.sh built the WORKING TREE with `docker build`, pushed a
`<sha7>-attested` tag and pointed the api staging slot at it, with no
clean-tree or pushed-commit check (review-tests-deploy.md §0.10, §8a). That is
how an unpushed tree came to carry a real-looking SHA into production.
"""

import subprocess
from pathlib import Path

import pytest

from tests._git_history import missing_history, source_root

REPO = Path(__file__).resolve().parents[2]
_MOVES_AN_IMAGE = ("config container set", "az acr build", "docker push", "deployment slot swap")
_REVIEWED: set[str] = set()


def _files_that_move_an_image() -> set[str]:
    found: set[str] = set()
    if missing_history(REPO) is None:
        source = source_root(REPO)
        patterns = [arg for verb in _MOVES_AN_IMAGE for arg in ("-e", verb)]
        grep = subprocess.run(
            # An ignore file can mention a build verb in a comment but cannot run one.
            ["git", "grep", "-l", *patterns, "--", ".", ":!tests", ":!docs", ":(exclude).dockerignore"],
            cwd=source,
            capture_output=True,
            text=True,
        )
        # 1 is "no match"; anything else means git itself failed, not a set difference.
        assert grep.returncode in (0, 1), f"git grep failed ({grep.returncode}): {grep.stderr}"
        found.update(grep.stdout.split())
        if source.resolve() == REPO.resolve():
            return found
    # A release archive (`git archive`, the server test gate) holds exactly the
    # assembled files and no .git. Audit it as well as the declared source so
    # a host/runtime-only release path cannot disappear at this boundary.
    for path in REPO.rglob("*"):
        rel = path.relative_to(REPO).as_posix()
        if (
            not path.is_file()
            or rel.startswith(("tests/", "docs/"))
            or rel == ".dockerignore"
            or "__pycache__" in path.parts
        ):
            continue
        try:
            body = path.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        if any(verb in body for verb in _MOVES_AN_IMAGE):
            found.add(rel)
    return found


def test_only_the_reviewed_release_paths_can_move_an_image():
    assert _files_that_move_an_image() == _REVIEWED


def _git(root: Path, *arguments: str) -> str:
    return subprocess.run(["git", "-C", str(root), *arguments], check=True,
                          capture_output=True, text=True, encoding="utf-8").stdout.strip()


@pytest.fixture
def disjoint_source_and_runtime(tmp_path, monkeypatch):
    source, runtime = tmp_path / "source", tmp_path / "assembled"
    source.mkdir()
    runtime.mkdir()
    _git(source, "init", "-q")
    _git(source, "config", "user.name", "Synthetic release audit")
    _git(source, "config", "user.email", "release-audit@example.test")
    _git(source, "config", "core.autocrlf", "false")
    (source / "owned.txt").write_text("source artifact\n", encoding="utf-8")
    (runtime / "owned.txt").write_text("assembled artifact\n", encoding="utf-8")
    _git(source, "add", "owned.txt")
    _git(source, "commit", "-q", "-m", "Synthetic source")
    monkeypatch.setenv("RUN_RELEASE_GATES", "1")
    monkeypatch.setenv("UZCURE_ENGINE_SOURCE_ROOT", str(source))
    monkeypatch.setenv("UZCURE_ENGINE_SOURCE_COMMIT", _git(source, "rev-parse", "HEAD"))
    monkeypatch.setenv("GIT_CEILING_DIRECTORIES", str(tmp_path))
    monkeypatch.setitem(globals(), "REPO", runtime)
    return source, runtime


def test_declared_history_checks_the_separate_runtime_without_fake_git(disjoint_source_and_runtime):
    source, runtime = disjoint_source_and_runtime
    assert source != runtime and not (runtime / ".git").exists()
    assert _files_that_move_an_image() == set()
    test_only_the_reviewed_release_paths_can_move_an_image()
    assert not (runtime / ".git").exists()


@pytest.mark.parametrize("owner", ["source", "runtime"])
def test_an_unreviewed_mover_in_either_owner_is_rejected(disjoint_source_and_runtime, monkeypatch, owner):
    source, runtime = disjoint_source_and_runtime
    target = source if owner == "source" else runtime
    (target / "unreviewed.sh").write_text("docker push example.invalid/synthetic\n", encoding="utf-8")
    if target == source:
        _git(source, "add", "unreviewed.sh")
        _git(source, "commit", "-q", "-m", "Synthetic source mover")
        monkeypatch.setenv("UZCURE_ENGINE_SOURCE_COMMIT", _git(source, "rev-parse", "HEAD"))
    assert _files_that_move_an_image() == {"unreviewed.sh"}
    with pytest.raises(AssertionError):
        test_only_the_reviewed_release_paths_can_move_an_image()


def test_ignore_file_comments_remain_outside_executable_release_paths(disjoint_source_and_runtime, monkeypatch):
    source, runtime = disjoint_source_and_runtime
    for root in (source, runtime):
        (root / ".dockerignore").write_text("# docker push is excluded commentary\n", encoding="utf-8")
    _git(source, "add", ".dockerignore")
    _git(source, "commit", "-q", "-m", "Synthetic ignore comment")
    monkeypatch.setenv("UZCURE_ENGINE_SOURCE_COMMIT", _git(source, "rev-parse", "HEAD"))
    assert _files_that_move_an_image() == set()


def test_a_real_git_scan_error_cannot_be_mistaken_for_no_movers(disjoint_source_and_runtime, monkeypatch):
    monkeypatch.setitem(globals(), "_MOVES_AN_IMAGE", ("[",))
    with pytest.raises(AssertionError, match="git grep failed"):
        _files_that_move_an_image()
