"""The deploy identifies its backend candidate by a name anyone can reuse.

`myrehab-deploy` is the single deploy path — a CI runner reaches it through a
sudoers rule that allows this one file and nothing else — and most of it is
careful. It takes a pgBackRest backup before every backend rollout because the
api migrates the schema at boot, waits for each container to report healthy,
checks both hosts through nginx, and restores the previous images on any
failure. The web path is stricter still: it reads the `build.json` the build
produced, refuses to ship unless it names the exact commit requested, and
refuses again if the tree was dirty.

The backend path does neither of those things. It builds
`myrehab-api:${commit:0:12}` from whatever is in the source directory, passes
the commit in as a `--build-arg`, and ships it. The tag is mutable — the same
twelve characters can be rebuilt over different source — nothing records a
content digest, and nothing checks that the tree matches the commit it claims.

This is not hypothetical here. This repository's own history contains a
deployed `GIT_COMMIT_SHA` that named no real commit, recovered afterwards by
reading image layers. That is exactly the failure a digest prevents and a
build-arg cannot.

These tests are a scan of the deploy script rather than a deploy: production is
not ours to roll. They pinned the two asymmetries — no digest, and no clean-tree
check on the half that does not have one — as strict xfails. 2026-10-09: both are
closed in the host's deploy script (verify_backend_source; the built image id pinned
through roll_out) and asserted plainly below.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
DEPLOY = REPO / "deploy" / "hetzner" / "deploy" / "myrehab-deploy"


@pytest.fixture(scope="module")
def script() -> str:
    assert DEPLOY.is_file(), f"the deploy script moved: {DEPLOY}"
    return DEPLOY.read_text(encoding="utf-8")


def test_there_is_one_deploy_path_and_this_is_it(script):
    """Guards the premise of every other assertion in this file."""
    for verb in ("backend)", "web)", "images)", "rollback)", "status)"):
        assert verb in script, f"the deploy verbs changed; re-derive this file ({verb} missing)"
    assert "docker build" in script and "roll_out" in script


def test_the_web_build_refuses_a_tree_that_does_not_match_its_commit(script):
    """The standard the backend path is measured against, and it is a real one.

    The web rollout reads the commit the build stamped into build.json, refuses
    if it is not the commit requested, and refuses again if the tree was dirty.
    Both checks are in the script and both `die`.
    """
    assert 'stamped=$(jq -r .commit "$out/build.json")' in script
    assert '[[ $stamped == "$commit" ]] || die' in script
    assert '[[ $(jq -r .dirty "$out/build.json") == false ]] || die' in script


def test_a_failed_rollout_restores_the_previous_images_without_being_asked(script):
    """The half of §28[9] that is genuinely done.

    The stack file is copied aside before the images change, and the failure
    branch copies it back and brings the old images up again — so a rollout
    that cannot pass its own health checks does not need a human to notice.
    """
    assert 'cp -p "$stack" "$stack.prev"' in script
    assert 'cp -p "$stack.prev" "$stack"' in script
    assert "rolled back" in script


def test_the_backend_candidate_is_pinned_by_content(script):
    """A tag names a place to put an image; a digest names the image.

    Was a strict xfail ("the backend candidate is a mutable tag; no sha256 digest is
    recorded or verified anywhere in the deploy"). The backend verb now reads the content
    digest of the image it just built (`docker image inspect --format '{{.Id}}'`, the
    sha256 a local build produces; RepoDigests exist only after a registry push, which
    this deploy never does), hands it to roll_out, and roll_out accepts the rollout only
    if the running api container runs that digest, and records it. Behaviour: host
    tests/scripts/test_the_backend_deploy_builds_only_its_commit.py.
    """
    backend_block = script[script.index("  backend)") : script.index("  images)")]
    assert "docker image inspect --format '{{.Id}}'" in backend_block, (
        "the backend verb records no content digest of what it built"
    )
    assert re.search(r'roll_out .*"\$id"', backend_block), "the digest never reaches the rollout"
    assert "docker inspect -f '{{.Image}}'" in script, (
        "nothing verifies that the running api runs the built content"
    )


def test_the_backend_build_verifies_the_tree_it_is_building(script):
    """The asymmetry, stated as the assertion that closes it.

    Was a strict xfail ("the backend build passes the commit as --build-arg and never
    checks the source tree is clean or matches it"). verify_backend_source now runs
    before the build: a git checkout must be at the commit with nothing modified or
    untracked; an assembly must name the commit and still match its attested files.
    """
    backend_block = script[script.index("  backend)") : script.index("  images)")]
    assert backend_block.index('verify_backend_source "$src" "$commit"') < backend_block.index("docker build")
    verify = script[script.index("verify_backend_source() {") :]
    verify = verify[: verify.index("\n}\n")]
    for check in ("rev-parse --verify HEAD", "status --porcelain", "ASSEMBLED_FILES.json", "host_repo_commit="):
        assert check in verify, f"verify_backend_source lost its {check} check"
