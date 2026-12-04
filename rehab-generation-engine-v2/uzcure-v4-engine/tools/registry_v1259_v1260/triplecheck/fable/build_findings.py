"""Assemble fable_v1260_triplecheck_findings.json from the execution results (read-only on inputs)."""
import sys, json, collections as C, datetime, hashlib, os
sys.dont_write_bytecode = True
SC = r"C:\Users\Admin\.gemini\antigravity-cli\brain\19d81f4c-edd7-4d68-9cce-2024326522e3\scratch"
sys.path.insert(0, SC)
from common import *
OUTDIR = S + r"\audit_v1260"
INITIAL = {"rows": "3398e9dfe08119b3623c9d9776a3dd2ea310af34c29a8de9695e165df7980fe0",
           "rels": "17823fc0d121d763e885b96524a60b1f90d190404d5af31d23675607ab92f90e",
           "media": "58b799dd8cea2070354b3f829c203fb8d4f0994998bac245bc28628595261fde",
           "registry_py": "0e854d0b0cfb367875a259eb119a0b88f540ae1339c8315acc5ae45726c8cee8",
           "aux_prod_baseline": "51fd98b72b2225b9f3ab48dd3b9db9324b0375b3c6da7ecebb6352ed762a7a07",
           "aux_dose_py": "eda074ac7e85bb19e75115c64b55da8c401a517461b99c20f06a8d2b1177fba7"}
INPUTS2 = dict(INPUTS, aux_managed_media=S + r"\live_prod_baseline\db\prod_managed_media.jsonl")
INITIAL["aux_managed_media"] = "8e41a3397ae33ab0c176e57cf43349bc27e5bd726c611d2f2c3d597431c55538"
now = {k: sha(p) for k, p in INPUTS2.items()}
ml = json.load(open(SC + r"\ml_results.json", encoding="utf-8"))
dose = json.load(open(SC + r"\dose_results.json", encoding="utf-8"))
dfix = json.load(open(SC + r"\dose_fix_results.json", encoding="utf-8"))
graph = json.load(open(SC + r"\graph_results.json", encoding="utf-8"))["gates"]
eng = json.load(open(SC + r"\engine_results.json", encoding="utf-8"))
stemfix = json.load(open(SC + r"\stem_fix_results.json", encoding="utf-8"))

# reclassify bracket parity: ru-side vs en-side imbalance
for d in ml["ru_defects"]:
    if d["category"] == "ru_unbalanced_brackets_or_quotes":
        ti = int(d["evidence"].split("=")[1].split(" ")[0])
        d["category"] = "ru_bracket_or_quote_imbalance" if ti != 0 else "en_source_bracket_imbalance_ru_balanced"
        d["severity"] = "low"

def summarize(L):
    by = C.defaultdict(lambda: {"findings": 0, "rows": set(), "offerable_rows": set(), "pending_rows": set(), "owner_verified_rows": set(), "fingerprint_locked_findings": 0, "severity": set(), "scope": set()})
    for d in L:
        k = d.get("category") or d.get("issue")
        b = by[k]; b["findings"] += 1; b["rows"].add(d["exercise_id"])
        (b["offerable_rows"] if d["status"] == "offerable" else b["pending_rows"]).add(d["exercise_id"])
        if d.get("owner_verified_video"): b["owner_verified_rows"].add(d["exercise_id"])
        b["fingerprint_locked_findings"] += int(bool(d.get("fingerprint_locked_field")))
        b["severity"].add(d.get("severity")); b["scope"].add(d.get("scope", "-"))
    return {k: {"findings": v["findings"], "distinct_rows": len(v["rows"]), "offerable_rows": len(v["offerable_rows"]), "pending_review_rows": len(v["pending_rows"]),
                "owner_verified_rows": len(v["owner_verified_rows"]), "fingerprint_locked_findings": v["fingerprint_locked_findings"],
                "severity": sorted(x for x in v["severity"] if x), "scope": sorted(v["scope"])} for k, v in sorted(by.items())}

en_bucket = ml["en_defects"] + [d for d in ml["ru_defects"] if d["category"] == "en_source_bracket_imbalance_ru_balanced"]
ru_bucket = [d for d in ml["ru_defects"] if d["category"] != "en_source_bracket_imbalance_ru_balanced"]
fails = {k: v for k, v in graph.items() if v["result"] == "FAIL"}
sge = []
for k, v in graph.items():
    sge.append({"id": k, "type": "gate", "result": v["result"], "desc": v["desc"], "value": v["value"], "expected": v["expected"], "examples": v["examples"]})
def eitem(i, sev, title, evidence, fix):
    sge.append({"id": i, "type": "engine_code", "result": "FAIL", "severity": sev, "desc": title, "evidence": evidence, "proposed_fix": fix})
eitem("RC-ENG-1", "critical", "registry.load_structure substring stem matching assigns clinically wrong condition codes (als in 'palsy', icu in 'articular', ild in 'mild', sle in 'sleep', humeral in 'glenohumeral', burn in 'burnout', fai in 'failure', tha in 'thawing', acl in 'obstacle')",
      {"replica_equivalence": eng["R1_replica_equivalence"], "substring_hits": eng["R1_substring_hits_classified"]["by_verdict"],
       "rows_with_clinically_wrong_codes": eng["R1_rows_with_clinically_wrong_condition_codes"]["count"],
       "by_code": eng["R1_rows_with_clinically_wrong_condition_codes"]["by_code"], "wrong_pairs": eng["R1_substring_hits_classified"]["wrong_pairs"],
       "rows": eng["R1_rows_with_clinically_wrong_condition_codes"]["all"]},
      {"code": "token-boundary stem matcher (left boundary '^|_'; abbreviation stems <=4 chars also need right boundary) + explicit compound stems (polyneuropath, vestibulopath, imbalance...)",
       "measured_effect_token_boundary_only": {k: stemfix[k] for k in ("rows_changed", "codes_removed", "codes_added", "rows_with_zero_codes_after_fix")}})
