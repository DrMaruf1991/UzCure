#!/usr/bin/env python3
"""Privileged root-side independent GitHub CI run & artifact authenticator (V11 final).

Closes all V10 independent review findings:
1. Exact workflow artifact naming: derives `prod-release-manifest-{target_sha}-attempt-{run_attempt}`
   from the independently authenticated latest green `CI` run's `head_sha` and `run_attempt`
   (matching `ci.yml` upload & `deploy-hetzner-production.yml` download; rejects stale attempts).
2. Strict HTTPS-only redirect handler (`_StrictHttpsStripAuthRedirect`):
   - Rejects ALL non-HTTPS redirects (prevents HTTPS->HTTP token downgrade on same netloc).
   - Compares full `(scheme, hostname, port)` origin and strips `Authorization` (both `headers`
     and `unredirected_hdrs`) on any cross-origin redirect (external HTTPS blob download receives
     no GitHub token).
3. Bounded pagination (`MAX_PAGES = 10`) for both workflow runs and artifacts via GitHub `Link`
   `rel="next"` headers (every `next` URL strictly pinned to `https://api.github.com`).
4. Protected stdin (fd 0) token transport (`--token-stdin`): consumes workflow's short-lived
   read-only `GITHUB_TOKEN` once from stdin — zero persisted broad root PAT required!
   (`--token-file` remains optional compatibility only, not a deployment prerequisite.)
"""
from __future__ import annotations

import argparse
import hashlib
import io
import json
import os
from pathlib import Path
import re
import sys
from typing import Any
import urllib.parse
import urllib.request
import zipfile

FIXED_GITHUB_API_ORIGIN = "https://api.github.com"
FIXED_BACKEND_REPO = "DrMaruf1991/myrehab-backend"
FIXED_WORKFLOW_PATHS = {
    "CI": ".github/workflows/ci.yml",
    "secret-scan": ".github/workflows/secret-scan.yml",
}
ARTIFACT_SCHEMA = "uzcure-ci-stamped-release-manifest/3"
HEX40_RE = re.compile(r"^[0-9a-f]{40}$")
POS_INT_RE = re.compile(r"^[1-9][0-9]{0,19}$")
LINK_NEXT_RE = re.compile(r'<([^>]+)>\s*;\s*rel="next"')
MAX_PAGES = 10


class RootAuthError(RuntimeError):
    """Raised when privileged root authentication of CI run or artifact fails."""


def _full_origin(parsed: urllib.parse.ParseResult) -> tuple[str, str, int]:
    scheme = (parsed.scheme or "").lower()
    host = (parsed.hostname or "").lower()
    port = parsed.port if parsed.port is not None else (443 if scheme == "https" else 80)
    return (scheme, host, port)


def _assert_fixed_github_api_url(url: str) -> None:
    parsed = urllib.parse.urlparse(url)
    if _full_origin(parsed) != ("https", "api.github.com", 443):
        raise RootAuthError(f"REFUSED: disallowed GitHub API origin: {parsed.scheme}://{parsed.netloc}")


