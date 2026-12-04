#!/usr/bin/env python3
"""Stamp an immutable CI release manifest artifact from clean checked-out backend + engine commits.

Extends the maintained `ops/pipeline/stamp_ci_release_artifact.py` API and guards WITHOUT
breaking `build_runner_overlay_images.py`, `verify_ci_gate_v2.py`, or existing CI workflow CLI:
- Preserves exact exported symbols: `ARTIFACT_SCHEMA`, `TEMPLATE_SCHEMA`, `StampError`,
  `sha256_lf`, `component_content_sha256(dict[str, bytes])`, `collect_overlay_dir(Path)`,
  `stamp_artifact(...)`, and CLI `--expected-sha`.
- Preserves ALL existing fail-closed guards: exact `expected_sha == HEAD`, `refs/heads/main`,
  positive integer `ci_run_id` and `ci_run_attempt`, clean git trees, non-self-referential
  template, non-stale base revisions, Alembic head/forbidden/rescue checks, overlay manifest check.
- Adds independent CI engine tree/file inventory attestation bound to `pinned_engine_commit`:
  `engine_repo_commit`, `engine_tree_oid`, `engine_content_sha256`, `engine_file_hashes`,
  `engine_file_count`, plus `backend_file_hashes` and `rescue_file_hashes`.
"""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import re
import subprocess
import sys
from typing import Any

HEX40_RE = re.compile(r"^[0-9a-f]{40}$")
TEMPLATE_SCHEMA = "uzcure-production-release-template/2"
ARTIFACT_SCHEMA = "uzcure-ci-stamped-release-manifest/3"
EXCLUDED = {"__pycache__", ".pytest_cache", ".hypothesis", ".git"}


class StampError(RuntimeError):
    """Raised when stamping preconditions fail."""


def sha256_lf(raw: bytes) -> str:
    return hashlib.sha256(raw.replace(b"\r\n", b"\n")).hexdigest()


def component_content_sha256(files_map: dict[str, bytes]) -> str:
    lines = [f"{p}:{sha256_lf(raw)}" for p, raw in sorted(files_map.items())]
    return hashlib.sha256("\n".join(lines).encode("utf-8")).hexdigest()


def _git(repo: Path, *args: str) -> str:
    proc = subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True, check=False)
    if proc.returncode != 0:
        raise StampError(f"git {' '.join(args)} failed: {proc.stderr.strip()}")
    return proc.stdout


def collect_overlay_dir(overlay_root: Path) -> dict[str, bytes]:
    if not overlay_root.is_dir():
        raise StampError(f"Committed overlay directory missing: {overlay_root}")
    out: dict[str, bytes] = {}
    for p in overlay_root.rglob("*"):
        if p.is_file() and not EXCLUDED.intersection(p.relative_to(overlay_root).parts):
            out[p.relative_to(overlay_root).as_posix()] = p.read_bytes()
    if not out:
        raise StampError(f"Committed overlay directory is empty: {overlay_root}")
    return out


