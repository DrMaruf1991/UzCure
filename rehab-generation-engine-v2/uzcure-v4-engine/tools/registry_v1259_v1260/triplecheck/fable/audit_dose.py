"""B. dose_v1 & dosage schema audit over 100% of active rows, using the DEPLOYED v1260 dose.py (read-only import)."""
import re, json, collections as C, sys, importlib.util, copy
sys.path.insert(0, r"C:\Users\Admin\.gemini\antigravity-cli\brain\19d81f4c-edd7-4d68-9cce-2024326522e3\scratch")
from common import *
sys.dont_write_bytecode = True
sys.stdout.reconfigure(encoding="utf-8")
OUT = r"C:\Users\Admin\.gemini\antigravity-cli\brain\19d81f4c-edd7-4d68-9cce-2024326522e3\scratch\dose_results.json"

spec = importlib.util.spec_from_file_location("dose_v1260", AUX_DOSE)
dose = importlib.util.module_from_spec(spec); spec.loader.exec_module(dose)

rows = load(IN_ROWS)
OWN = {a["exercise_id"] for a in load(IN_MEDIA)}
A = [r for r in rows if r["is_active"] is True]
OFF = [r for r in A if offerable(r)]
PEN = [r for r in A if not offerable(r)]
# production effect: Registry normalizes exactly the offerable set (EXPORT_SQL) -> templates over offerable only
norm_off = {r["exercise_id"]: r["dose_v1"] for r in dose.normalize_rows(OFF)}
# post-approval effect for pending rows: templates over offerable + pending
norm_all = {r["exercise_id"]: r["dose_v1"] for r in dose.normalize_rows(A)}
DV = {i: norm_off.get(i) or norm_all[i] for i in norm_all}

NUM = r"(\d+(?:\.\d+)?)"
CANON = re.compile(rf"^\s*{NUM}(?:\s*[-–]\s*{NUM})?\s*$")
def grammar(field, v):
    if v is None or (isinstance(v, str) and not v.strip()):
        return "null"
    s = str(v).strip().lower()
    if CANON.match(s):
        return "canonical_numeric"
    if not re.search(r"\d", s):
        return "non_numeric_text"
    if re.search(r"/\s*(side|leg|arm|direction|limb|hand|foot|eye|ear)|each (side|leg|arm|direction)|per (side|leg|arm)", s):
        return "per_side_qualifier"
    if field == "default_hold" and re.search(r"\brest\b", s):
        return "rest_stored_as_hold"
    if re.fullmatch(rf"(?:up to\s*)?{NUM}(?:\s*[-–]\s*{NUM})?\s*(sets?|reps?|repetitions?|sec|secs|seconds?|s|min|mins|minutes?|holds?|x)\s*(hold)?", s):
        return "numeric_with_unit"
    return "free_text_with_numbers"

def first_range(s):
    m = re.search(rf"{NUM}(?:\s*[-–]\s*{NUM})?", str(s or ""))
    return dose.rng(m.group(1), m.group(2)) if m else None

def secs(s):
    s = str(s or "").lower()
    m = re.search(rf"{NUM}(?:\s*[-–]\s*{NUM})?\s*(min|minutes?|sec|secs|seconds?|s)\b", s) or (CANON.match(s) and re.search(rf"{NUM}(?:\s*[-–]\s*{NUM})?", s))
    if not m:
        return None
    r = dose.rng(m.group(1), m.group(2))
    if m.lastindex and m.lastindex >= 3 and m.group(3) and m.group(3).startswith("min"):
        r = [x * 60 for x in r]
    return r

gram = {f: C.Counter() for f in ("default_sets", "default_reps", "default_hold", "default_frequency")}
gram_status = C.Counter()
issues = []
def add(r, code, sev, detail, **kw):
    issues.append({"exercise_id": r["exercise_id"], "status": "offerable" if offerable(r) else "pending_review",
                   "owner_verified_video": r["exercise_id"] in OWN, "issue": code, "severity": sev, "detail": detail, **kw})