class _StrictHttpsStripAuthRedirect(urllib.request.HTTPRedirectHandler):
    """Refuses ALL non-HTTPS redirects and strips Authorization on any cross-origin redirect."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        old_p = urllib.parse.urlparse(req.full_url)
        new_p = urllib.parse.urlparse(newurl)
        if (new_p.scheme or "").lower() != "https":
            raise RootAuthError(
                f"REFUSED: non-HTTPS redirect rejected ({new_p.scheme}://{new_p.netloc})"
            )
        new_req = super().redirect_request(req, fp, code, msg, headers, newurl)
        if new_req is None:
            return None
        if _full_origin(old_p) != _full_origin(new_p):
            for hdr_map in (new_req.headers, new_req.unredirected_hdrs):
                for k in list(hdr_map.keys()):
                    if k.lower() == "authorization":
                        del hdr_map[k]
        return new_req


def _parse_next_link(link_header: str | None) -> str | None:
    if not link_header:
        return None
    m = LINK_NEXT_RE.search(link_header)
    if not m:
        return None
    next_url = m.group(1).strip()
    _assert_fixed_github_api_url(next_url)
    return next_url


def _load_token(*, token_stdin: bool, token_file: Path | None) -> str:
    if token_stdin:
        raw = sys.stdin.read()
        token = raw.strip()
        if not token or "\n" in token or "\r" in token:
            raise RootAuthError("REFUSED: empty or malformed GitHub token on stdin")
        return token
    if token_file is not None:
        if not token_file.is_file() or token_file.is_symlink():
            raise RootAuthError(f"REFUSED: GitHub token file missing or symlink: {token_file}")
        token = token_file.read_text(encoding="utf-8").strip()
        if not token:
            raise RootAuthError("REFUSED: GitHub token file is empty")
        return token
    raise RootAuthError("REFUSED: --token-stdin (preferred) or --token-file required for GitHub API auth")


def _github_get_with_headers(url: str, token: str) -> tuple[bytes, dict[str, str]]:
    _assert_fixed_github_api_url(url)
    opener = urllib.request.build_opener(_StrictHttpsStripAuthRedirect)
    req = urllib.request.Request(
        url,
        headers={
            "Accept": "application/vnd.github+json",
            "Authorization": f"Bearer {token}",
            "X-GitHub-Api-Version": "2022-11-28",
            "User-Agent": "uzcure-root-prod-release-v11",
        },
    )
    with opener.open(req, timeout=30) as resp:
        hdrs = {k.lower(): v for k, v in resp.headers.items()}
        return resp.read(), hdrs


def _fetch_paginated_list(
    *,
    initial_url: str,
    list_key: str,
    token: str,
) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    url: str | None = initial_url
    for _ in range(MAX_PAGES):
        if url is None:
            break
        raw, hdrs = _github_get_with_headers(url, token)
        doc = json.loads(raw.decode("utf-8"))
        page_items = doc.get(list_key)
        if not isinstance(page_items, list):
            raise RootAuthError(f"REFUSED: invalid {list_key} payload from GitHub API")
        items.extend(page_items)
        url = _parse_next_link(hdrs.get("link"))
    else:
        if url is not None:
            raise RootAuthError(f"REFUSED: GitHub API {list_key} exceeded bounded pagination limit ({MAX_PAGES} pages)")
    return items


def _load_paginated_fixture(fixture_dir: Path, first_file: str, list_key: str) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    cur: str | None = first_file
    seen: set[str] = set()
    for _ in range(MAX_PAGES):
        if cur is None:
            break
        if cur in seen or "/" in cur or "\\" in cur or ".." in cur:
            raise RootAuthError(f"REFUSED: invalid fixture page reference: {cur!r}")
        seen.add(cur)
        doc = json.loads((fixture_dir / cur).read_text(encoding="utf-8"))
        page_items = doc.get(list_key, doc) if isinstance(doc, dict) else doc
        if not isinstance(page_items, list):
            raise RootAuthError(f"REFUSED: invalid fixture {list_key} page")
        items.extend(page_items)
        cur = doc.get("next_page_file") if isinstance(doc, dict) else None
    else:
        if cur is not None:
            raise RootAuthError(f"REFUSED: fixture {list_key} exceeded bounded pagination limit ({MAX_PAGES} pages)")
    return items


def _fetch_runs(
    *,
    target_sha: str,
    token: str | None,
    test_api_fixture_dir: Path | None,
) -> list[dict[str, Any]]:
    if test_api_fixture_dir is not None:
        if os.environ.get("ORCH_ISOLATED_TEST_MODE") != "1":
            raise RootAuthError("REFUSED: --test-api-fixture-dir requires ORCH_ISOLATED_TEST_MODE=1")
        return _load_paginated_fixture(test_api_fixture_dir, "workflow_runs.json", "workflow_runs")
    assert token is not None
    runs_url = f"{FIXED_GITHUB_API_ORIGIN}/repos/{FIXED_BACKEND_REPO}/actions/runs?head_sha={target_sha}&per_page=100"
    return _fetch_paginated_list(initial_url=runs_url, list_key="workflow_runs", token=token)


def _fetch_artifact_zip(
    *,
    ci_run_id: str,
    expected_artifact_name: str,
    token: str | None,
    test_api_fixture_dir: Path | None,
) -> bytes:
    if test_api_fixture_dir is not None:
        if os.environ.get("ORCH_ISOLATED_TEST_MODE") != "1":
            raise RootAuthError("REFUSED: --test-api-fixture-dir requires ORCH_ISOLATED_TEST_MODE=1")
        arts = _load_paginated_fixture(test_api_fixture_dir, "artifacts.json", "artifacts")
        matching = [a for a in arts if a.get("name") == expected_artifact_name and not a.get("expired")]
        if len(matching) != 1:
            raise RootAuthError(
                f"REFUSED: expected exactly 1 non-expired {expected_artifact_name!r} artifact, got {len(matching)}"
            )
        zip_rel = matching[0].get("fixture_zip_file", "")
        if not zip_rel or "/" in zip_rel or "\\" in zip_rel or ".." in zip_rel:
            raise RootAuthError("REFUSED: invalid fixture_zip_file name")
        return (test_api_fixture_dir / zip_rel).read_bytes()

    assert token is not None
    arts_url = f"{FIXED_GITHUB_API_ORIGIN}/repos/{FIXED_BACKEND_REPO}/actions/runs/{ci_run_id}/artifacts?per_page=100"
    arts = _fetch_paginated_list(initial_url=arts_url, list_key="artifacts", token=token)
    matching = [a for a in arts if a.get("name") == expected_artifact_name and not a.get("expired")]
    if len(matching) != 1:
        raise RootAuthError(
            f"REFUSED: expected exactly 1 non-expired {expected_artifact_name!r} artifact, got {len(matching)}"
        )
    art_id = str(matching[0].get("id", ""))
    if not POS_INT_RE.match(art_id):
        raise RootAuthError(f"REFUSED: invalid artifact id {art_id!r}")
    dl_url = f"{FIXED_GITHUB_API_ORIGIN}/repos/{FIXED_BACKEND_REPO}/actions/artifacts/{art_id}/zip"
    zip_bytes, _ = _github_get_with_headers(dl_url, token)
    return zip_bytes


def authenticate_ci_artifact(
    *,
    ci_run_id: str,
    target_sha: str,
    release_id: str,
    runner_manifest_path: Path,
    out_authenticated_manifest: Path,
    token_stdin: bool = False,
    token_file: Path | None = None,
    test_api_fixture_dir: Path | None = None,
) -> dict[str, Any]:
    if not POS_INT_RE.match(str(ci_run_id)):
        raise RootAuthError(f"REFUSED: invalid ci_run_id: {ci_run_id!r}")
    if not HEX40_RE.match(str(target_sha)):
        raise RootAuthError(f"REFUSED: invalid target_sha: {target_sha!r}")

    token: str | None = None
    if test_api_fixture_dir is not None:
        if token_stdin:
            # Consume & validate stdin token even in doubled transport mode (never log it!)
            _ = _load_token(token_stdin=True, token_file=None)
    else:
        token = _load_token(token_stdin=token_stdin, token_file=token_file)

    # 1. Independently authenticate latest CI + secret-scan runs (across all bounded pages!)
    runs = _fetch_runs(target_sha=target_sha, token=token, test_api_fixture_dir=test_api_fixture_dir)
    verified_wfs: dict[str, dict[str, Any]] = {}
    for wf_name, wf_path in FIXED_WORKFLOW_PATHS.items():
        matching = [
            r for r in runs
            if r.get("name") == wf_name
            and r.get("path") == wf_path
            and r.get("head_sha") == target_sha
            and r.get("head_branch") == "main"
            and r.get("event") in ("push", "workflow_dispatch")
            and (r.get("head_repository") or {}).get("full_name") == FIXED_BACKEND_REPO
        ]
        if not matching:
            raise RootAuthError(f"REFUSED: no authenticated main-branch {wf_name!r} run on {FIXED_BACKEND_REPO}@{target_sha}")
        matching.sort(
            key=lambda r: (int(r.get("run_number", 0)), int(r.get("run_attempt", 1)), int(r.get("id", 0))),
            reverse=True,
        )
        latest = matching[0]
        if latest.get("status") != "completed" or latest.get("conclusion") != "success":
            raise RootAuthError(
                f"REFUSED: latest {wf_name!r} run {latest.get('id')} is {latest.get('status')}/{latest.get('conclusion')}"
            )
        if wf_name == "CI" and str(latest.get("id")) != str(ci_run_id):
            raise RootAuthError(
                f"REFUSED: requested CI run {ci_run_id} is not the latest authenticated CI run ({latest.get('id')})"
            )
        verified_wfs[wf_name] = {
            "id": int(latest["id"]),
            "run_attempt": int(latest.get("run_attempt", 1)),
            "head_sha": target_sha,
        }

    # 2. Derive EXACT workflow artifact name from authenticated (target_sha, latest CI run_attempt)
    auth_attempt = verified_wfs["CI"]["run_attempt"]
    expected_artifact_name = f"prod-release-manifest-{target_sha}-attempt-{auth_attempt}"
    zip_bytes = _fetch_artifact_zip(
        ci_run_id=str(ci_run_id),
        expected_artifact_name=expected_artifact_name,
        token=token,
        test_api_fixture_dir=test_api_fixture_dir,
    )

    # 3. Extract and verify immutable manifest + .sha256 from authenticated artifact zip
    with zipfile.ZipFile(io.BytesIO(zip_bytes), "r") as zf:
        names = [zi.filename for zi in zf.infolist() if not zi.is_dir()]
        for n in names:
            if n.startswith("/") or ".." in Path(n).parts:
                raise RootAuthError(f"REFUSED: unsafe path in CI artifact zip: {n!r}")
        if "stamped-release-manifest.json" not in names or "stamped-release-manifest.json.sha256" not in names:
            raise RootAuthError("REFUSED: CI artifact zip missing stamped-release-manifest.json or .sha256")
        auth_manifest_bytes = zf.read("stamped-release-manifest.json")
        auth_sha_line = zf.read("stamped-release-manifest.json.sha256").decode("utf-8").strip().split()[0]

    actual_auth_sha = hashlib.sha256(auth_manifest_bytes).hexdigest()
    if actual_auth_sha != auth_sha_line:
        raise RootAuthError(f"REFUSED: authenticated CI artifact SHA-256 mismatch ({actual_auth_sha} != {auth_sha_line})")

    doc = json.loads(auth_manifest_bytes.decode("utf-8"))
    if doc.get("schema") != ARTIFACT_SCHEMA:
        raise RootAuthError(f"REFUSED: authenticated CI artifact schema {doc.get('schema')!r} != {ARTIFACT_SCHEMA!r}")
    if doc.get("target_environment") != "prod":
        raise RootAuthError("REFUSED: authenticated CI artifact target_environment != 'prod'")
    if doc.get("release_id") != release_id:
        raise RootAuthError(f"REFUSED: authenticated CI artifact release_id {doc.get('release_id')!r} != {release_id!r}")
    att = doc.get("ci_attestation") or {}
    if att.get("backend_repo_commit") != target_sha:
        raise RootAuthError("REFUSED: authenticated CI artifact backend_repo_commit != TARGET_SHA")
    if att.get("backend_ref") != "refs/heads/main":
        raise RootAuthError("REFUSED: authenticated CI artifact backend_ref != refs/heads/main")
    if str(att.get("ci_run_id")) != str(ci_run_id):
        raise RootAuthError("REFUSED: authenticated CI artifact ci_run_id mismatch")
    if str(att.get("ci_run_attempt")) != str(auth_attempt):
        raise RootAuthError("REFUSED: authenticated CI artifact ci_run_attempt != current authenticated run_attempt")

    # 4. Exact byte comparison against runner-supplied manifest
    runner_bytes = runner_manifest_path.read_bytes()
    if runner_bytes != auth_manifest_bytes:
        raise RootAuthError(
            f"REFUSED: runner manifest bytes ({hashlib.sha256(runner_bytes).hexdigest()}) != "
            f"root-authenticated GitHub CI artifact bytes ({actual_auth_sha})"
        )

    out_authenticated_manifest.write_bytes(auth_manifest_bytes)
    return {
        "authenticated": True,
        "origin": FIXED_GITHUB_API_ORIGIN if test_api_fixture_dir is None else "test-api-fixture-double",
        "repo": FIXED_BACKEND_REPO,
        "artifact_name": expected_artifact_name,
        "ci_run_id": int(ci_run_id),
        "ci_run_attempt": auth_attempt,
        "manifest_sha256": actual_auth_sha,
        "verified_workflows": verified_wfs,
    }


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="Privileged root independent GitHub CI run & artifact authenticator (V11).")
    p.add_argument("--ci-run-id", required=True)
    p.add_argument("--target-sha", required=True)
    p.add_argument("--release-id", required=True)
    p.add_argument("--runner-manifest", type=Path, required=True)
    p.add_argument("--out-manifest", type=Path, required=True)
    p.add_argument("--token-stdin", action="store_true", help="Read short-lived GitHub token once from stdin (fd 0)")
    p.add_argument("--token-file", type=Path, default=None, help="Optional root token file fallback (not required)")
    p.add_argument("--test-api-fixture-dir", type=Path, default=None)
    args = p.parse_args(argv)
    try:
        res = authenticate_ci_artifact(
            ci_run_id=args.ci_run_id,
            target_sha=args.target_sha,
            release_id=args.release_id,
            runner_manifest_path=args.runner_manifest,
            out_authenticated_manifest=args.out_manifest,
            token_stdin=args.token_stdin,
            token_file=args.token_file,
            test_api_fixture_dir=args.test_api_fixture_dir,
        )
    except (RootAuthError, KeyError, ValueError, zipfile.BadZipFile, json.JSONDecodeError, OSError) as exc:
        print(json.dumps({"authenticated": False, "error": str(exc)}), file=sys.stderr)
        return 2
    print(json.dumps(res, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
