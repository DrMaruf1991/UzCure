#!/usr/bin/env python3
"""Drive one plan generation through the local API and report exactly where it stops.

The UI is a slow way to learn that a generation failed: it polls a dial, the
failure text is truncated, and the run has to be re-driven by hand every time.
This does the same three calls the browser does -- login, POST /api/plans/jobs,
poll GET /api/plans/jobs/{id} -- and prints the terminal row: status,
progress_step, error_code, the full error_detail, and the persisted plan id when
one exists.

LOCAL ONLY. --base-url must be a loopback address; the script refuses any other
host, because it posts a generation and a generation costs money anywhere the
fixture provider is not answering.

    python ops/local_generation_probe.py --case stroke --language english
    python ops/local_generation_probe.py --case stroke --language russian --json
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from typing import Any
from urllib.parse import urlparse

import httpx

# The four delivered languages, spelled the way GeneratePlanRequestDTO's
# validator accepts them (PlanLanguage.match owns the alias table).
LANGUAGES = ("english", "russian", "uzbek", "uz-Cyrl")

# Case histories long enough to clear the DTO's 20-character floor and specific
# enough that the interpretation stage has something to read. They are inputs to
# a fixture-answered pipeline, not clinical documents.
CASES: dict[str, str] = {
    "stroke": (
        "68-year-old male, ischaemic stroke in the left middle cerebral artery "
        "territory 21 days ago, right-sided hemiparesis and mild dysphagia. "
        "Hypertension and atrial fibrillation, on apixaban and perindopril. "
        "Sits unsupported, transfers with one assistant, walks 10 metres with a "
        "frame. Aiming for indoor independence."
    ),
    "knee": (
        "72-year-old female, right total knee arthroplasty 5 days ago. "
        "Weight-bearing as tolerated. Pain 4/10 at rest, 6/10 on movement. "
        "Active range of motion 0-70 degrees. No wound complication. Lives "
        "alone in a first-floor flat with a lift."
    ),
}


def _require_local(base_url: str) -> None:
    host = (urlparse(base_url).hostname or "").lower()
    if host not in {"localhost", "127.0.0.1", "::1"}:
        raise SystemExit(
            f"refusing to run against {host!r}: this script posts a real generation "
            "and is only safe where the local fixture provider answers every stage"
        )


def login(client: httpx.Client, phone: str, password: str) -> str:
    resp = client.post("/api/auth/login", json={"phone": phone, "password": password})
    resp.raise_for_status()
    body = resp.json()
    token = body.get("access_token") or body.get("token") or (body.get("data") or {}).get(
        "access_token"
    )
    if not token:
        raise SystemExit(f"login returned no access token: {json.dumps(body)[:400]}")
    return str(token)


def enqueue(
    client: httpx.Client, *, token: str, patient_id: int | None, case_text: str, language: str
) -> str:
    payload: dict[str, Any] = {"case_history_text": case_text, "output_language": language}
    if patient_id is not None:
        payload["patient_id"] = patient_id
    resp = client.post(
        "/api/plans/jobs", json=payload, headers={"Authorization": f"Bearer {token}"}
    )
    if resp.status_code >= 400:
        raise SystemExit(f"enqueue failed {resp.status_code}: {resp.text[:800]}")
    return str(resp.json()["job_id"])


def poll(
    client: httpx.Client, *, token: str, job_id: str, timeout_s: float, quiet: bool
) -> dict[str, Any]:
    headers = {"Authorization": f"Bearer {token}"}
    deadline = time.monotonic() + timeout_s
    last_step = None
    while time.monotonic() < deadline:
        try:
            resp = client.get(f"/api/plans/jobs/{job_id}", headers=headers)
            resp.raise_for_status()
        except (httpx.TransportError, httpx.HTTPStatusError) as e:
            # A poll that fails is not a job that failed. The local stack drops a
            # keep-alive connection under the worker's own load, and treating that
            # as the run's outcome reported a healthy generation as a crash. The
            # job row is the authority; keep asking it until the deadline.
            print(f"    poll retry after {type(e).__name__}", file=sys.stderr)
            time.sleep(2.0)
            continue
        row = resp.json()
        step = row.get("progress_step")
        if step != last_step and not quiet:
            print(f"    {row.get('status'):9} {step}", file=sys.stderr)
            last_step = step
        if row.get("status") in {"succeeded", "failed", "cancelled", "rejected"}:
            return row
        time.sleep(2.0)
    raise SystemExit(f"job {job_id} did not reach a terminal state in {timeout_s:.0f}s")


def approve(client: httpx.Client, *, token: str, job_id: str) -> dict[str, Any]:
    """Approve a succeeded job, which is what WRITES the plan.

    A succeeded job carries the plan artifact in `result` and no plan id: the
    row in `rehab_plans` is created when a doctor approves. So "a persisted plan
    id" is only observable on the other side of this call, and asking for one
    before it is asking the wrong question.
    """
    resp = client.post(
        f"/api/plans/jobs/{job_id}/approve",
        json={"critical_safety_acknowledged": True},
        headers={"Authorization": f"Bearer {token}"},
    )
    if resp.status_code >= 400:
        return {"plan_id": None, "approve_error": f"{resp.status_code}: {resp.text[:300]}"}
    return resp.json()


def run_one(
    *, client: httpx.Client, token: str, case: str, language: str,
    patient_id: int | None, timeout_s: float, quiet: bool, do_approve: bool,
) -> dict[str, Any]:
    job_id = enqueue(
        client,
        token=token,
        patient_id=patient_id,
        case_text=CASES[case],
        language=language,
    )
    if not quiet:
        print(f"[{language}] job {job_id}", file=sys.stderr)
    row = poll(client, token=token, job_id=job_id, timeout_s=timeout_s, quiet=quiet)
    approved: dict[str, Any] = {}
    if do_approve and row.get("status") == "succeeded":
        approved = approve(client, token=token, job_id=job_id)
    result = row.get("result") or {}
    return {
        "job_id": job_id,
        "language": language,
        "status": row.get("status"),
        "progress_step": row.get("progress_step"),
        "error_code": row.get("error_code"),
        "error_detail": row.get("error_detail"),
        "failure_class": row.get("failure_class"),
        "verdict": row.get("verdict"),
        "output_language": row.get("output_language"),
        "phase_count": len(result.get("phases") or []),
        "plan_id": approved.get("plan_id"),
        "approve_error": approved.get("approve_error"),
    }


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--base-url", default="http://localhost:8000")
    ap.add_argument("--phone", default="+998901234567")
    ap.add_argument("--password", default="LocalDoctor12345")
    ap.add_argument("--case", default="stroke", choices=sorted(CASES))
    ap.add_argument(
        "--language",
        default="english",
        help=f"one of {', '.join(LANGUAGES)}, or 'all' to run the four in sequence",
    )
    ap.add_argument("--patient-id", type=int, default=None)
    ap.add_argument("--timeout", type=float, default=900.0)
    ap.add_argument(
        "--approve",
        action="store_true",
        help="approve each succeeded job, which is what writes the plan row and its id",
    )
    ap.add_argument("--json", action="store_true", help="machine-readable rows on stdout only")
    args = ap.parse_args()

    _require_local(args.base_url)
    languages = LANGUAGES if args.language == "all" else (args.language,)

    # ONE login for the whole sweep. Logging in per language spent four attempts
    # in a few minutes and /api/auth/login answered 429, which the run then
    # reported as a generation failure it was not.
    with httpx.Client(base_url=args.base_url, timeout=30.0) as client:
        token = login(client, args.phone, args.password)
        rows = [
            run_one(
                client=client,
                token=token,
                case=args.case,
                language=language,
                patient_id=args.patient_id,
                timeout_s=args.timeout,
                quiet=args.json,
                do_approve=args.approve,
            )
            for language in languages
        ]

    if args.json:
        print(json.dumps(rows, indent=2, default=str))
    else:
        for row in rows:
            print(f"{row['language']:10} {row['job_id']}  {row['status']}")
            print(
                f"           step={row['progress_step']}  lang={row['output_language']}  "
                f"phases={row['phase_count']}  plan_id={row['plan_id']}"
            )
            if row["approve_error"]:
                print(f"           approve failed: {row['approve_error']}")
            if row["error_code"]:
                print(f"           {row['error_code']}  {row['failure_class']}")
                print(f"           {row['error_detail']}")
    return 0 if all(r["status"] == "succeeded" for r in rows) else 1


if __name__ == "__main__":
    raise SystemExit(main())
