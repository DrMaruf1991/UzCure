#!/usr/bin/env python3
"""Require all CI dependencies and the exact-SHA secret scan before release stamping."""
from __future__ import annotations

import argparse
import json
import os
import re
import time
import urllib.parse
import urllib.request

REQUIRED_JOBS = ("migration-guard", "lint", "dependency-audit", "test", "test-postgres", "deploy-decision", "engine-tests")


class PrerequisiteError(RuntimeError):
    pass


def require_jobs(needs: dict) -> None:
    if not isinstance(needs, dict) or set(needs) != set(REQUIRED_JOBS):
        raise PrerequisiteError("Required CI dependency set is missing or changed")
    bad = {name: value.get("result") if isinstance(value, dict) else None
           for name, value in needs.items()
           if not isinstance(value, dict) or value.get("result") != "success"}
    if bad:
        raise PrerequisiteError(f"All required jobs must succeed, including matrix aggregate: {bad}")


def scan_state(runs: list[dict], repo: str, sha: str) -> str:
    trusted = [run for run in runs if run.get("name") == "secret-scan"
               and run.get("path") == ".github/workflows/secret-scan.yml"
               and run.get("head_sha") == sha and run.get("head_branch") == "main"
               and run.get("event") == "push"
               and (run.get("head_repository") or {}).get("full_name") == repo]
    if not trusted:
        return "pending"
    latest = max(trusted, key=lambda run: (int(run.get("run_number", 0)),
                                         int(run.get("run_attempt", 0)), int(run.get("id", 0))))
    if latest.get("status") != "completed":
        return "pending"
    if latest.get("conclusion") != "success":
        raise PrerequisiteError(f"Exact-SHA secret scan did not succeed: {latest.get('conclusion')}")
    return "success"


def wait_for_scan(fetch, repo: str, sha: str, *, timeout: float = 660,
                  interval: float = 10, clock=time.monotonic, sleep=time.sleep) -> None:
    deadline = clock() + timeout
    while True:
        if scan_state(fetch(), repo, sha) == "success":
            return
        remaining = deadline - clock()
        if remaining <= 0:
            raise PrerequisiteError("Exact-SHA secret scan did not complete within the bounded wait")
        sleep(min(interval, remaining))


def github_scan_runs(repo: str, sha: str, token: str, api_base: str) -> list[dict]:
    # Restrict to the actual workflow path; collect all pages instead of treating
    # the first hundred runs as the whole candidate population.
    runs = []
    for page in range(1, 101):
        query = urllib.parse.urlencode({"head_sha": sha, "event": "push", "per_page": 100, "page": page})
        url = f"{api_base.rstrip('/')}/repos/{repo}/actions/workflows/secret-scan.yml/runs?{query}"
        request = urllib.request.Request(url, headers={"Authorization": f"Bearer {token}",
            "Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28"})
        with urllib.request.urlopen(request, timeout=30) as response:
            payload = json.load(response)
        chunk = payload.get("workflow_runs")
        if not isinstance(chunk, list):
            raise PrerequisiteError("Invalid workflow runs response")
        runs.extend(chunk)
        if len(chunk) < 100:
            return runs
    raise PrerequisiteError("Secret-scan history exceeds bounded pagination")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--wait-secret-scan", action="store_true")
    args = parser.parse_args()
    try:
        require_jobs(json.loads(os.environ["CI_NEEDS_JSON"]))
        if args.wait_secret_scan:
            repo, sha = os.environ["GITHUB_REPOSITORY"], os.environ["GITHUB_SHA"]
            if not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", repo) or not re.fullmatch(r"[0-9a-f]{40}", sha):
                raise PrerequisiteError("Invalid repository or SHA")
            if os.environ.get("GITHUB_EVENT_NAME") != "push" or os.environ.get("GITHUB_REF") != "refs/heads/main":
                raise PrerequisiteError("Release artifact requires main push")
            token = os.environ["GITHUB_TOKEN"]
            wait_for_scan(lambda: github_scan_runs(repo, sha, token,
                os.environ.get("GITHUB_API_URL", "https://api.github.com")), repo, sha)
        print("All release prerequisites succeeded.")
        return 0
    except (PrerequisiteError, KeyError, ValueError) as error:
        print(f"REFUSED: {error}")
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