def stamp_artifact(
    *,
    repo_root: Path,
    template_rel_path: str,
    actual_ref: str,
    ci_run_id: str,
    ci_run_attempt: str,
    out_dir: Path,
    expected_sha: str | None = None,
    engine_repo_root: Path | None = None,
    engine_subdir: str = "uzcure-v4-engine",
) -> dict[str, Any]:
    # 1. Existing fail-closed backend CI guards (preserved verbatim)
    head_sha = _git(repo_root, "rev-parse", "--verify", "HEAD").strip()
    if not HEX40_RE.match(head_sha):
        raise StampError(f"Invalid git HEAD SHA: {head_sha!r}")
    if expected_sha != head_sha:
        raise StampError("REFUSED: checkout must match the exact tested GITHUB_SHA")
    if actual_ref != "refs/heads/main":
        raise StampError("REFUSED: release artifact requires refs/heads/main")
    if not str(ci_run_id).isdigit() or int(ci_run_id) <= 0 or not str(ci_run_attempt).isdigit() or int(ci_run_attempt) <= 0:
        raise StampError("REFUSED: positive CI run ID and attempt required")
    dirty = _git(repo_root, "status", "--porcelain", "--untracked-files=all").strip()
    if dirty:
        raise StampError(f"REFUSED: dirty working tree cannot stamp CI release artifact:\n{dirty[:400]}")

    template_path = repo_root / template_rel_path
    if not template_path.is_file():
        raise StampError(f"Release template missing: {template_path}")
    template_raw = template_path.read_bytes()
    template = json.loads(template_raw.decode("utf-8"))

    if template.get("schema") != TEMPLATE_SCHEMA:
        raise StampError(f"Unsupported template schema: {template.get('schema')!r}")
    if template.get("target_environment") != "prod":
        raise StampError(f"REFUSED: template target_environment must be 'prod', got {template.get('target_environment')!r}")
    if "backend_repo_commit" in template:
        raise StampError("REFUSED: committed template must NOT self-reference backend_repo_commit")

    base_images = template["base_images"]
    if head_sha == base_images["backend_base_git_revision"]:
        raise StampError("REFUSED: HEAD cannot equal stale backend_base_git_revision")
    pinned_engine_commit = str(template.get("pinned_engine_commit", ""))
    if not HEX40_RE.match(pinned_engine_commit) or pinned_engine_commit == base_images["engine_base_git_revision"]:
        raise StampError("REFUSED: pinned_engine_commit invalid or equals stale engine_base_git_revision")

    # 2. Independent CI engine checkout verification & tree/file inventory attestation
    if engine_repo_root is None:
        raise StampError("REFUSED: engine_repo_root is required for independent CI engine attestation")
    eng_head = _git(engine_repo_root, "rev-parse", "--verify", "HEAD").strip()
    if eng_head != pinned_engine_commit:
        raise StampError(f"REFUSED: engine checkout {eng_head} != pinned_engine_commit {pinned_engine_commit}")
    eng_dirty = _git(engine_repo_root, "status", "--porcelain", "--untracked-files=all").strip()
    if eng_dirty:
        raise StampError(f"REFUSED: dirty engine working tree cannot stamp CI release artifact:\n{eng_dirty[:400]}")
    eng_tree_oid = _git(
        engine_repo_root, "rev-parse", "--verify", f"{pinned_engine_commit}:{engine_subdir}/uzcure_v4"
    ).strip()
    if not HEX40_RE.match(eng_tree_oid):
        raise StampError(f"REFUSED: invalid engine git tree OID: {eng_tree_oid!r}")
    eng_pkg_root = engine_repo_root / engine_subdir / "uzcure_v4"
    engine_files = {f"uzcure_v4/{k}": v for k, v in collect_overlay_dir(eng_pkg_root).items()}
    engine_content_sha = component_content_sha256(engine_files)
    engine_file_hashes = {k: sha256_lf(v) for k, v in sorted(engine_files.items())}

    # 3. Backend & rescue overlay verification
    overlay_dir = repo_root / template["overlay_dir"]
    overlay_files = collect_overlay_dir(overlay_dir)
    alembic = template["alembic"]
    for forbidden in alembic.get("forbidden_files") or []:
        if forbidden in overlay_files:
            raise StampError(f"REFUSED: forbidden retired file present in overlay: {forbidden}")
    rescue_files: dict[str, bytes] = {}
    for req in alembic["required_rescue_files"]:
        if req not in overlay_files:
            raise StampError(f"REFUSED: required rescue file missing from overlay: {req}")
        rescue_files[req] = overlay_files[req]
    if "alembic/HEAD" in rescue_files:
        head_txt = rescue_files["alembic/HEAD"].decode("utf-8").strip()
        if head_txt != alembic["target_head"]:
            raise StampError(f"REFUSED: overlay alembic/HEAD={head_txt!r} != target_head={alembic['target_head']!r}")

    backend_content_sha = component_content_sha256(overlay_files)
    rescue_content_sha = component_content_sha256(rescue_files)
    backend_file_hashes = {k: sha256_lf(v) for k, v in sorted(overlay_files.items())}
    rescue_file_hashes = {k: sha256_lf(v) for k, v in sorted(rescue_files.items())}

    # Verify committed overlay manifest matches overlay directory byte-for-byte
    overlay_manifest_path = repo_root / template["overlay_manifest_path"]
    if not overlay_manifest_path.is_file():
        raise StampError(f"Committed overlay manifest missing: {overlay_manifest_path}")
    om_raw = overlay_manifest_path.read_bytes()
    om_doc = json.loads(om_raw.decode("utf-8"))
    if om_doc.get("overlay_content_sha256") != backend_content_sha:
        raise StampError("REFUSED: committed overlay_manifest overlay_content_sha256 mismatch")
    if om_doc.get("rescue_content_sha256") != rescue_content_sha:
        raise StampError("REFUSED: committed overlay_manifest rescue_content_sha256 mismatch")

    base_git_rev = base_images["backend_base_git_revision"]
    artifact: dict[str, Any] = {
        **{k: v for k, v in template.items() if k != "schema"},
        "schema": ARTIFACT_SCHEMA,
        "ci_attestation": {
            "backend_repo_commit": head_sha,
            "backend_ref": actual_ref,
            "ci_run_id": str(ci_run_id),
            "ci_run_attempt": str(ci_run_attempt),
            "template_path": template_rel_path.replace("\\", "/"),
            "template_sha256": sha256_lf(template_raw),
            "overlay_manifest_sha256": sha256_lf(om_raw),
            "backend_content_sha256": backend_content_sha,
            "backend_file_hashes": backend_file_hashes,
            "rescue_content_sha256": rescue_content_sha,
            "rescue_file_hashes": rescue_file_hashes,
            "backend_oci_revision": f"{base_git_rev[:12]}+overlay.{head_sha[:12]}",
            "rescue_oci_revision": f"{base_git_rev[:12]}+rescue.{head_sha[:12]}",
            "overlay_file_count": len(overlay_files),
            "rescue_file_count": len(rescue_files),
            "engine_repo_commit": pinned_engine_commit,
            "engine_tree_oid": eng_tree_oid,
            "engine_content_sha256": engine_content_sha,
            "engine_file_hashes": engine_file_hashes,
            "engine_file_count": len(engine_files),
        },
    }

    out_dir.mkdir(parents=True, exist_ok=True)
    out_manifest = out_dir / "stamped-release-manifest.json"
    encoded = (json.dumps(artifact, indent=2, sort_keys=True) + "\n").encode("utf-8")
    out_manifest.write_bytes(encoded)
    digest = hashlib.sha256(encoded).hexdigest()
    (out_dir / "stamped-release-manifest.json.sha256").write_text(
        f"{digest}  stamped-release-manifest.json\n", encoding="utf-8", newline="\n"
    )
    return {
        "stamped": True,
        "backend_repo_commit": head_sha,
        "backend_ref": actual_ref,
        "artifact_path": str(out_manifest),
        "artifact_sha256": digest,
        "backend_content_sha256": backend_content_sha,
        "rescue_content_sha256": rescue_content_sha,
        "engine_repo_commit": pinned_engine_commit,
        "engine_tree_oid": eng_tree_oid,
        "engine_content_sha256": engine_content_sha,
        "engine_file_count": len(engine_files),
    }


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="Stamp non-self-referential CI release manifest artifact (with independent engine attestation).")
    p.add_argument("--repo-root", type=Path, required=True)
    p.add_argument("--engine-repo-root", type=Path, required=True)
    p.add_argument("--template", default="ops/releases/prod-release-template.json")
    p.add_argument("--actual-ref", required=True)
    p.add_argument("--ci-run-id", required=True)
    p.add_argument("--ci-run-attempt", default="1")
    p.add_argument("--out-dir", type=Path, required=True)
    p.add_argument("--expected-sha", required=True)
    p.add_argument("--engine-subdir", default="uzcure-v4-engine")
    args = p.parse_args(argv)
    try:
        res = stamp_artifact(
            repo_root=args.repo_root,
            engine_repo_root=args.engine_repo_root,
            template_rel_path=args.template,
            actual_ref=args.actual_ref,
            ci_run_id=args.ci_run_id,
            ci_run_attempt=args.ci_run_attempt,
            out_dir=args.out_dir,
            expected_sha=args.expected_sha,
            engine_subdir=args.engine_subdir,
        )
    except (StampError, KeyError, json.JSONDecodeError) as exc:
        print(json.dumps({"stamped": False, "error": str(exc)}), file=sys.stderr)
        return 2
    print(json.dumps(res, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
