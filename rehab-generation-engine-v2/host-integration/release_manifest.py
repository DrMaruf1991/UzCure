"""RELEASE-MANIFEST: one record of what a released API image is made of (external audit R23).

    python3 host-integration/release_manifest.py write  <assembly-dir> <image-ref> <out.json>
    python3 host-integration/release_manifest.py verify <out.json> <image-ref-or-container>

`write` runs after `docker build` of an assembly made by assemble.sh. It records:
  * components: the host and engine commits and every assembly patch with its sha256
    (ASSEMBLY.txt), and the sha256 + file count of ASSEMBLED_FILES.json (every assembled file);
  * build inputs: Dockerfile, requirements.lock, apt-packages.lock and vocabulary sha256, the
    base image digest and Debian snapshot named by the Dockerfile, the build args;
  * the artifact: the image id (content digest of the image config), its labels, the
    MEASURED installer version, and installed Python and Debian sets, which must equal their locks.
`verify` re-measures an image or a running container and fails on any difference, so a deploy
can prove the running artifact is the recorded one. Nothing is written to any image.
"""

from __future__ import annotations

import hashlib
import json
import re
import subprocess
import sys
from pathlib import Path

SCHEMA = "uzcure-release-manifest/1"
_PIN = re.compile(r"^([A-Za-z0-9._-]+)==(\S+)")
VOCABULARY = "data/tiktoken-cache/fb374d419588a4632f3f557e76b4b70aebbca790"


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def python_pins(text: str) -> dict[str, str]:
    out = {}
    for line in text.splitlines():
        match = _PIN.match(line.strip())
        if match:
            out[match.group(1).lower().replace("_", "-")] = match.group(2).rstrip("\\").rstrip(";")
    out.pop("pip", None)  # separately attested against installer.lock, not a runtime dependency
    return out


def installer_pin(text: str) -> str:
    versions = [match.group(2) for line in text.splitlines()
                if (match := _PIN.match(line.strip())) and match.group(1).lower() == "pip"]
    if len(versions) != 1:
        raise ValueError("Exactly one installer pin is required")
    return versions[0]


def apt_set(text: str) -> list[str]:
    return sorted(line.strip() for line in text.splitlines() if line.strip() and not line.startswith("#"))


def _docker(*args: str) -> str:
    return subprocess.run(["docker", *args], check=True, capture_output=True, text=True).stdout


def _measure(ref: str, *, container: bool) -> dict:
    run = (lambda *cmd: _docker("exec", ref, *cmd)) if container else (
        lambda *cmd: _docker("run", "--rm", "--network", "none", "--entrypoint", cmd[0], ref, *cmd[1:]))
    image = _docker("inspect", "-f", "{{.Image}}", ref).strip() if container else ref
    meta = json.loads(_docker("image", "inspect", image))[0]
    installed_python = run("pip", "freeze", "--all")
    return {
        "image_id": meta["Id"],
        "labels": meta.get("Config", {}).get("Labels") or {},
        "python": python_pins(installed_python),
        "installer_version": installer_pin(installed_python),
        "debian": apt_set(run("dpkg-query", "-W", "-f=${Package}=${Version}\n")),
    }


def build_inputs(root: Path) -> dict:
    dockerfile = (root / "Dockerfile").read_text(encoding="utf-8")
    base = re.search(r"^FROM\s+(\S+)", dockerfile, re.M).group(1)
    snapshot = re.search(r"^ARG DEBIAN_SNAPSHOT=(\S+)", dockerfile, re.M).group(1)
    return {
        "dockerfile_sha256": _sha(root / "Dockerfile"),
        "base_image": base,
        "base_image_pinned_by_digest": "@sha256:" in base,
        "debian_snapshot": snapshot,
        "requirements_lock_sha256": _sha(root / "requirements.lock"),
        "installer_lock_sha256": _sha(root / "host-integration" / "installer.lock"),
        "apt_packages_lock_sha256": _sha(root / "host-integration" / "apt-packages.lock"),
        "vocabulary_sha256": _sha(root / VOCABULARY),
    }


