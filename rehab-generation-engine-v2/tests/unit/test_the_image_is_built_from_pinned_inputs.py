"""R11/R23 (external audit, 2026-10-09): the API image is built only from reviewed, pinned inputs,
and a release records what it is made of.

Measured before the fix (deployed e6fb709-d46ba5a): `FROM python:3.12-slim` (a mutable tag),
`apt-get install tesseract-ocr` from the live mirror, `pip install --upgrade pip` and a range-free
but hash-free `pip install -r requirements.txt` that RESOLVED transitives at build time, and an
o200k_base vocabulary downloaded during the build; requirements.lock was a record nobody built from.
After the fix two --no-cache builds of one assembly gave a byte-identical OCI archive
(sha256:f6940e4a...) whose installed Python (104) and Debian (157) sets equal the deployed image's.
"""

from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DOCKERFILE = (ROOT / "Dockerfile").read_text(encoding="utf-8")


def _runs(text: str) -> list[str]:
    """Each RUN instruction with its continuation lines joined."""
    out, current = [], None
    for line in text.splitlines():
        if current is None and line.startswith("RUN "):
            current = line
        elif current is not None:
            current += " " + line.strip()
        if current is not None and not line.rstrip().endswith("\\"):
            out.append(current)
            current = None
    return out


RUN_LINES = _runs(DOCKERFILE)


def test_the_base_image_is_pinned_by_digest():
    froms = re.findall(r"^FROM\s+(\S+)", DOCKERFILE, re.M)
    assert froms and all(re.search(r"@sha256:[0-9a-f]{64}$", ref) for ref in froms), froms


def test_python_packages_come_only_from_the_hashed_lock():
    pip_runs = [r for r in RUN_LINES if "pip install" in r]
    assert pip_runs, "no pip install"
    for run in pip_runs:
        for flag in ("--require-hashes", "--no-deps", "--only-binary=:all:", "-r requirements.lock"):
            assert flag in run, (flag, run)
        assert "requirements.txt" not in run and "--upgrade" not in run
    assert "pip check" in DOCKERFILE


def test_debian_packages_come_from_one_snapshot_and_must_equal_the_lock():
    snapshot = re.search(r"^ARG DEBIAN_SNAPSHOT=(\d{8}T\d{6}Z)$", DOCKERFILE, re.M)
    assert snapshot
    apt_run = next(r for r in RUN_LINES if "apt-get install" in r)
    assert "snapshot.debian.org/archive/debian/${DEBIAN_SNAPSHOT}" in apt_run
    assert "snapshot.debian.org/archive/debian-security/${DEBIAN_SNAPSHOT}" in apt_run
    assert "diff -u - /tmp/apt-installed" in apt_run and "apt-packages.lock" in apt_run
    lock = [line for line in (ROOT / "host-integration/apt-packages.lock").read_text(encoding="utf-8").splitlines()
            if line and not line.startswith("#")]
    assert lock == sorted(lock) and all(re.match(r"^[a-z0-9.+-]+(:[a-z0-9]+)?=\S+$", line) for line in lock)
    assert any(line.startswith("tesseract-ocr=") for line in lock)


def test_nothing_is_downloaded_after_the_package_steps():
    verify = next(r for r in RUN_LINES if "verify_clinical_runtime" in r)
    assert verify.startswith("RUN --network=none")
    assert "ENV TIKTOKEN_CACHE_DIR=/app/data/tiktoken-cache" in DOCKERFILE
    assert (ROOT / "data/tiktoken-cache/fb374d419588a4632f3f557e76b4b70aebbca790").is_file()


def test_build_bytes_are_deterministic_by_construction():
    assert re.search(r"^ARG SOURCE_DATE_EPOCH=\d+$", DOCKERFILE, re.M)
    script = (ROOT / "host-integration/build_release.sh").read_text(encoding="utf-8")
    assert "rewrite-timestamp=true" in script and "--no-cache" in script
    assert "release_manifest.py\" write" in script


def test_the_release_manifest_names_components_inputs_and_artifact(tmp_path):
    import importlib.util
    import json

    spec = importlib.util.spec_from_file_location("release_manifest", ROOT / "host-integration/release_manifest.py")
    rm = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(rm)
    inputs = rm.build_inputs(ROOT)
    assert inputs["base_image_pinned_by_digest"] is True
    assert set(inputs) >= {"dockerfile_sha256", "requirements_lock_sha256", "apt_packages_lock_sha256",
                           "vocabulary_sha256", "debian_snapshot", "base_image"}
    # Components come from the assembly's own records.
    (tmp_path / "ASSEMBLY.txt").write_text(
        "host_repo_commit=" + "a" * 40 + "\nv2_commit=" + "b" * 40 + "\npatch_sha256 x.patch=" + "c" * 64 + "\n",
        encoding="utf-8")
    (tmp_path / "ASSEMBLED_FILES.json").write_text(json.dumps({"files": {"f": "0" * 64}}), encoding="utf-8")
    comp = rm.components(tmp_path)
    assert comp["host_commit"] == "a" * 40 and comp["engine_commit"] == "b" * 40
    assert comp["assembly_patches_sha256"] == {"x.patch": "c" * 64} and comp["assembled_file_count"] == 1
    # The installed-set parsers read pip freeze and dpkg output; pip itself is the installer.
    assert rm.python_pins("pip==26.2.1\nFoo_Bar==1.0\n") == {"foo-bar": "1.0"}
    assert rm.apt_set("# c\nb=1\na=2\n") == ["a=2", "b=1"]
