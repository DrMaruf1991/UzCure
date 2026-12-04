"""B-fix: zero-regression proof for the proposed dose.py patch (old deployed vs patched) over 100% of active rows."""
import sys, json, importlib.util, collections as C, copy, hashlib
sys.dont_write_bytecode = True
sys.path.insert(0, r"C:\Users\Admin\.gemini\antigravity-cli\brain\19d81f4c-edd7-4d68-9cce-2024326522e3\scratch")
from common import *
sys.stdout.reconfigure(encoding="utf-8")
SC = r"C:\Users\Admin\.gemini\antigravity-cli\brain\19d81f4c-edd7-4d68-9cce-2024326522e3\scratch"
def mod(name, path):
    sp = importlib.util.spec_from_file_location(name, path); m = importlib.util.module_from_spec(sp); sp.loader.exec_module(m); return m
old = mod("dose_old", AUX_DOSE); new = mod("dose_new", SC + r"\dose_v1_patched.py")
rows = load(IN_ROWS); OWN = {a["exercise_id"] for a in load(IN_MEDIA)}
A = [r for r in rows if r["is_active"] is True]; OFF = [r for r in A if offerable(r)]
before_fp = {r["exercise_id"]: fp(r) for r in A}
rows_copy = copy.deepcopy(A)
res = {}
for label, pop in (("offerable", OFF), ("all_active", A)):
    o = {r["exercise_id"]: r["dose_v1"] for r in old.normalize_rows(pop)}
    n = {r["exercise_id"]: r["dose_v1"] for r in new.normalize_rows(pop)}
    ch = C.Counter(); illegal = []; recovered = C.Counter(); widened = 0; q = C.Counter(); examples = C.defaultdict(list)
    for i in o:
        a, b = o[i], n[i]
        for k in ("type", "sets", "reps", "duration_min", "hold_s", "intensity", "quality", "provenance"):
            if a[k] != b[k]:
                ch[k] += 1
                if a[k] in (None, "unknown") and b[k] not in (None, "unknown"):
                    recovered[k] += 1
                    if len(examples[k]) < 5: examples[k].append(f"{i}: {a[k]} -> {b[k]}")
                elif k == "hold_s" and a[k] and b[k] and a[k][1] == b[k][1] and b[k][0] < a[k][0]:
                    widened += 1
                    if len(examples["hold_widened"]) < 5: examples["hold_widened"].append(f"{i}: {a[k]} -> {b[k]}")
                elif k == "quality":
                    q[f"{a[k]}->{b[k]}"] += 1
                elif k == "type" and a[k] == "task" and b[k] == "reps":
                    q["type task->reps"] += 1
                else:
                    illegal.append(f"{i}.{k}: {a[k]} -> {b[k]}")
        sa, sb = a["schedule"], b["schedule"]
        if sa != sb:
            ch["schedule"] += 1
            if sa["pattern"] == "unknown" and sb["pattern"] != "unknown":
                recovered["schedule"] += 1
                if len(examples["schedule"]) < 8: examples["schedule"].append(f"{i}: {sa['raw']!r} -> {sb['pattern']} spd={sb['sessions_per_day']} dpw={sb['days_per_week']}")
            else:
                illegal.append(f"{i}.schedule: {sa} -> {sb}")
        if (a["quality"] == "template_suspect") != (b["quality"] == "template_suspect"):
            illegal.append(f"{i}: template_suspect flag changed")
    res[label] = {"rows": len(o), "field_changes": dict(ch), "null_to_value_recovered": dict(recovered), "hold_ranges_widened_to_reviewed_min": widened,
                  "quality_transitions": dict(q), "illegal_changes": len(illegal), "illegal_examples": illegal[:20], "examples": dict(examples),
                  "quality_before": dict(C.Counter(v["quality"] for v in o.values())), "quality_after": dict(C.Counter(v["quality"] for v in n.values())),
                  "type_before": dict(C.Counter(v["type"] for v in o.values())), "type_after": dict(C.Counter(v["type"] for v in n.values())),
                  "owner_verified_rows_changed": sum(1 for i in o if i in OWN and o[i] != n[i])}
res["input_rows_unmutated"] = rows_copy == A
res["fingerprints_unchanged"] = all(before_fp[r["exercise_id"]] == fp(r) for r in A)
# targeted unit assertions for the owner's examples
ex = {"8/side": new.strict_count("8/side"), "10-12 reps/side": new.strict_count("10-12 reps/side"), "12-15 catches": new.strict_count("12-15 catches"),
      "20-30 sec": new.strict_seconds("20-30 sec"), "60s rest": new.strict_seconds("60s rest"), "na": new.parse_frequency("na")["pattern"],
      "progressive": new.parse_frequency("progressive")["pattern"], "first 48-72 hours": new.parse_frequency("first 48-72 hours")["pattern"],
      "nightly": [new.parse_frequency("nightly")[k] for k in ("pattern", "sessions_per_day", "days_per_week")],
      "3x/workday": [new.parse_frequency("3x/workday")[k] for k in ("pattern", "sessions_per_day", "days_per_week")]}
res["owner_example_parsing"] = ex
assert ex["8/side"] == [8, 8] and ex["12-15 catches"] is None and ex["20-30 sec"] == [20, 30] and ex["60s rest"] is None
assert ex["na"] == "unknown" and ex["progressive"] == "unknown" and ex["first 48-72 hours"] == "protocol"
json.dump(res, open(SC + r"\dose_fix_results.json", "w", encoding="utf-8"), ensure_ascii=False, indent=1)
print(json.dumps(res, ensure_ascii=False, indent=1))