for r in A:
    i = r["exercise_id"]; d1 = DV[i]; dr = r.get("dosage_ranges") or {}
    st = "offerable" if offerable(r) else "pending_review"
    raw = {f: r.get(f) for f in ("default_sets", "default_reps", "default_hold", "default_frequency")}
    for f, v in raw.items():
        g = grammar(f, v) if f != "default_frequency" else ("null" if not v else "text")
        gram[f][g] += 1; gram_status[(f, g, st)] += 1
        if f != "default_frequency" and g in ("non_numeric_text", "per_side_qualifier", "rest_stored_as_hold", "free_text_with_numbers"):
            add(r, f"NONSTANDARD_{f.upper()}", "medium" if g != "rest_stored_as_hold" else "high", v, grammar=g)
    # D1 schedule
    sch = d1["schedule"]
    fr_src = dr.get("frequency") or r.get("default_frequency")
    if fr_src and sch["pattern"] == "unknown":
        add(r, "DOSE_V1_SCHEDULE_UNPARSED", "high", fr_src, default_frequency=r.get("default_frequency"),
            dosage_ranges_frequency=dr.get("frequency"))
    if fr_src and sch["pattern"] in ("event", "protocol") and re.search(r"\d+\s*(x|times)\s*/?\s*(day|week|daily|wk)|\d+\s*days?\s*/\s*(week|wk)", str(fr_src).lower()):
        add(r, "DOSE_V1_SCHEDULE_COUNT_DROPPED", "medium", fr_src, pattern=sch["pattern"])
    if dr.get("frequency") and r.get("default_frequency") and str(dr["frequency"]).strip().lower() != str(r["default_frequency"]).strip().lower():
        alt = dose.parse_frequency(r["default_frequency"])
        sem = (alt["sessions_per_day"], alt["days_per_week"]) != (sch["sessions_per_day"], sch["days_per_week"])
        add(r, "FREQUENCY_FIELD_CONFLICT", "high" if sem else "low",
            f"dosage_ranges.frequency={dr['frequency']!r} vs default_frequency={r['default_frequency']!r}", semantic_diff=sem)
    # D3/D4 sets & reps lost / conflicting
    gs = grammar("default_sets", raw["default_sets"]); gr = grammar("default_reps", raw["default_reps"])
    if gs in ("canonical_numeric", "numeric_with_unit") and not d1["sets"]:
        add(r, "DOSE_V1_SETS_LOST", "medium", raw["default_sets"])
    rr = first_range(raw["default_reps"])
    is_time = bool(re.search(r"\b(min|minutes?|sec|secs|seconds?|s)\b", str(raw["default_reps"] or "").lower()))
    if rr and not is_time and not d1["reps"] and not d1["duration_min"]:
        add(r, "DOSE_V1_REPS_LOST", "medium", raw["default_reps"])
    if rr and not is_time and d1["reps"] and (rr[0] < d1["reps"][0] or rr[1] > d1["reps"][1]):
        add(r, "DEFAULT_REPS_OUTSIDE_DOSE_V1_RANGE", "medium", f"default_reps={raw['default_reps']!r} dose_v1.reps={d1['reps']}")
    sr = first_range(raw["default_sets"])
    if sr and d1["sets"] and (sr[0] < d1["sets"][0] or sr[1] > d1["sets"][1]):
        add(r, "DEFAULT_SETS_OUTSIDE_DOSE_V1_RANGE", "medium", f"default_sets={raw['default_sets']!r} dose_v1.sets={d1['sets']}")
    # D5/D6 hold
    hs = secs(raw["default_hold"]) if grammar("default_hold", raw["default_hold"]) not in ("rest_stored_as_hold",) else None
    if hs and hs[1] > 0 and not d1["hold_s"]:
        alt_keys = [k for k in ("hold_min", "hold_sec_min", "hold_sec_max", "hold_seconds_min", "hold_seconds_max", "hold") if k in dr]
        add(r, "DOSE_V1_HOLD_LOST", "high", f"default_hold={raw['default_hold']!r}", unread_dosage_keys=alt_keys)
    if isinstance(dr.get("hold_min"), (int, float)) and isinstance(dr.get("hold_max"), (int, float)) and dr["hold_min"] < dr["hold_max"] \
            and d1["hold_s"] == dose.rng(dr["hold_max"]):
        add(r, "DOSE_V1_HOLD_RANGE_COLLAPSED", "medium", f"hold_min={dr['hold_min']} hold_max={dr['hold_max']} -> dose_v1.hold_s={d1['hold_s']}")
    # D13 spurious duration derived from a reps string
    if d1["duration_min"] and not any(k in dr for k in ("duration_min", "duration_max", "duration_minutes")) \
            and not dose.time_from_text(dr.get("reps")) and dose.time_from_text(r.get("default_reps")) and d1["reps"]:
        add(r, "DOSE_V1_SPURIOUS_DURATION_FROM_REPS_STRING", "high",
            f"default_reps={raw['default_reps']!r} -> duration_min={d1['duration_min']} while reps={d1['reps']}")
    if d1["type"] == "unknown":
        add(r, "DOSE_V1_TYPE_UNKNOWN", "medium", f"sets={d1['sets']} reps={d1['reps']} dur={d1['duration_min']} defaults={raw}")
    if isinstance(dr.get("sets"), str) and not dose.num_range(dr, "sets_min", "sets_max", "sets") and not isinstance(dr.get("sets_min"), (int, float)):
        add(r, "DOSAGE_RANGES_SETS_STRING_UNPARSED", "medium", dr.get("sets"))
    if isinstance(dr.get("reps"), str) and not dose.num_range(dr, "reps_min", "reps_max", "reps") and not isinstance(dr.get("reps_min"), (int, float)) \
            and not dose.time_from_text(dr.get("reps")):
        add(r, "DOSAGE_RANGES_REPS_STRING_UNPARSED", "medium", dr.get("reps"))

