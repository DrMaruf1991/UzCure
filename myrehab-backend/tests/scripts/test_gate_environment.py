"""The pre-deploy gate refuses to test a dependency set other than the release image's.

Measured 3 Oct 2026: the environment the release gates ran in differed from a
fresh install of main's requirements.txt in 11 runtime packages; its audit
reported oauthlib 3.3.1 although every real install resolves 4.0.0.
"""
from __future__ import annotations

import json
from pathlib import Path

from scripts import gate_environment as ge

REPO = Path(__file__).resolve().parents[2]
IMAGE = {"python": "3.12.15", "packages": {"PyJWT": "2.15.0", "oauthlib": "4.0.0", "starlette": "1.7.0", "pip": "25.2"}}


def test_the_same_installed_set_matches_whatever_the_name_spelling():
    gate = {"python": "3.12.14", "packages": {"pyjwt": "2.15.0", "OAuthLib": "4.0.0", "Starlette": "1.7.0", "pip": "24.0"}}
    assert ge.compare(IMAGE, gate) == []


def test_the_measured_drift_is_named_line_by_line():
    gate = {"python": "3.12.14", "packages": {"PyJWT": "2.13.0", "oauthlib": "3.3.1", "starlette": "1.6.0"}}
    assert ge.compare(IMAGE, gate) == [
        "oauthlib: image 4.0.0, gate 3.3.1",
        "pyjwt: image 2.15.0, gate 2.13.0",
        "starlette: image 1.7.0, gate 1.6.0",
    ]


def test_a_package_on_one_side_only_is_a_difference():
    gate = {"python": "3.12.15", "packages": {"PyJWT": "2.15.0", "starlette": "1.7.0", "requests-oauthlib": "2.0.0"}}
    assert ge.compare(IMAGE, gate) == [
        "oauthlib: image 4.0.0, gate missing",
        "requests-oauthlib: image missing, gate 2.0.0",
    ]


def test_python_must_agree_to_the_minor_version():
    assert ge.compare(IMAGE, {**IMAGE, "python": "3.13.0"}) == ["python: image 3.12.15, gate 3.13.0"]
    assert ge.compare(IMAGE, {**IMAGE, "python": "3.12.0"}) == []


def test_the_cli_refuses_a_mismatched_environment_and_writes_the_receipt(monkeypatch, tmp_path, capsys):
    monkeypatch.setattr(ge, "image_snapshot", lambda image: IMAGE)
    monkeypatch.setattr(ge, "local_snapshot", lambda: {"python": "3.12.15", "packages": {**IMAGE["packages"], "oauthlib": "3.3.1"}})
    receipt = tmp_path / "environment.json"
    assert ge.main(["--image", "myrehab-gate-test:abc", "--receipt", str(receipt)]) == 1
    assert "oauthlib: image 4.0.0, gate 3.3.1" in capsys.readouterr().out
    assert json.loads(receipt.read_text(encoding="utf-8"))["differences"] == ["oauthlib: image 4.0.0, gate 3.3.1"]


def test_the_cli_accepts_the_images_own_set(monkeypatch, capsys):
    monkeypatch.setattr(ge, "image_snapshot", lambda image: IMAGE)
    monkeypatch.setattr(ge, "local_snapshot", lambda: IMAGE)
    assert ge.main(["--image", "myrehab-gate-test:abc"]) == 0
    assert "matches myrehab-gate-test:abc" in capsys.readouterr().out


def test_an_unreadable_image_is_a_refusal_not_a_pass(monkeypatch):
    def broken(image):
        raise ValueError("no output")

    monkeypatch.setattr(ge, "image_snapshot", broken)
    assert ge.main(["--image", "missing:tag"]) == 1


def test_the_local_reader_reports_this_interpreter():
    snapshot = ge.local_snapshot()
    assert snapshot["python"].count(".") == 2 and "pytest" in ge.installed(snapshot["packages"])


def test_the_gate_checks_the_environment_before_anything_runs_and_audits_the_image():
    script = (REPO / "scripts" / "pre_deploy_gate.sh").read_text(encoding="utf-8")
    environment = script.index("scripts/gate_environment.py --image")
    assert script.index("git archive --format=tar HEAD") < environment
    assert environment < script.index("docker run -d --name \"$CONTAINER\"")  # before PostgreSQL and the suite
    assert 'docker run --rm --entrypoint python "$IMAGE" scripts/audit_dependencies.py' in script
    assert '"$PYTHON" scripts/audit_dependencies.py' not in script


def test_the_gate_script_is_committed_executable():
    """Its header says `./scripts/pre_deploy_gate.sh`; committed 100644, a fresh Linux
    clone answered "Permission denied" (126) and the gate never ran (3 Oct 2026)."""
    import shutil
    import subprocess

    import pytest

    import os
    import stat

    if shutil.which("git") is not None and (REPO / ".git").exists():
        entry = subprocess.run(
            ["git", "ls-files", "-s", "scripts/pre_deploy_gate.sh"], cwd=REPO, capture_output=True, text=True,
            check=True,
        ).stdout
        assert entry.startswith("100755 "), entry
        return
    # The release gate runs on an assembled tree (host-integration/assemble.sh): `git archive`
    # output extracted with tar, which carries the committed mode into the file. That is the
    # tree a deploy ships, so its mode is the one that matters. Only a POSIX filesystem holds it.
    if (REPO / "ASSEMBLY.txt").exists() and os.name == "posix":
        mode = (REPO / "scripts/pre_deploy_gate.sh").stat().st_mode
        assert mode & stat.S_IXUSR, oct(mode)
        return
    pytest.skip("needs a git checkout, or an assembled tree on a POSIX filesystem, to read the mode")
