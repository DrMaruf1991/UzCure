"""Run one golden case through the product API, answering holds like a doctor.

    python ops/three_call/run_case.py <api_base> <label> <case> [langs] [reconcile.json]

    e.g. python ops/three_call/run_case.py https://myrehab-api-staging.azurewebsites.net/api \
             after-3call-case1 case1 en,ru,uz,uz-cyrl C:/UzCureForensic/corpus-2026-09-05/corpus_reconcile.json

The case text is the repository's golden markdown
(tests/integration/golden_cases/complex_corpus_2026-08/<case>.<lang>.md). The
run uses the same loginless Explore door the doctor UI uses, polls the job to a
terminal state, and when the state is `needs_clinician_input` it stops there:
the reconciliation endpoint was removed 2026-09-05 (a held run returns the
doctor to the case input). Every job payload is stored under
runs/<label>/<lang>-r<round>.json so ops/three_call/assert_three_call.py can
assert the contract from each record. Never deploy while this is running.
"""
from __future__ import annotations

import datetime as dt
import json
import os
import sys
import time

import requests

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.abspath(os.path.join(HERE, "..", ".."))
GOLDEN = os.path.join(REPO, "tests", "integration", "golden_cases", "complex_corpus_2026-08")
TERMINAL = {"succeeded", "failed", "needs_clinician_input", "cancelled", "approved"}
MAX_ROUNDS = 3


def door(base: str) -> requests.Session:
    s = requests.Session()
    s.headers.update(
        {"Origin": "https://uzcure.com", "Referer": "https://uzcure.com/login", "Accept": "application/json"}
    )
    r = s.post(f"{base}/auth/workspace-access", json={"role": "doctor"}, timeout=30)
    r.raise_for_status()
    csrf = r.json().get("csrf_token")
    if csrf:
        s.headers["X-CSRF-Token"] = csrf
    return s


def first_patient(s: requests.Session, base: str):
    pat = s.get(f"{base}/doctor/patients", params={"limit": 5}, timeout=30)
    patients = pat.json() if pat.ok else []
    if isinstance(patients, dict):
        patients = patients.get("items") or patients.get("patients") or []
    return (patients[0].get("id") or patients[0].get("patient_id")) if patients else None


def poll(s: requests.Session, base: str, job_id: str, t0: float):
    steps = []
    last = None
    while True:
        time.sleep(5)
        j = s.get(f"{base}/plans/jobs/{job_id}", timeout=60)
        if j.status_code == 429:
            time.sleep(10)
            continue
        if not j.ok:
            print("poll", j.status_code)
            continue
        last = j.json()
        step = last.get("progress_step")
        if not steps or steps[-1][1] != step:
            steps.append((round(time.time() - t0), step))
        if last.get("status") in TERMINAL:
            break
        if time.time() - t0 > 1800:
            print("giving up polling after 1800s")
            break
    last = last or {}
    last["__steps"] = steps
    return last


def summarize(payload: dict, lang: str, round_no: int, wall: int) -> dict:
    su = payload.get("stage_usage") or {}
    res = payload.get("result") if isinstance(payload.get("result"), dict) else {}
    ph = (res or {}).get("phases") or []
    return {
        "lang": lang,
        "round": round_no,
        "job": str(payload.get("job_id") or "")[:8],
        "status": payload.get("status"),
        "code": payload.get("error_code"),
        "wall_s": wall,
        "calls": sum(int(v.get("calls", 0)) for v in su.values()),
        "stages": ",".join(sorted(su.keys())),
        "cost": round(sum(float(v.get("estimated_cost_usd", 0)) for v in su.values()), 4),
        "in": sum(int(v.get("input_tokens", 0)) for v in su.values()),
        "cached": sum(int(v.get("cache_read_tokens", 0)) for v in su.values()),
        "out": sum(int(v.get("output_tokens", 0)) for v in su.values()),
        "phases": len(ph),
        "exercises": sum(len(p.get("exercises", [])) for p in ph if isinstance(p, dict)),
        "detail": str(payload.get("error_detail") or "")[:160].replace("\n", " "),
    }


def main() -> int:
    base, label, case = sys.argv[1], sys.argv[2], sys.argv[3]
    langs = (sys.argv[4] if len(sys.argv) > 4 else "en,ru,uz,uz-cyrl").split(",")
    reconcile = json.load(open(sys.argv[5], encoding="utf-8")) if len(sys.argv) > 5 else {}
    out_dir = os.path.join("runs", label)
    os.makedirs(out_dir, exist_ok=True)

    s = door(base)
    health = s.get(base.replace("/api", "") + "/health", timeout=30).json()
    print("build", health.get("build"), "status", health.get("status"))
    patient_id = first_patient(s, base)
    print("patient_id", patient_id)

    rows = []
    for lang in langs:
        path = os.path.join(GOLDEN, f"{case}.{lang}.md")
        if not os.path.exists(path):
            print("no golden file", path)
            continue
        text = open(path, encoding="utf-8").read()
        print(f"{lang}: {len(text.split())} words")
        t0 = time.time()
        payload = {"case_history_text": text, "output_language": lang}
        if patient_id:
            payload["patient_id"] = patient_id
        r = s.post(
            f"{base}/plans/jobs",
            json=payload,
            headers={"Idempotency-Key": f"{label}-{case}-{lang}-{int(t0)}"},
            timeout=60,
        )
        print(lang, "submit", r.status_code, r.text[:160])
        if not r.ok:
            rows.append({"lang": lang, "round": 0, "status": f"submit_{r.status_code}"})
            continue
        job_id = r.json()["job_id"]
        for round_no in range(0, MAX_ROUNDS + 1):
            last = poll(s, base, job_id, t0)
            wall = round(time.time() - t0)
            last["__wall_s"] = wall
            last["__build"] = health.get("build")
            last["__lang"] = lang
            last["__round"] = round_no
            last["__case"] = case
            json.dump(
                last,
                open(os.path.join(out_dir, f"{lang}-r{round_no}.json"), "w", encoding="utf-8"),
                ensure_ascii=False,
                indent=1,
            )
            row = summarize(last, lang, round_no, wall)
            rows.append(row)
            print(row)
            if last.get("status") != "needs_clinician_input" or round_no == MAX_ROUNDS:
                break
            # The reconciliation endpoint was removed 2026-09-05: a held run
            # returns the doctor to the case input, so this harness stops at
            # the hold and records it. (reconcile.json is kept for the record.)
            print("  held; the product no longer resumes a held job")
            break
    keys = ["lang", "round", "job", "status", "code", "wall_s", "calls", "stages", "cost", "in", "cached", "out", "phases", "exercises", "detail"]
    with open(os.path.join(out_dir, "summary.tsv"), "w", encoding="utf-8") as f:
        f.write("\t".join(keys) + "\n")
        for r in rows:
            f.write("\t".join(str(r.get(k, "")) for k in keys) + "\n")
    print("done", label, dt.datetime.now().isoformat())
    return 0


if __name__ == "__main__":
    sys.exit(main())
