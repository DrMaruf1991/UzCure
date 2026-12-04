"""Run the committed case corpus against staging, bounded, and record everything.

    python ops/three_call/live_benchmark.py <api_base> <label> [--corpus F] [--max-jobs N]
                                            [--cap-usd X] [--poll-timeout S] [--dry-run]

Replaces `api_corpus_run.py` and `run_case.py`, which submitted paid jobs with no
bound on how many and no restriction on where. Two incidents shape this file:

  * P3-T3 pointed a test run at `api.uzcure.com` and reached production. Every
    target is checked against a denylist BEFORE anything is submitted, and a
    production host is refused rather than confirmed.
  * P4's global constraint: paid runs are spend-capped, with written owner
    approval of the cap. This runs jobs one at a time and stops at the first
    technical failure, so a misconfigured environment costs one job, not eight.
    `--keep-going` waives that stop once the environment has been proven by a
    case that worked, because past that point the failure is the case's own.

Output: `runs/<label>/<case_id>.json` (the full terminal payload) and
`summary.tsv`. The summary is the evidence for the physician's live-verification
request: one row per case with its disposition, hold reasons and output language.

ponytail: the USD cap is enforced only when the poll payload exposes
`stage_usage` cost. Operator cost data left the doctor routes in the final
review, so on a build without P4-T7's probe-gated `GET /health/generation/{id}`
the real bound is `--max-jobs` plus the abort rule. Wire the cap to the probe
route when that lands; until then do not claim a USD ceiling was enforced.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from urllib.parse import urlparse

TERMINAL = {"succeeded", "failed", "needs_clinician_input", "cancelled", "approved"}

# Hosts that are never a benchmark target. Substring match on the hostname, so a
# new production alias must be added here deliberately.
PRODUCTION_HOSTS = ("api.uzcure.com", "mobile-api.uzcure.com", "uzcure.com")
# Targets a paid run may use. A host matching neither list is refused too:
# silence is not permission.
ALLOWED_HOSTS = (
    "api-staging.uzcure.com",
    "mobile-api-staging.uzcure.com",
    "127.0.0.1",
    "localhost",
)

# A technical failure means the environment is wrong (no policy bundle, no
# provider key, no registry). Spending the remaining cases proves nothing.
TECHNICAL_STATUSES = {"failed", "cancelled"}


class RefusedTarget(RuntimeError):
    """The benchmark will not submit paid work to this host."""


def assert_allowed_target(api_base: str) -> str:
    """The host this run may spend money against, or a refusal naming why."""
    host = (urlparse(api_base).hostname or "").lower()
    if not host:
        raise RefusedTarget(f"{api_base!r} has no host to check")
    for denied in PRODUCTION_HOSTS:
        if host == denied or host.endswith("." + denied):
            if host in ALLOWED_HOSTS:
                break
            raise RefusedTarget(
                f"{host} is production. This runner submits paid generations; point it at "
                "api-staging.uzcure.com. Production runs are P4-T9 and are separately approved."
            )
    if host not in ALLOWED_HOSTS:
        raise RefusedTarget(f"{host} is not an approved benchmark target {ALLOWED_HOSTS}")
    return host


def origin_of(api_base: str) -> str:
    """Scheme and host, for the endpoints that sit outside the /api prefix.

    NOT `api_base.replace("/api", "")`, which the previous runner used: on a host
    whose name begins with "api" that also strips the "/api" inside "//api-...",
    leaving a URL with no host at all. It was latent while the target was
    `myrehab-api-staging.azurewebsites.net` and fired on `api-staging.uzcure.com`.
    """
    parts = urlparse(api_base)
    return f"{parts.scheme}://{parts.netloc}"


def job_cost_usd(payload: dict) -> float:
    """Total estimated spend the payload discloses. 0.0 when it discloses none."""
    usage = payload.get("stage_usage") or {}
    if not isinstance(usage, dict):
        return 0.0
    return sum(float((v or {}).get("estimated_cost_usd", 0) or 0) for v in usage.values())


def should_stop(
    rows: list[dict], *, spent: float, cap_usd: float | None, keep_going: bool = False
) -> str | None:
    """Why the run must stop before the next case, or None to continue.

    `keep_going` is for the case the abort rule reads wrong: it says "the
    environment is wrong, not the case", which holds only until some case has
    actually succeeded on that environment. After that a technical failure is
    the case's own and stopping buries the evidence -- so the operator who has
    seen the environment work says so explicitly. It never lifts the cap.
    """
    if rows and not keep_going and str(rows[-1].get("status")) in TECHNICAL_STATUSES:
        return (
            f"{rows[-1].get('case_id')} ended {rows[-1].get('status')} "
            f"({rows[-1].get('code') or 'no code'}); the environment is wrong, not the case"
        )
    if cap_usd is not None and spent >= cap_usd:
        return f"spend {spent:.2f} reached the {cap_usd:.2f} USD cap"
    return None


def load_cases(path: str) -> list[dict]:
    cases = json.load(open(path, encoding="utf-8"))
    if isinstance(cases, dict):  # the old lang-keyed shape
        cases = [{"case_id": k, **v} for k, v in cases.items()]
    for case in cases:
        if not case.get("case_history_text"):
            raise ValueError(f"{case.get('case_id')!r} has no case_history_text")
    return cases


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("api_base")
    ap.add_argument("label")
    ap.add_argument("--corpus", default=os.path.join(os.path.dirname(__file__), "cases8.json"))
    ap.add_argument("--max-jobs", type=int, default=0, help="0 = every case in the corpus")
    ap.add_argument("--cap-usd", type=float, default=None)
    ap.add_argument("--poll-timeout", type=int, default=1500)
    ap.add_argument(
        "--dry-run", action="store_true", help="check target and corpus, submit nothing"
    )
    ap.add_argument(
        "--keep-going",
        action="store_true",
        help="do not stop at a technical failure; the environment is already proven",
    )
    args = ap.parse_args(argv)

    # A real run is minutes per case, and Python block-buffers stdout when it is
    # not a terminal — so piped or backgrounded, this printed nothing at all
    # until it exited, which is exactly when the progress stops being useful.
    sys.stdout.reconfigure(line_buffering=True)

    host = assert_allowed_target(args.api_base)
    cases = load_cases(args.corpus)
    if args.max_jobs:
        cases = cases[: args.max_jobs]
    print(f"target {host}  cases {len(cases)}  cap {args.cap_usd}  label {args.label}")
    if args.dry_run:
        for case in cases:
            print(
                f"  would submit {case['case_id']:16} {len(case['case_history_text'].split()):5} words"
            )
        return 0

    import requests  # imported late so --dry-run and the tests need no network stack

    out_dir = os.path.join("runs", args.label)
    os.makedirs(out_dir, exist_ok=True)
    session = requests.Session()
    session.headers.update({"Accept": "application/json"})

    health = session.get(origin_of(args.api_base) + "/health", timeout=30).json()
    print("build", health.get("build"), "status", health.get("status"))

    auth = session.post(
        f"{args.api_base}/auth/workspace-access", json={"role": "doctor"}, timeout=30
    )
    auth.raise_for_status()
    csrf = auth.json().get("csrf_token")
    if csrf:
        session.headers["X-CSRF-Token"] = csrf
    roster = session.get(f"{args.api_base}/doctor/patients", params={"limit": 5}, timeout=30)
    patients = roster.json() if roster.ok else []
    if isinstance(patients, dict):
        patients = patients.get("items") or patients.get("patients") or []
    patient_id = (patients[0].get("id") or patients[0].get("patient_id")) if patients else None
    print("patient_id", patient_id, "roster", len(patients))

    rows: list[dict] = []
    spent = 0.0
    for case in cases:
        stop = should_stop(
            rows, spent=spent, cap_usd=args.cap_usd, keep_going=args.keep_going
        )
        if stop:
            print(f"STOPPING: {stop}")
            break
        payload = {
            "case_history_text": case["case_history_text"],
            "output_language": case.get("output_language") or case.get("language"),
        }
        if patient_id:
            payload["patient_id"] = patient_id
        started = time.time()
        submitted = session.post(
            f"{args.api_base}/plans/jobs",
            json=payload,
            headers={"Idempotency-Key": f"{args.label}-{case['case_id']}-{int(started)}"},
            timeout=60,
        )
        print(case["case_id"], "submit", submitted.status_code, submitted.text[:160])
        if not submitted.ok:
            rows.append({"case_id": case["case_id"], "status": f"submit_{submitted.status_code}"})
            break
        job_id = submitted.json()["job_id"]

        last: dict = {}
        while True:
            time.sleep(5)
            polled = session.get(f"{args.api_base}/plans/jobs/{job_id}", timeout=60)
            if polled.status_code == 429:
                time.sleep(10)
                continue
            if not polled.ok:
                print("poll", polled.status_code)
                continue
            last = polled.json()
            if last.get("status") in TERMINAL:
                break
            if time.time() - started > args.poll_timeout:
                print(f"giving up polling after {args.poll_timeout}s")
                break

        last["__wall_s"] = round(time.time() - started)
        last["__build"] = health.get("build")
        last["__case_id"] = case["case_id"]
        with open(os.path.join(out_dir, f"{case['case_id']}.json"), "w", encoding="utf-8") as fh:
            json.dump(last, fh, ensure_ascii=False, indent=1)

        cost = job_cost_usd(last)
        spent += cost
        result = last.get("result") or {}
        phases = result.get("phases") or []
        rows.append(
            {
                "case_id": case["case_id"],
                "lang": payload["output_language"],
                "job": str(job_id)[:8],
                "status": last.get("status"),
                "code": last.get("error_code"),
                "wall_s": last["__wall_s"],
                "cost": round(cost, 4),
                "phases": len(phases),
                "exercises": sum(len(p.get("exercises", [])) for p in phases),
                "findings": len(result.get("findings") or last.get("findings") or []),
                "hold": len((last.get("hold") or {}).get("reasons") or []),
                "verdict": last.get("verdict"),
                "detail": (last.get("error_detail") or "")[:100].replace("\n", " "),
            }
        )
        print(rows[-1])

    keys = [
        "case_id",
        "lang",
        "job",
        "status",
        "code",
        "wall_s",
        "cost",
        "phases",
        "exercises",
        "findings",
        "hold",
        "verdict",
        "detail",
    ]
    with open(os.path.join(out_dir, "summary.tsv"), "w", encoding="utf-8") as fh:
        fh.write("\t".join(keys) + "\n")
        for row in rows:
            fh.write("\t".join(str(row.get(k, "")) for k in keys) + "\n")
    print(f"done {args.label}: {len(rows)} job(s), disclosed spend {spent:.2f} USD")
    return 0


if __name__ == "__main__":
    sys.exit(main())
