#!/usr/bin/env python3
"""Workflow-side launcher for `/srv/myrehab/infra/deploy/myrehab-deploy prod-release` (V11).

Eliminates any need for a newly persisted broad root PAT on the Hetzner host:
- Reads the short-lived, workflow-scoped read-only `GITHUB_TOKEN` (contents:read + actions:read)
  from the workflow environment.
- Strips `GITHUB_TOKEN` and `GH_TOKEN` from `child_env` (NEVER uses `sudo -E`).
- Invokes the fixed `sudo -n /srv/myrehab/infra/deploy/myrehab-deploy prod-release ...` argv
  (token NEVER in argv, NEVER in child env, NEVER written to a file, NEVER logged), delivering
  the token once via `input=token_bytes` on fd 0 (`stdin`).
"""
from __future__ import annotations

import argparse
import os
import subprocess
import sys

FIXED_SUDO_CMD = ["sudo", "-n", "/srv/myrehab/infra/deploy/myrehab-deploy", "prod-release"]


def launch_root_prod_release(
    *,
    manifest: str,
    build_plan: str,
    release_id: str,
    target_sha: str,
    artifacts_dir: str,
    ci_run_id: str,
    test_cmd_prefix: list[str] | None = None,
) -> int:
    token = (os.environ.get("GITHUB_TOKEN") or "").strip()
    if not token or "\n" in token or "\r" in token:
        print("REFUSED: non-empty single-line GITHUB_TOKEN required in workflow environment", file=sys.stderr)
        return 2

    if test_cmd_prefix is not None:
        if os.environ.get("ORCH_ISOLATED_TEST_MODE") != "1":
            print("REFUSED: --test-cmd-prefix requires ORCH_ISOLATED_TEST_MODE=1", file=sys.stderr)
            return 2
        cmd = [*test_cmd_prefix, manifest, build_plan, release_id, target_sha, artifacts_dir, ci_run_id]
    else:
        cmd = [*FIXED_SUDO_CMD, manifest, build_plan, release_id, target_sha, artifacts_dir, ci_run_id]

    child_env = {k: v for k, v in os.environ.items() if k not in ("GITHUB_TOKEN", "GH_TOKEN")}
    proc = subprocess.run(
        cmd,
        input=(token + "\n").encode("utf-8"),
        env=child_env,
        check=False,
    )
    return int(proc.returncode)


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="Protected stdin-token launcher for myrehab-deploy prod-release.")
    p.add_argument("--manifest", required=True)
    p.add_argument("--build-plan", required=True)
    p.add_argument("--release-id", required=True)
    p.add_argument("--target-sha", required=True)
    p.add_argument("--artifacts-dir", required=True)
    p.add_argument("--ci-run-id", required=True)
    p.add_argument("--test-cmd-prefix", nargs="+", default=None, help="Isolated test mode only")
    args = p.parse_args(argv)
    return launch_root_prod_release(
        manifest=args.manifest,
        build_plan=args.build_plan,
        release_id=args.release_id,
        target_sha=args.target_sha,
        artifacts_dir=args.artifacts_dir,
        ci_run_id=args.ci_run_id,
        test_cmd_prefix=args.test_cmd_prefix,
    )


if __name__ == "__main__":
    raise SystemExit(main())
