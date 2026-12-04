#!/usr/bin/env python3
"""Run purge_patients.py against production with settings pulled from Azure.

The purge script needs the full Settings object (SECRET_KEY, ENCRYPTION_KEY_V1,
MYREHAB_SIGNING_KEY_V1, CRON_SECRET, ANTHROPIC_API_KEY, ...), which lives in the
App Service configuration rather than a local .env. This loads them into the
child process's environment and forwards your arguments through. No secret is
printed, and nothing is written to disk.

    python scripts/run_purge.py --list
    python scripts/run_purge.py --id 56              # dry run (default)
    python scripts/run_purge.py --id 56 --apply      # commits

Requires: `az login`, and your current IP allowed on myrehab-pg.

WHAT THIS CAN AND CANNOT DO
---------------------------
purge_patients.py deletes the `patients` subtree only. It never DELETEs or
UPDATEs a row in `users` — that is an explicit design guarantee, so every login
survives, and the seeded QA "Test Patient" (id=1) is refused even if named.

It therefore CANNOT remove the 53 patient-role user accounts that have no
`patients` row. Those are user rows, and deleting them is a separate job with no
safe tool in this repo. Do not reach for `DELETE FROM users` casually: audit,
session, and notification tables reference it, and the FK graph is what the
purge script walks for you on the patients side.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

RG = "rg-myrehab"
APP = "myrehab-api"
BACKEND = Path(__file__).resolve().parents[1] / "backend"


def azure_settings() -> dict[str, str]:
    az = shutil.which("az")
    if not az:
        sys.exit("azure-cli not found; run `az login` first")
    proc = subprocess.run(
        [az, "webapp", "config", "appsettings", "list", "-g", RG, "-n", APP, "-o", "json"],
        capture_output=True,
        text=True,
        timeout=240,
    )
    if proc.returncode != 0:
        sys.exit(f"az failed: {proc.stderr.strip()[:300]}")
    return {s["name"]: str(s["value"]) for s in json.loads(proc.stdout) if s.get("value") is not None}


def main() -> int:
    settings = azure_settings()
    env = dict(os.environ)
    env.update(settings)
    # The app setting is 'prefer'; Settings rejects that as unsafe for production.
    env["DB_SSLMODE"] = "require"
    env.setdefault("ENVIRONMENT", "production")
    print(f"loaded {len(settings)} settings from Azure (values not shown)")

    args = sys.argv[1:] or ["--list"]
    if "--apply" in args:
        print("\n*** --apply: this COMMITS. Ctrl-C now if you meant a dry run. ***\n")

    return subprocess.run(
        [sys.executable, "-m", "app.scripts.purge_patients", *args],
        env=env,
        cwd=str(BACKEND),
    ).returncode


if __name__ == "__main__":
    raise SystemExit(main())
