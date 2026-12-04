"""The two-direction ledger runner survives a kill: a restart on the same HEAD re-measures nothing finished.

Measured 2026-10-05: the background run was killed by the low-memory reaper after 65 minutes (107 of 162
pre-fix commits measured) and kept nothing, because results were written only at the end.
"""
import json
import shutil
import subprocess

import pytest

from scripts import run_defect_ledger_tests as runner

# The runner drives git; the Linux runtime image ships no git binary.
pytestmark = pytest.mark.skipif(shutil.which("git") is None, reason="needs a git binary")


def _git(cwd, *args):
    subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", *args], cwd=cwd, check=True,
                   capture_output=True)


@pytest.fixture
def repo(tmp_path, monkeypatch):
    root = tmp_path / "repo"
    (root / "tests").mkdir(parents=True)
    (root / "ledger" / "resolutions").mkdir(parents=True)
    _git(root, "init", "-q")
    shas = []
    for name in ("a", "b"):
        (root / "tests" / f"test_{name}.py").write_text("def test_x():\n    assert True\n", encoding="utf-8")
        _git(root, "add", "-A")
        _git(root, "commit", "-q", "-m", name)
        shas.append(subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=root, check=True,
                                   capture_output=True, text=True).stdout.strip())
    # Two ELIMINATED entries whose fixes are commits 2 and 3 -> two different pre-fix commits.
    (root / "tests" / "test_c.py").write_text("def test_x():\n    assert True\n", encoding="utf-8")
    _git(root, "add", "-A")
    _git(root, "commit", "-q", "-m", "c")
    shas.append(subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=root, check=True,
                               capture_output=True, text=True).stdout.strip())
    entries = [
        {"ids": "X-1", "status": "ELIMINATED", "fix_commit": shas[1], "test": "tests/test_a.py"},
        {"ids": "X-2", "status": "ELIMINATED", "fix_commit": shas[2], "test": "tests/test_b.py"},
    ]
    (root / "ledger" / "resolutions" / "r.json").write_text(json.dumps({"resolutions": entries}), encoding="utf-8")
    _git(root, "add", "-A")
    _git(root, "commit", "-q", "-m", "ledger")
    monkeypatch.setattr(runner, "ROOT", root)
    monkeypatch.setattr(runner, "RUNS_FILE", root / "scripts" / "defect_ledger_testruns.json")
    (root / "scripts").mkdir()
    return root


class Killed(BaseException):
    pass


def test_a_killed_run_resumes_without_re_measuring(repo, tmp_path, monkeypatch):
    calls: list[tuple[str, tuple[str, ...]]] = []
    kill_after = {"n": 2}  # HEAD pass, first pre-fix commit, then the kill

    def fake_pytest(cwd, files):
        if kill_after["n"] == 0:
            raise Killed()
        kill_after["n"] -= 1
        calls.append(("head" if cwd == repo else "pre", tuple(files)))
        return {f: [1, 0, 0] if cwd == repo else [0, 0, 1] for f in files}

    monkeypatch.setattr(runner, "pytest", fake_pytest)
    scratch = tmp_path / "scratch"
    monkeypatch.setattr("sys.argv", ["run", str(scratch)])
    with pytest.raises(Killed):
        runner.main()
    assert [c[0] for c in calls] == ["head", "pre"]

    calls.clear()
    kill_after["n"] = 99
    runner.main()
    assert [c[0] for c in calls] == ["pre"], "the restart re-measured finished steps"
    runs = json.loads(runner.RUNS_FILE.read_text(encoding="utf-8"))
    assert runs["tests/test_a.py"]["head"] == [1, 0, 0]
    # one result per (file, pre-fix commit): each entry's file measured on its own fix's parent
    assert list(runs["tests/test_a.py"]["pre_by_commit"].values()) == [[0, 0, 1]]
    assert list(runs["tests/test_b.py"]["pre_by_commit"].values()) == [[0, 0, 1]]
    worktrees = subprocess.run(["git", "worktree", "list"], cwd=repo, capture_output=True, text=True).stdout
    assert "ledger-pre-worktree" not in worktrees