eitem("RC-ENG-2", "high", "Lost-update race: reload_registry(force=True) and boot read the catalog fingerprint in a separate transaction AFTER exporting rows; a commit in between is stored as 'already seen' and the watcher never reloads it",
      eng["R6_reload_fingerprint_race"], "Read FINGERPRINT_SQL and EXPORT_SQL inside ONE REPEATABLE READ READ ONLY transaction (or compute the digest from the exported rows) and store that digest.")
eitem("RC-ENG-3", "high", "FINGERPRINT_SQL hashes only exercise_id:version:updated_at -> content edits that do not bump version/updated_at are invisible to the sync watcher",
      {**eng["R5_fingerprint_blind_to_unbumped_edits"], **eng["R5b_rows_sharing_identical_version_and_updated_at"]},
      "Hash md5(row_to_json(e)::text) per row in FINGERPRINT_SQL (or add a BEFORE UPDATE trigger enforcing updated_at=now(), version=version+1). DB trigger existence: NOT VERIFIED (no live DB access in this audit).")
eitem("RC-ENG-4", "medium", "Boot path builds Registry without enforcing verify_registry_integrity (only reload_registry enforces it)",
      eng["R3_registry_constructs_with_failed_integrity"], "In App.__init__ (api.py:58) raise / serve ready:false when Registry(...).integrity['ok'] is False, mirroring reload_registry.")
eitem("RC-ENG-5", "medium", "Integrity gate ignores clinical_profile.structured_instructions and safety.localized completeness (4-language safety text can be empty and still pass)",
      eng["R8_integrity_gate_ignores_structured_and_safety_localization"], "Extend verify_registry_integrity with per-language non-empty checks on structured_instructions.* and safety.localized.* (+ stop_criteria count parity).")
eitem("RC-ENG-6", "low", "Latent crash edge cases (0 live rows affected): display_name as JSON string -> AttributeError; instructions.en=None -> TypeError in Registry._doc; dict items in applicable_conditions -> TypeError in load_structure",
      eng["R4_edge_cases"], "Normalise json/str/None with core.as_list/isinstance guards before .get / slicing.")
eitem("RC-ENG-7", "low", "engine.py ICF query regex \\b[bsde]\\d{3,4}\\b cannot match 5-digit ICF codes (e.g. b28013) used by offerable rows", eng["R7_engine_icf_regex"], "Use \\b[bsde]\\d{3,5}\\b (matches the registry's own ^[bsde]\\d{3,5}$ contract).")
eitem("RC-ENG-8", "low", "Packaged data drift vs live catalog (neutral_names / registry_dose_review placeholder lists reference non-offerable ids; 7,409 offerable rows have no tags.json entry and rely on stem resolution)",
      eng["R9_packaged_data_vs_live"], "Regenerate packaged data from the live catalog at release; add a startup check.")
eitem("RC-ENG-9", "info", "Full deployed Registry build over the 8,259 offerable rows", eng["R9b_full_registry_build"], None)

out = {
    "audit": {"title": "FABLE independent post-v1260 live production triple-check", "generated_at": datetime.datetime.now().astimezone().isoformat(),
              "scope": "100% of 10,221 active rows (8,259 offerable + 1,962 pending_review) and 14,123 edges; no sampling",
              "method": "deterministic Python scripts (read-only); deployed registry.py/dose.py imported from release_v1260 with bytecode writing disabled",
              "scripts": {os.path.basename(p): sha(p) for p in [SC + "\\" + f for f in ("common.py", "audit_ml.py", "audit_dose.py", "audit_graph.py", "audit_engine.py", "dose_fix_verify.py", "stem_fix_verify.py", "build_findings.py", "dose_v1_patched.py", "dose_v1_fix.diff")]}},
    "inputs_sha256": {"initial": INITIAL, "at_build": now, "unchanged": all(now[k] == INITIAL[k] for k in INITIAL), "paths": INPUTS2},
    "population": ml["summary"]["population"],
    "summary": {"uz_cyrl_defects": summarize(ml["uz_cyrl_defects"]), "uz_latn_defects": summarize(ml["uz_latn_defects"]), "ru_defects": summarize(ru_bucket),
                "en_source_defects": summarize(en_bucket), "dose_v1_issues": summarize(dose["issues"]), "dose_v1_engine_metrics": dose["summary"],
                "gates_failed": sorted(fails), "gates_total": len(graph), "uz_cyrl_apostrophe_fix_simulation": ml["summary"]["fix_simulation_uzc"]},
    "uz_cyrl_defects": ml["uz_cyrl_defects"], "uz_latn_defects": ml["uz_latn_defects"], "ru_defects": ru_bucket, "en_source_defects": en_bucket,
    "dose_v1_issues": dose["issues"], "dose_v1_fix_verification": dfix,
    "schema_graph_engine_issues": sge,
}
p = OUTDIR + r"\fable_v1260_triplecheck_findings.json"
json.dump(out, open(p, "w", encoding="utf-8"), ensure_ascii=False, indent=0)
json.dump({k: out[k] for k in ("audit", "inputs_sha256", "population", "summary")}, open(SC + r"\findings_summary.json", "w", encoding="utf-8"), ensure_ascii=False, indent=1)
print("written", p, os.path.getsize(p), "inputs unchanged:", out["inputs_sha256"]["unchanged"])