qual = {k: C.Counter(DV[r["exercise_id"]]["quality"] for r in grp) for k, grp in (("offerable", OFF), ("pending_review", PEN))}
types = {k: C.Counter(DV[r["exercise_id"]]["type"] for r in grp) for k, grp in (("offerable", OFF), ("pending_review", PEN))}
pat = {k: C.Counter(DV[r["exercise_id"]]["schedule"]["pattern"] for r in grp) for k, grp in (("offerable", OFF), ("pending_review", PEN))}
ic = C.Counter((x["issue"], x["status"]) for x in issues)
ir = C.defaultdict(set)
for x in issues: ir[x["issue"]].add(x["exercise_id"])
unparsed_freq = C.Counter(x["detail"] for x in issues if x["issue"] == "DOSE_V1_SCHEDULE_UNPARSED")
nonstd = {f: C.Counter(str(x["detail"]) for x in issues if x["issue"] == f"NONSTANDARD_{f.upper()}") for f in ("default_sets", "default_reps", "default_hold")}
summ = {"population": {"active": len(A), "offerable": len(OFF), "pending_review": len(PEN)},
        "grammar": {f: dict(c) for f, c in gram.items()},
        "grammar_by_status": {f"{a}|{b}|{c}": v for (a, b, c), v in sorted(gram_status.items())},
        "dose_v1_quality": {k: dict(v) for k, v in qual.items()}, "dose_v1_type": {k: dict(v) for k, v in types.items()},
        "dose_v1_schedule_pattern": {k: dict(v) for k, v in pat.items()},
        "issue_counts": {f"{a}|{b}": v for (a, b), v in sorted(ic.items())},
        "issue_distinct_rows": {k: len(v) for k, v in sorted(ir.items())},
        "issue_rows_owner_verified": {k: len(v & OWN) for k, v in sorted(ir.items())},
        "top_unparsed_frequency": unparsed_freq.most_common(40),
        "top_nonstandard_values": {f: c.most_common(25) for f, c in nonstd.items()},
        "distinct_rows_any_issue": len({x["exercise_id"] for x in issues})}
json.dump({"summary": summ, "issues": issues}, open(OUT, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
print(json.dumps(summ, ensure_ascii=False, indent=1))
