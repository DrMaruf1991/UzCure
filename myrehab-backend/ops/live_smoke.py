"""Live smoke of the deployed system, run after every swap. Read-only.

    python ops/live_smoke.py <expected_backend_sha> [expected_frontend_sha]

Asserts what a doctor's browser depends on, against production:
  /health commit_sha == expected (with the probe secret from CRON_SECRET env)
  /health/ready status ok
  the Explore door answers (POST /api/auth/workspace-access, demo doctor)
  GET /api/plans/jobs answers
  GET /api/plans/jobs/{id} answers 200 with patient_id for the three newest jobs
  removed routes stay removed: /resolve-context and /plans/readiness are 404
  https://uzcure.com/build.json commit == expected frontend sha (when given)

Why: on 2026-09-05 builds 3294488..943a79e answered /health green while every
job detail read was a 500 (JobRecord had no patient_id). Health is not the
doctor's screen; this is.
"""
from __future__ import annotations

import os
import sys
import time

import requests

API = os.environ.get("UZCURE_API", "https://api.uzcure.com")
APP = os.environ.get("UZCURE_APP", "https://uzcure.com")
ORIGIN = {"Origin": APP}


def main() -> int:
    if len(sys.argv) < 2:
        print(__doc__)
        return 2
    expected_backend = sys.argv[1]
    expected_frontend = sys.argv[2] if len(sys.argv) > 2 else None
    failures: list[str] = []

    def check(name: str, ok: bool, detail: str = "") -> None:
        print(("PASS " if ok else "FAIL ") + name + (": " + detail if detail else ""))
        if not ok:
            failures.append(name)

    secret = os.environ.get("CRON_SECRET", "")
    health = requests.get(f"{API}/health", headers={"X-Internal-Probe": secret}, timeout=30)
    sha = (health.json() or {}).get("commit_sha") if health.ok else None
    check("backend sha", sha == expected_backend, f"{sha} vs {expected_backend}")
    ready = requests.get(f"{API}/health/ready", headers={"X-Internal-Probe": secret}, timeout=30)
    check("backend ready", ready.ok and (ready.json() or {}).get("status") == "ok", ready.text[:120])

    session = requests.Session()
    door = session.post(f"{API}/api/auth/workspace-access", json={"role": "doctor"}, headers=ORIGIN, timeout=30)
    check("explore door", door.status_code == 200, str(door.status_code))
    if door.status_code == 200:
        listing = session.get(f"{API}/api/plans/jobs?limit=3", headers=ORIGIN, timeout=30)
        check("jobs list", listing.status_code == 200, str(listing.status_code))
        items = (listing.json() or {}).get("items") or [] if listing.ok else []
        # An empty demo workspace is a valid state (the owner clears it); the
        # list answering 200 is the contract, the row count is information.
        print(f"INFO jobs list rows: {len(items)}")
        for item in items:
            time.sleep(1.5)
            job_id = str(item.get("job_id"))
            detail = session.get(f"{API}/api/plans/jobs/{job_id}", headers=ORIGIN, timeout=30)
            body = detail.json() if detail.headers.get("content-type", "").startswith("application/json") else {}
            # Identity and shape, never a status equality across two reads: a
            # job can legitimately move between the list and the detail read.
            check(
                f"job detail {job_id[:8]}",
                detail.status_code == 200
                and body.get("job_id") == job_id
                and body.get("patient_id") == item.get("patient_id")
                and isinstance(body.get("status"), str)
                and isinstance(body.get("progress_step"), str),
                f"http {detail.status_code} job_id={str(body.get('job_id'))[:8]} status={body.get('status')} patient_id={body.get('patient_id')}",
            )
    # Removed routes stay removed. Probed with an UNAUTHENTICATED GET on a
    # fresh client: a path that does not exist is 404 before any auth or CSRF
    # layer speaks, while a path that still exists answers 401 (auth) or 405
    # (method). A POST through the demo session met CSRF first and answered
    # 403 for existing and missing paths alike, which proved nothing.
    for name, path in (
        ("resolve-context removed", "/api/plans/jobs/00000000000000000000000000000000/resolve-context"),
        ("readiness removed", "/api/plans/readiness"),
    ):
        gone = requests.get(f"{API}{path}", headers=ORIGIN, timeout=30)
        check(name, gone.status_code == 404, str(gone.status_code))

    if expected_frontend:
        build = requests.get(f"{APP}/build.json", params={"x": str(time.time())}, timeout=30)
        commit = (build.json() or {}).get("commit") if build.ok else None
        check("frontend build.json", commit == expected_frontend, f"{commit} vs {expected_frontend}")

    print("LIVE_SMOKE " + ("PASS" if not failures else "FAIL " + ", ".join(failures)))
    return 0 if not failures else 1


if __name__ == "__main__":
    sys.exit(main())
