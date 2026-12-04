"""Only the reviewed release paths may move an image or a slot.

scratchpad/be-stage-run.sh built the WORKING TREE with `docker build`, pushed a
`<sha7>-attested` tag and pointed the api staging slot at it, with no
clean-tree or pushed-commit check (review-tests-deploy.md §0.10, §8a). That is
how an unpushed tree came to carry a real-looking SHA into production.
"""

import subprocess
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
_MOVES_AN_IMAGE = ("config container set", "az acr build", "docker push", "deployment slot swap")
_REVIEWED: set[str] = set()


def _files_that_move_an_image() -> set[str]:
    if (REPO / ".git").exists():
        patterns = [arg for verb in _MOVES_AN_IMAGE for arg in ("-e", verb)]
        grep = subprocess.run(
            # An ignore file can mention a build verb in a comment but cannot run one.
            ["git", "grep", "-l", *patterns, "--", ".", ":!tests", ":!docs", ":(exclude).dockerignore"],
            cwd=REPO,
            capture_output=True,
            text=True,
        )
        # 1 is "no match"; anything else means git itself failed, not a set difference.
        assert grep.returncode in (0, 1), f"git grep failed ({grep.returncode}): {grep.stderr}"
        return set(grep.stdout.split())
    # A release archive (`git archive`, the server test gate) holds exactly the
    # tracked files and no .git, so the same scan over the extracted tree
    # answers the same question; `git grep` there failed with exit 128.
    found: set[str] = set()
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
