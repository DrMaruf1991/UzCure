"""Run a LIST corpus through the product API and record what §14, §15 and §27 need.

    python bench_run.py <api_base> <label> [corpus.json]

api_corpus_run.py keys its corpus by language and takes one case per language, so it
cannot carry six English cases at different input sizes. This iterates the list and
records, per case: queue and stage timings from `stage_timeline`, call counts and
latency from `stage_usage`, token and cost fields, evidence and registry counts, and
the terminal outcome. Everything comes from the job payload, so it works against a
local stack or a remote one without database access.

Against a fixture-mode stack this costs nothing and proves the corpus is accepted.
"""
import json, os, sys, time, datetime
import requests

BASE = sys.argv[1].rstrip("/")
LABEL = sys.argv[2]
CORPUS = sys.argv[3] if len(sys.argv) > 3 else "cases_bench.json"
CASES = json.load(open(CORPUS, encoding="utf-8"))
if isinstance(CASES, dict):
    CASES = list(CASES.values())
TERMINAL = {"succeeded", "failed", "needs_clinician_input", "cancelled", "approved"}
out_dir = os.path.join("runs", LABEL)
os.makedirs(out_dir, exist_ok=True)

s = requests.Session()
s.headers.update({"Accept": "application/json"})
# removesuffix, not replace: the host itself can contain "/api"
# (https://api-staging.uzcure.com/api), and replace() ate that one too.
health = s.get(BASE.removesuffix("/api") + "/health", timeout=30).json()
print("host build:", health.get("build"), "| status:", health.get("status"))
r = s.post(f"{BASE}/auth/workspace-access", json={"role": "doctor"}, timeout=30)
r.raise_for_status()
tok = r.json().get("access_token")
if tok:
    s.headers["Authorization"] = "Bearer " + tok
csrf = r.json().get("csrf_token")
if csrf:
    s.headers["X-CSRF-Token"] = csrf

def seconds(a, b):
    if not a or not b:
        return None
    f = "%Y-%m-%dT%H:%M:%S.%f%z"
    try:
        return round((datetime.datetime.strptime(b, f) - datetime.datetime.strptime(a, f)).total_seconds(), 2)
    except ValueError:
        return None

rows = []
for case in CASES:
    cid = case.get("case_id") or case.get("id") or "case"
    words = len(case["case_history_text"].split())
    payload = {
        "case_history_text": case["case_history_text"],
        "output_language": case.get("output_language", "en"),
        "clinician_language": "en",
        "patient_id": 1,
    }
    t0 = time.time()
    sub = s.post(f"{BASE}/plans/jobs", json=payload,
                 headers={"Idempotency-Key": f"{LABEL}-{cid}-{int(t0)}"}, timeout=90)
    print(f"{cid:<30} {words:>5}w submit {sub.status_code}")
    if not sub.ok:
        rows.append({"case": cid, "words": words, "status": f"submit_{sub.status_code}",
                     "detail": sub.text[:200]})
        continue
    job_id = sub.json()["job_id"]
    last, steps = None, []
    while True:
        time.sleep(5)
        j = s.get(f"{BASE}/plans/jobs/{job_id}", timeout=60)
        if j.status_code == 429:
            time.sleep(15); continue
        if not j.ok:
            continue
        last = j.json()
        step = last.get("progress_step")
        if not steps or steps[-1][1] != step:
            steps.append((round(time.time() - t0), step))
        if last.get("status") in TERMINAL:
            break
        if time.time() - t0 > 1800:
            break
    wall = round(time.time() - t0, 2)
    json.dump(last, open(os.path.join(out_dir, f"{cid}.json"), "w", encoding="utf-8"),
              ensure_ascii=False, indent=1)
    res = last.get("result") or {}
    timeline = last.get("stage_timeline") or []
    usage = last.get("stage_usage") or {}
    phases = res.get("phases") or []
    row = {
        "case": cid, "profile": case.get("profile"), "words": words,
        "status": last.get("status"), "verdict": last.get("verdict"),
        "wall_s": wall,
        "queue_s": seconds(last.get("created_at"), last.get("started_at")),
        "run_s": seconds(last.get("started_at"), last.get("completed_at")),
        "attempts": last.get("attempt_count"),
        "physical_calls": sum(int(v.get("physical_calls") or 0) for v in usage.values()),
        "unknown_usage_calls": last.get("unknown_usage_calls"),
        "exercises": sum(len(p.get("exercises") or []) for p in phases),
        "phases": len(phases),
        "evidence_queries": len(res.get("evidence_queries") or []),
        "findings": len(res.get("findings") or []),
        "safety_alerts": len(res.get("safety_alerts") or []),
        "medication_schedule": len(res.get("medication_schedule") or []),
        "steps": steps,
        "stages": [{"stage": t.get("stage"), "seconds": t.get("seconds"), "calls": t.get("calls")}
                   for t in timeline],
        "usage": usage,
    }
    rows.append(row)
    print(f"{'':<30} -> {row['status']}/{row['verdict']} wall={wall}s "
          f"queue={row['queue_s']}s calls={row['physical_calls']} ex={row['exercises']}")

json.dump(rows, open(os.path.join(out_dir, "summary.json"), "w", encoding="utf-8"),
          ensure_ascii=False, indent=1)
cols = ["case", "words", "status", "verdict", "wall_s", "queue_s", "run_s",
        "physical_calls", "exercises", "evidence_queries", "medication_schedule"]
with open(os.path.join(out_dir, "summary.tsv"), "w", encoding="utf-8") as fh:
    fh.write("\t".join(cols) + "\n")
    for row in rows:
        fh.write("\t".join(str(row.get(c, "")) for c in cols) + "\n")
print("\nwrote", out_dir)