def components(root: Path) -> dict:
    assembly = (root / "ASSEMBLY.txt").read_text(encoding="utf-8")
    fields = dict(line.split("=", 1) for line in assembly.splitlines() if "=" in line and not line.startswith("patch_sha256"))
    patches = dict(
        line.removeprefix("patch_sha256 ").split("=", 1) for line in assembly.splitlines() if line.startswith("patch_sha256 ")
    )
    files = json.loads((root / "ASSEMBLED_FILES.json").read_text(encoding="utf-8"))["files"]
    return {
        "host_commit": fields["host_repo_commit"],
        "engine_commit": fields["v2_commit"],
        "assembly_patches_sha256": patches,
        "assembled_files_sha256": _sha(root / "ASSEMBLED_FILES.json"),
        "assembled_file_count": len(files),
    }


def write(root: Path, image: str, out: Path, *, build_args: dict | None = None) -> dict:
    root = Path(root)
    import runpy

    runpy.run_path(str(root / "host-integration" / "final_manifest.py"))["verify"](root)
    measured = _measure(image, container=False)
    locked_python = python_pins((root / "requirements.lock").read_text(encoding="utf-8"))
    locked_installer = installer_pin((root / "host-integration/installer.lock").read_text(encoding="utf-8"))
    locked_debian = apt_set((root / "host-integration" / "apt-packages.lock").read_text(encoding="utf-8"))
    problems = []
    if measured["installer_version"] != locked_installer:
        problems.append("installed installer differs from installer.lock")
    if measured["python"] != locked_python:
        problems.append("installed Python set differs from requirements.lock")
    if measured["debian"] != locked_debian:
        problems.append("installed Debian set differs from apt-packages.lock")
    if problems:
        raise SystemExit("; ".join(problems))
    build_args = dict(build_args or {})
    oci_digest = build_args.pop("OCI_MANIFEST_DIGEST", None)
    manifest = {
        "schema": SCHEMA,
        "components": components(root),
        "build_inputs": {**build_inputs(root), "build_args": build_args},
        "artifact": {
            "image_id": measured["image_id"],
            "oci_manifest_digest": oci_digest,
            "labels": measured["labels"],
            "installer_version": measured["installer_version"],
            "python_packages": len(measured["python"]),
            "python_set_sha256": hashlib.sha256(json.dumps(measured["python"], sort_keys=True).encode()).hexdigest(),
            "debian_packages": len(measured["debian"]),
            "debian_set_sha256": hashlib.sha256("\n".join(measured["debian"]).encode()).hexdigest(),
            "installed_sets_equal_locks": True,
        },
    }
    out.write_text(json.dumps(manifest, sort_keys=True, indent=2) + "\n", encoding="utf-8")
    return manifest


def verify(manifest_path: Path, ref: str) -> None:
    manifest = json.loads(Path(manifest_path).read_text(encoding="utf-8"))
    container = subprocess.run(["docker", "container", "inspect", ref], capture_output=True).returncode == 0
    measured = _measure(ref, container=container)
    art = manifest["artifact"]
    if not art.get("installer_version"):
        raise SystemExit("release manifest lacks installer identity")
    checks = {
        "image_id": measured["image_id"] == art["image_id"],
        "installer": measured["installer_version"] == art["installer_version"],
        "python_set": hashlib.sha256(json.dumps(measured["python"], sort_keys=True).encode()).hexdigest()
        == art["python_set_sha256"],
        "debian_set": hashlib.sha256("\n".join(measured["debian"]).encode()).hexdigest() == art["debian_set_sha256"],
    }
    print(json.dumps({"ref": ref, "checks": checks}, sort_keys=True))
    if not all(checks.values()):
        raise SystemExit(2)


if __name__ == "__main__":
    action, *args = sys.argv[1:]
    if action == "write":
        root, image, out, *extra = args
        build_args = dict(item.split("=", 1) for item in extra)
        print(json.dumps(write(Path(root), image, Path(out), build_args=build_args), sort_keys=True, indent=2))
    elif action == "verify":
        verify(Path(args[0]), args[1])
    else:
        raise SystemExit(__doc__)
