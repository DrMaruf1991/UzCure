"""The inherited build installer is an audited, reproducible release input too."""
from __future__ import annotations

import hashlib
import importlib.util
import json
from pathlib import Path
import runpy
import shutil
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[2]
PIP_VERSION = "26.2"
PIP_WHEEL_SHA256 = "931c303696af6fa3417112103b1cad26890e5a07eccb5b99783700e33f2b8aad"
LOCK_TEXT = f"pip=={PIP_VERSION} --hash=sha256:{PIP_WHEEL_SHA256}\n"


@pytest.fixture
def release():
    spec = importlib.util.spec_from_file_location("installer_release_manifest", ROOT / "host-integration/release_manifest.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def assembly(tmp_path):
    for name in ("Dockerfile", "requirements.lock", "host-integration/apt-packages.lock",
                 "host-integration/final_manifest.py", "data/tiktoken-cache/fb374d419588a4632f3f557e76b4b70aebbca790"):
        target = tmp_path / name
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(ROOT / name, target)
    (tmp_path / "host-integration/installer.lock").write_text(LOCK_TEXT, encoding="utf-8")
    (tmp_path / "ASSEMBLY.txt").write_text("host_repo_commit=" + "a" * 40 + "\nv2_commit=" + "b" * 40 + "\n", encoding="utf-8")
    runpy.run_path(str(tmp_path / "host-integration/final_manifest.py"))["write"](tmp_path)
    return tmp_path


def measured(release, root, installer=PIP_VERSION):
    return {"image_id": "sha256:" + "c" * 64, "labels": {}, "installer_version": installer,
            "python": release.python_pins((root / "requirements.lock").read_text(encoding="utf-8")),
            "debian": release.apt_set((root / "host-integration/apt-packages.lock").read_text(encoding="utf-8"))}


def test_bootstrap_uses_the_hash_pinned_wheel_before_runtime_dependencies():
    text = (ROOT / "Dockerfile").read_text(encoding="utf-8")
    assert "COPY host-integration/installer.lock /tmp/installer.lock" in text
    bootstrap = text.index("-r /tmp/installer.lock")
    assert bootstrap < text.index("-r requirements.lock")
    instruction = text[text.rindex("RUN ", 0, bootstrap):bootstrap]
    assert all(flag in instruction for flag in ("--no-deps", "--require-hashes", "--only-binary=:all:"))
    assert (ROOT / "host-integration/installer.lock").read_text(encoding="utf-8").splitlines()[-1] == LOCK_TEXT.rstrip()


def test_the_release_records_the_installer_lock_bytes(release, tmp_path):
    root = assembly(tmp_path)
    assert release.build_inputs(root)["installer_lock_sha256"] == hashlib.sha256(
        (root / "host-integration/installer.lock").read_bytes()
    ).hexdigest()


def test_release_refuses_an_inherited_vulnerable_installer_even_when_runtime_pins_match(release, tmp_path, monkeypatch):
    root = assembly(tmp_path)
    monkeypatch.setattr(release, "_measure", lambda *_args, **_kwargs: measured(release, root, "25.0.1"))
    with pytest.raises(SystemExit, match="installer"):
        release.write(root, "test:installer", tmp_path / "release.json")


def test_release_attests_the_installed_installer_version(release, tmp_path, monkeypatch):
    root = assembly(tmp_path)
    monkeypatch.setattr(release, "_measure", lambda *_args, **_kwargs: measured(release, root))
    record = release.write(root, "test:installer", tmp_path / "release.json")
    assert record["artifact"]["installer_version"] == PIP_VERSION


def test_verification_refuses_installer_drift_without_any_runtime_dependency_drift(release, tmp_path, monkeypatch):
    root = assembly(tmp_path)
    monkeypatch.setattr(release, "_measure", lambda *_args, **_kwargs: measured(release, root))
    path = tmp_path / "release.json"
    record = release.write(root, "test:installer", path)
    record["artifact"]["installer_version"] = PIP_VERSION
    path.write_text(json.dumps(record), encoding="utf-8")
    monkeypatch.setattr(release, "_measure", lambda *_args, **_kwargs: measured(release, root, "25.0.1"))
    monkeypatch.setattr(release.subprocess, "run", lambda *_args, **_kwargs: SimpleNamespace(returncode=1))
    with pytest.raises(SystemExit):
        release.verify(path, "test:installer")
