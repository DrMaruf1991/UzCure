"""Submit the four-language corpus through the product API on a given host and record everything.

    python api_corpus_run.py <api_base> <label> [langs]   e.g.
    python api_corpus_run.py https://myrehab-api-staging.azurewebsites.net/api staging-g1 en,ru,uz,uz-cyrl

Uses the same loginless Explore door the doctor UI uses. Polls GET /plans/jobs/{id} every 5 s until a
terminal state, then stores the full payload. Output: ./runs/<label>/<lang>.json + summary.tsv.
Never deploy while this is running."""
import json, os, sys, time, datetime
import requests

BASE = sys.argv[1]
LABEL = sys.argv[2]
LANGS = (sys.argv[3] if len(sys.argv) > 3 else "en,ru,uz,uz-cyrl").split(",")
CORPUS = sys.argv[4] if len(sys.argv) > 4 else "cases4.json"
CASES = json.load(open(CORPUS, encoding="utf-8"))
TERMINAL = {"succeeded", "failed", "needs_clinician_input", "cancelled", "approved"}
out_dir = os.path.join("runs", LABEL)
os.makedirs(out_dir, exist_ok=True)

s = requests.Session()
s.headers.update({"Origin": "https://uzcure.com", "Referer": "https://uzcure.com/login", "Accept": "application/json"})
health = s.get(BASE.replace("/api", "") + "/health", timeout=30).json()
print("build", health.get("build"), "status", health.get("status"))
r = s.post(f"{BASE}/auth/workspace-access", json={"role": "doctor"}, timeout=30); r.raise_for_status()
csrf = r.json().get("csrf_token")
if csrf: s.headers["X-CSRF-Token"] = csrf
# a patient to bind to (the workspace door lands on a demo doctor with a roster)
pat = s.get(f"{BASE}/doctor/patients", params={"limit": 5}, timeout=30)
patients = pat.json() if pat.ok else []
if isinstance(patients, dict): patients = patients.get("items") or patients.get("patients") or []
patient_id = (patients[0].get("id") or patients[0].get("patient_id")) if patients else None
print("patient_id", patient_id, "roster", len(patients))

rows = []
for lang in LANGS:
    case = CASES.get(lang) or CASES.get(lang.replace("uz-cyrl", "uz-Cyrl"))
    if not case:
        print("no case for", lang); continue
    payload = {"case_history_text": case["case_history_text"], "output_language": case.get("output_language", lang)}
    if patient_id: payload["patient_id"] = patient_id
    t0 = time.time()
    r = s.post(f"{BASE}/plans/jobs", json=payload, headers={"Idempotency-Key": f"{LABEL}-{lang}-{int(t0)}"}, timeout=60)
    print(lang, "submit", r.status_code, r.text[:160])
    if not r.ok:
        rows.append({"lang": lang, "status": f"submit_{r.status_code}"}); continue
    job_id = r.json()["job_id"]
    last = None; steps = []
    while True:
        time.sleep(5)
        j = s.get(f"{BASE}/plans/jobs/{job_id}", timeout=60)
        if j.status_code == 429:
            time.sleep(10); continue
        if not j.ok:
            print("poll", j.status_code); continue
        last = j.json()
        step = last.get("progress_step")
        if not steps or steps[-1][1] != step:
            steps.append((round(time.time() - t0), step))
        if last.get("status") in TERMINAL:
            break
        if time.time() - t0 > 1500:
            print("giving up polling after 1500s"); break
    wall = round(time.time() - t0)
    last["__steps"] = steps; last["__wall_s"] = wall; last["__build"] = health.get("build"); last["__lang"] = lang
    json.dump(last, open(os.path.join(out_dir, f"{lang}.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    su = last.get("stage_usage") or {}
    cost = sum(float(v.get("estimated_cost_usd", 0)) for v in su.values())
    calls = sum(int(v.get("calls", 0)) for v in su.values())
    aborted = sum(int(v.get("aborted_calls", 0)) for v in su.values())
    inp = sum(int(v.get("input_tokens", 0)) for v in su.values()); cached = sum(int(v.get("cache_read_tokens", 0)) for v in su.values()); out = sum(int(v.get("output_tokens", 0)) for v in su.values())
    res = last.get("result") or {}
    ph = res.get("phases") or []
    row = {"lang": lang, "job": job_id[:8], "status": last.get("status"), "code": last.get("error_code"), "wall_s": wall, "calls": calls, "aborted": aborted,
           "cost": round(cost, 4), "in": inp, "cached": cached, "out": out, "phases": len(ph), "exercises": sum(len(p.get("exercises", [])) for p in ph),
           "esc": len(last.get("escalation_reasons") or []), "verdict": last.get("verdict"),
           "detail": (last.get("error_detail") or "")[:100].replace("\n", " ")}
    rows.append(row); print(row)
keys = ["lang","job","status","code","wall_s","calls","aborted","cost","in","cached","out","phases","exercises","esc","verdict","detail"]
with open(os.path.join(out_dir, "summary.tsv"), "w", encoding="utf-8") as f:
    f.write("\t".join(keys) + "\n")
    for r in rows: f.write("\t".join(str(r.get(k, "")) for k in keys) + "\n")
print("done", LABEL, datetime.datetime.now().isoformat())
