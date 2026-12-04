#!/usr/bin/env python3
"""Fail-closed v2 CI artifact & same-SHA workflow gate for production deploys.

Fixes all v1 gate flaws:
1. Non-self-referential: verifies an immutable CI-stamped artifact downloaded from the
   exact successful CI run against the ACTUAL checked-out git HEAD, committed template
   SHA-256, and committed overlay files.
2. No fake `--ref main` constant: requires and validates the ACTUAL event ref / branch
   AND `head_repository == expected_repo` (refuses PRs, forks, non-main branches).
3. Same-SHA multi-workflow green gate: verifies BOTH `CI` (exact `ci_run_id` AND latest
   run on that SHA is completed/success — retries/failures fail closed!) AND `secret-scan`
   on the exact same `head_sha` and `main` branch.
4. Production-only fail-closed: refuses staging/preview/dev anywhere.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
from typing import Any
import urllib.request

from stamp_ci_release_artifact import ARTIFACT_SCHEMA, collect_overlay_dir, component_content_sha256, sha256_lf

HEX40_RE = re.compile(r"^[0-9a-f]{40}$")
FORBIDDEN_TOKENS = ("staging", "preview", "dev", "local", "test")


class GateError(RuntimeError):
    """Raised when any fail-closed production deployment gate fails."""


def _git(repo: Path, *args: str) -> str:
    proc = subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True, check=False)
    if proc.returncode != 0:
        raise GateError(f"git {' '.join(args)} failed: {proc.stderr.strip()}")
    return proc.stdout


def fetch_github_runs(repo: str, head_sha: str, token: str, api_base: str) -> list[dict[str, Any]]:
    url = f"{api_base.rstrip('/')}/repos/{repo}/actions/runs?head_sha={head_sha}&per_page=100"
    req = urllib.request.Request(
        url,
        headers={
            "Accept": "application/vnd.github+json",
            "Authorization": f"Bearer {token}",
            "X-GitHub-Api-Version": "2022-11-28",
        },
    )
    with urllib.request.urlopen(req, timeout=30) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    runs = data.get("workflow_runs")
    if not isinstance(runs, list):
        raise GateError("REFUSED: invalid GitHub workflow_runs response")
    return runs


def verify_ci_artifact_and_checkout(
    *,
    repo_root: Path,
    artifact_manifest_path: Path,
    artifact_sha256_path: Path,
    target_env: str,
    actual_event: str,
    actual_ref: str,
    actual_head_repo: str,
    expected_ci_run_id: str,
    confirm_release_id: str | None = None,
    runs_fixture: Path | None = None,
    github_token: str | None = None,
    api_base: str = "https://api.github.com",
) -> dict[str, Any]:
    # 1. Production-only & ref/event/fork guards
    if target_env != "prod":
        raise GateError(f"REFUSED: target_env must be 'prod', got {target_env!r}")
    if actual_ref not in ("refs/heads/main", "main"):
        raise GateError(f"REFUSED: actual ref must be main, got {actual_ref!r}")
    if actual_event not in ("push", "workflow_dispatch"):
        raise GateError(f"REFUSED: triggering event must be push or workflow_dispatch (never pull_request), got {actual_event!r}")

    # 2. Verify downloaded CI artifact digest
    raw_artifact = artifact_manifest_path.read_bytes()
    actual_artifact_sha = hashlib.sha256(raw_artifact).hexdigest()
    expected_line = artifact_sha256_path.read_text(encoding="utf-8").strip().split()[0]
    if actual_artifact_sha != expected_line:
        raise GateError(f"REFUSED: CI artifact SHA-256 mismatch ({actual_artifact_sha} != {expected_line})")

    doc = json.loads(raw_artifact.decode("utf-8"))
    if doc.get("schema") != ARTIFACT_SCHEMA:
        raise GateError(f"REFUSED: unsupported CI artifact schema {doc.get('schema')!r}")
    if doc.get("target_environment") != "prod":
        raise GateError(f"REFUSED: artifact target_environment != 'prod'")
    release_id = str(doc.get("release_id", ""))
    if not release_id or any(t in release_id.lower() for t in FORBIDDEN_TOKENS):
        raise GateError(f"REFUSED: forbidden release_id {release_id!r}")
    if confirm_release_id and confirm_release_id != release_id:
        raise GateError(f"REFUSED: confirm_release_id {confirm_release_id!r} != artifact {release_id!r}")

    expected_repo = doc["backend_repo"]
    if actual_head_repo != expected_repo:
        raise GateError(f"REFUSED: fork/external repo rejected ({actual_head_repo!r} != {expected_repo!r})")

    att = doc.get("ci_attestation") or {}
    target_sha = str(att.get("backend_repo_commit", ""))
    if not HEX40_RE.match(target_sha):
        raise GateError(f"REFUSED: invalid artifact backend_repo_commit {target_sha!r}")
    if str(att.get("ci_run_id")) != str(expected_ci_run_id):
        raise GateError(f"REFUSED: artifact ci_run_id {att.get('ci_run_id')!r} != expected {expected_ci_run_id!r}")
    if att.get("backend_ref") not in ("refs/heads/main", "main"):
        raise GateError(f"REFUSED: artifact was stamped on non-main ref {att.get('backend_ref')!r}")

    # 3. Verify ACTUAL checked-out runner tree matches artifact byte-for-byte
    checkout_head = _git(repo_root, "rev-parse", "--verify", "HEAD").strip()
    if checkout_head != target_sha:
        raise GateError(f"REFUSED: checked-out HEAD {checkout_head} != artifact commit {target_sha}")
    dirty = _git(repo_root, "status", "--porcelain", "--untracked-files=all").strip()
    if dirty:
        raise GateError("REFUSED: runner checkout is dirty")

    template_path = repo_root / att["template_path"]
    if not template_path.is_file() or sha256_lf(template_path.read_bytes()) != att["template_sha256"]:
        raise GateError("REFUSED: checked-out template does not match CI artifact template_sha256")
    overlay_files = collect_overlay_dir(repo_root / doc["overlay_dir"])
    if component_content_sha256(overlay_files) != att["backend_content_sha256"]:
        raise GateError("REFUSED: checked-out overlay content does not match CI artifact backend_content_sha256")
    rescue_files = {k: overlay_files[k] for k in doc["alembic"]["required_rescue_files"]}
    if component_content_sha256(rescue_files) != att["rescue_content_sha256"]:
        raise GateError("REFUSED: checked-out rescue subset does not match CI artifact rescue_content_sha256")

    # 4. Verify SAME-SHA green runs for ALL required workflows (CI + secret-scan), fail-closed on retries/forks
    if runs_fixture is not None:
        fx = json.loads(runs_fixture.read_text(encoding="utf-8"))
        runs = fx.get("workflow_runs", fx) if isinstance(fx, dict) else fx
    else:
        token = github_token or os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN") or ""
        if not token:
            raise GateError("REFUSED: GITHUB_TOKEN required to verify same-SHA CI/secret-scan status")
        runs = fetch_github_runs(expected_repo, target_sha, token, api_base)

    required_wfs = list(doc.get("required_ci_workflows") or [])
    for wf in ("CI", "secret-scan"):
        if wf not in required_wfs:
            raise GateError(f"REFUSED: required workflow {wf!r} missing from artifact")

    verified_wfs: dict[str, dict[str, Any]] = {}
    for wf_name in required_wfs:
        expected_path = {"CI": ".github/workflows/ci.yml",
                         "secret-scan": ".github/workflows/secret-scan.yml"}.get(wf_name)
        matching = [
            r for r in runs
            if r.get("name") == wf_name
            and (expected_path is None or r.get("path") == expected_path)
            and r.get("head_sha") == target_sha
            and r.get("head_branch") == "main"
            and r.get("event") in ("push", "workflow_dispatch")
            and (r.get("head_repository") or {}).get("full_name") == expected_repo
        ]
        if not matching:
            raise GateError(f"REFUSED: no trusted main-branch run for {wf_name!r} on SHA {target_sha}")
        matching.sort(key=lambda r: (int(r.get("run_number", 0)), int(r.get("run_attempt", 1)), int(r.get("id", 0))), reverse=True)
        latest = matching[0]
        if latest.get("status") != "completed" or latest.get("conclusion") != "success":
            raise GateError(
                f"REFUSED: latest {wf_name!r} run {latest.get('id')} on {target_sha} is "
                f"{latest.get('status')}/{latest.get('conclusion')} (retries/failures fail closed)"
            )
        if wf_name == "CI" and str(latest.get("id")) != str(expected_ci_run_id):
            raise GateError(
                f"REFUSED: expected CI run {expected_ci_run_id} is superseded by run {latest.get('id')}"
            )
        if wf_name == "CI" and str(latest.get("run_attempt")) != str(att.get("ci_run_attempt")):
            raise GateError("REFUSED: artifact CI attempt does not match the latest successful run attempt")
        verified_wfs[wf_name] = {
            "id": latest.get("id"),
            "run_number": latest.get("run_number"),
            "run_attempt": latest.get("run_attempt", 1),
            "head_sha": target_sha,
            "conclusion": latest.get("conclusion"),
        }

    return {
        "gate_passed": True,
        "release_id": release_id,
        "target_sha": target_sha,
        "artifact_sha256": actual_artifact_sha,
        "verified_workflows": verified_wfs,
    }


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="Fail-closed v2 CI artifact + same-SHA workflow gate.")
    p.add_argument("--repo-root", type=Path, required=True)
    p.add_argument("--artifact-manifest", type=Path, required=True)
    p.add_argument("--artifact-sha256", type=Path, required=True)
    p.add_argument("--environment", required=True)
    p.add_argument("--actual-event", required=True)
    p.add_argument("--actual-ref", required=True)
    p.add_argument("--actual-head-repo", required=True)
    p.add_argument("--ci-run-id", required=True)
    p.add_argument("--confirm-release-id", default=None)
    p.add_argument("--runs-fixture", type=Path, default=None)
    p.add_argument("--api-base", default=os.environ.get("GITHUB_API_URL", "https://api.github.com"))
    args = p.parse_args(argv)
    try:
        res = verify_ci_artifact_and_checkout(
            repo_root=args.repo_root,
            artifact_manifest_path=args.artifact_manifest,
            artifact_sha256_path=args.artifact_sha256,
            target_env=args.environment,
            actual_event=args.actual_event,
            actual_ref=args.actual_ref,
            actual_head_repo=args.actual_head_repo,
            expected_ci_run_id=args.ci_run_id,
            confirm_release_id=args.confirm_release_id,
            runs_fixture=args.runs_fixture,
            api_base=args.api_base,
        )
    except (GateError, KeyError, json.JSONDecodeError) as exc:
        print(json.dumps({"gate_passed": False, "error": str(exc)}), file=sys.stderr)
        return 2
    print(json.dumps(res, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
