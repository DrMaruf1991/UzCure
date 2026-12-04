"""C2. Deployed v1260 registry.py execution probes (read-only import of release_v1260/uzcure_v4; no DB, no network)."""
import sys, json, re, copy, hashlib, collections as C, types, threading
sys.dont_write_bytecode = True
sys.path.insert(0, r"C:\Users\Admin\.gemini\antigravity-cli\brain\19d81f4c-edd7-4d68-9cce-2024326522e3\scratch")
from common import *
sys.path.insert(0, REL_DIR)
sys.stdout.reconfigure(encoding="utf-8")
OUT = r"C:\Users\Admin\.gemini\antigravity-cli\brain\19d81f4c-edd7-4d68-9cce-2024326522e3\scratch\engine_results.json"
from uzcure_v4 import registry as REG, core as CORE
assert REG.__file__.lower() == IN_REG.lower(), REG.__file__

rows = load(IN_ROWS)
OFFR = sorted([r for r in rows if offerable(r)], key=lambda r: r["exercise_id"])
PENR = [r for r in rows if r["is_active"] and not offerable(r)]
P = {}

# ---------- R1/R2: condition stem resolution ----------
vmap = json.loads((REG.PKG_DATA / "condition_vocab.json").read_text(encoding="utf-8"))["map"]
tags = json.loads((REG.PKG_DATA / "tags.json").read_text(encoding="utf-8"))["tags"]
real = copy.deepcopy(OFFR)
vocab, groups = REG.load_structure(real)
REAL = {r["exercise_id"]: (tuple(r["_codes"]), r["_general"]) for r in real}

vmap_norm = {}
for k, v in vmap.items():
    if v["group"] != "non_diagnostic":
        vmap_norm.setdefault(k.strip().lower().replace(" ", "_").replace("-", "_"), (v["code"], v["group"]))
for t in tags.values():
    for n in t.get("new_codes", []):
        c = REG.NEW_CODE_MERGE.get(n["code"], n["code"]); vmap_norm.setdefault(c, (c, n["group"]))

def suspect(stem, s, i):
    """substring hit that is not a whole-token/prefix match: left must be start or '_', and short abbreviation stems
    (<=4 chars, no '_') must also end at a token boundary."""
    left_ok = i == 0 or s[i - 1] == "_" or stem.startswith("_")
    j = i + len(stem)
    right_ok = j == len(s) or s[j] == "_" or stem.endswith("_")
    if not left_ok:
        return True
    if len(stem.strip("_")) <= 4 and "_" not in stem.strip("_") and not right_ok:
        return True
    return False

def resolve(r, skip_suspect=False, continue_dead=False, log=None):
    codes, gen = set(), False
    def addc(code):
        c = REG.NEW_CODE_MERGE.get(code, code)
        if c in vocab:
            codes.add(c); return True
        return False
    def stems(s, src):
        for stem, tc in REG._CONDITION_STEM_RULES:
            i = s.find(stem)
            if i < 0:
                continue
            sus = suspect(stem, s, i)
            if skip_suspect and sus and (skip_suspect is True or skip_suspect(stem, s)):
                continue
            ok = addc(tc)
            if log is not None:
                log.append((r["exercise_id"], src, s, stem, tc, sus, ok))
            if ok or not continue_dead:
                return
    for raw in CORE.as_list(r.get("applicable_conditions")):
        m = vmap.get(raw)
        if m and m["group"] != "non_diagnostic":
            codes.add(m["code"]); continue
        if not isinstance(raw, str) or not raw.strip():
            continue
        norm = raw.strip().lower().replace(" ", "_").replace("-", "_")
        if norm in vmap_norm:
            codes.add(vmap_norm[norm][0]); continue
        if norm in vocab:
            addc(norm); continue
        stems(norm, "applicable_conditions")
    t = tags.get(r["exercise_id"])
    if t and not codes:
        codes |= set(t["codes"]) | {REG.NEW_CODE_MERGE.get(n["code"], n["code"]) for n in t.get("new_codes", [])}
        gen = t["general"]
    if not codes:
        blob = f"{r.get('canonical_name') or ''} {r.get('subcategory') or ''} {r.get('category') or ''}".lower().replace(" ", "_").replace("-", "_")
        stems(blob, "name_blob")
    if not codes:
        fb = REG._SPECIALTY_FALLBACK_CODE.get(str(r.get("specialty") or "").lower())
        if fb:
            addc(fb); gen = True
    return tuple(sorted(codes)), gen

log = []
equiv = sum(resolve(r, log=log) == REAL[r["exercise_id"]] for r in OFFR)
P["R1_replica_equivalence"] = {"rows": len(OFFR), "identical_to_deployed_load_structure": equiv}
sus_hits = [x for x in log if x[5] and x[6]]
P["R1_suspect_stem_hits"] = {"count": len(sus_hits), "distinct_rows": len({x[0] for x in sus_hits}),
                             "by_stem": C.Counter(f"{x[3]}->{x[4]}" for x in sus_hits).most_common(40),
                             "examples": [f"{x[0]}: {x[1]} '{x[2]}' matched stem '{x[3]}' -> {x[4]}" for x in sus_hits[:40]]}
wrong_rows = []
for r in OFFR:
    a = REAL[r["exercise_id"]][0]; b = resolve(r, skip_suspect=True)[0]
    if set(a) - set(b):
        wrong_rows.append({"exercise_id": r["exercise_id"], "deployed_codes": list(a), "codes_without_substring_hits": list(b),
                           "spurious": sorted(set(a) - set(b)), "conditions": r.get("applicable_conditions")[:6], "canonical_name": r.get("canonical_name")})
P["R1_rows_with_spurious_condition_codes"] = {"count": len(wrong_rows), "by_spurious_code": C.Counter(c for w in wrong_rows for c in w["spurious"]).most_common(30),
                                              "examples": wrong_rows[:25]}
dead = [(s, t) for s, t in REG._CONDITION_STEM_RULES if REG.NEW_CODE_MERGE.get(t, t) not in vocab]
P["R2_dead_stem_targets_not_in_vocab"] = {"count": len(dead), "stems": dead}
dead_hits = [x for x in log if not x[6]]
improved = [r["exercise_id"] for r in OFFR if resolve(r, continue_dead=True)[0] != REAL[r["exercise_id"]][0]]
P["R2_rows_blocked_by_dead_stem_break"] = {"dead_stem_hits": len(dead_hits), "rows_that_would_resolve_if_loop_continued": len(improved),
                                           "examples": [f"{x[0]}: '{x[2]}' first stem '{x[3]}'->{x[4]} not in vocab" for x in dead_hits[:20]]}
gen_rows = [i for i, (c, g) in REAL.items() if g]
P["R2b_rows_on_specialty_fallback_or_general"] = len(gen_rows)

PLAUSIBLE = [("neuropath", "polyneuropathy"), ("vestibul", "presbyvestibulopathy"), ("lymphedema", "phlebolymphedema"), ("discectomy", "microdiscectomy"),
             ("balance", "chronic_imbalance"), ("balance", "multifactorial_imbalance"), ("balance", "darkness_imbalance"), ("attention", "inattention"),
             ("thoracic", "cervicothoracic"), ("t2d", "t2dm"), ("afo", "kafo"), ("adl", "iadl"), ("cervical", "craniocervical")]
QUESTIONABLE = [("frailty", "prefrailty"), ("diabetes", "prediabetes"), ("scoliosis", "kyphoscoliosis")]
def verdict(stem, s):
    if any(st == stem and sub in s for st, sub in PLAUSIBLE):
        return "plausible"
    if any(st == stem and sub in s for st, sub in QUESTIONABLE):
        return "questionable"
    return "wrong"
log2 = []
for r in OFFR:
    resolve(r, log=log2)
sus2 = [x for x in log2 if x[5] and x[6]]
P["R1_substring_hits_classified"] = {"total_hits": len(sus2), "by_verdict": dict(C.Counter(verdict(x[3], x[2]) for x in sus2)),
    "wrong_pairs": C.Counter(f"{x[3]}->{x[4]} in \x27{x[2]}\x27" for x in sus2 if verdict(x[3], x[2]) == "wrong").most_common(80),
    "questionable_pairs": C.Counter(f"{x[3]}->{x[4]} in \x27{x[2]}\x27" for x in sus2 if verdict(x[3], x[2]) == "questionable").most_common(20)}
wrong_def = []
for r in OFFR:
    a = REAL[r["exercise_id"]][0]; b = resolve(r, skip_suspect=lambda st, s: verdict(st, s) == "wrong")[0]
    if set(a) - set(b):
        wrong_def.append({"exercise_id": r["exercise_id"], "spurious_codes": sorted(set(a) - set(b)), "codes_after_fix": list(b)})
P["R1_rows_with_clinically_wrong_condition_codes"] = {"count": len(wrong_def), "by_code": C.Counter(c for w in wrong_def for c in w["spurious_codes"]).most_common(30),
    "rows_left_with_no_codes_after_fix": sum(1 for w in wrong_def if not w["codes_after_fix"]), "all": wrong_def}

# ---------- R3: Registry boot path does not enforce integrity ----------
sub = copy.deepcopy(OFFR[:40])
sub[0]["display_name"] = dict(sub[0]["display_name"]); sub[0]["display_name"]["ru"] = ""
sub[1]["instructions"] = dict(sub[1]["instructions"]); sub[1]["instructions"]["uz-Cyrl"] = "   "
try:
    reg = REG.Registry(sub, None, sync_source="probe")
    P["R3_registry_constructs_with_failed_integrity"] = {"constructed": True, "integrity": reg.integrity, "status_integrity_ok": reg.status()["integrity_ok"]}
except Exception as e:
    P["R3_registry_constructs_with_failed_integrity"] = {"constructed": False, "error": repr(e)}

# ---------- R4: crash edge cases ----------
def tryit(fn):
    try:
        return {"ok": True, "result": str(fn())[:200]}
    except Exception as e:
        return {"ok": False, "exception": type(e).__name__, "msg": str(e)[:200]}
base = copy.deepcopy(OFFR[0])
r_str_dn = dict(base, display_name=json.dumps(base["display_name"], ensure_ascii=False))
r_none_en = dict(base, instructions=dict(base["instructions"], en=None))
r_list_cond = dict(base, applicable_conditions=[{"code": "stroke"}])
P["R4_edge_cases"] = {
    "verify_registry_integrity(display_name as JSON string)": tryit(lambda: REG.verify_registry_integrity([r_str_dn])),
    "Registry._doc(instructions.en=None)": tryit(lambda: REG.Registry._doc(r_none_en)),
    "verify_registry_integrity(instructions.en=None)": tryit(lambda: REG.verify_registry_integrity([r_none_en])),
    "load_structure(applicable_conditions=[dict])": tryit(lambda: REG.load_structure([copy.deepcopy(r_list_cond)])),
    "live_rows_display_name_not_dict": sum(not isinstance(r.get("display_name"), dict) for r in OFFR),
    "live_rows_instructions_en_not_str": sum(not isinstance((r.get("instructions") or {}).get("en"), str) for r in OFFR),
    "live_rows_applicable_conditions_non_str_items": sum(any(not isinstance(c, str) for c in (r.get("applicable_conditions") or [])) for r in OFFR),
}

# ---------- R5: FINGERPRINT_SQL blind spot (python replica of the SQL formula) ----------
def fp_sql(rs):
    s = "|".join(f"{r['exercise_id']}:{r.get('version') if r.get('version') is not None else 0}:{r.get('updated_at') or ''}" for r in sorted(rs, key=lambda r: r["exercise_id"]))
    return hashlib.sha256(s.encode("utf-8")).hexdigest()
a = copy.deepcopy(OFFR); b = copy.deepcopy(OFFR)
b[5]["instructions"] = dict(b[5]["instructions"], ru=b[5]["instructions"]["ru"] + " [edited without version/updated_at bump]")
b[6]["dosage_ranges"] = dict(b[6]["dosage_ranges"], sets_max=99)
ha = hashlib.sha256("\n".join(json.dumps(r, sort_keys=True, ensure_ascii=False) for r in a).encode()).hexdigest()
hb = hashlib.sha256("\n".join(json.dumps(r, sort_keys=True, ensure_ascii=False) for r in b).encode()).hexdigest()
P["R5_fingerprint_blind_to_unbumped_edits"] = {"catalog_sha256_before": fp_sql(a), "catalog_sha256_after_edit": fp_sql(b),
                                               "fingerprint_detects_change": fp_sql(a) != fp_sql(b), "content_hash_detects_change": ha != hb,
                                               "sql_fields_hashed": "exercise_id:version:updated_at only (registry.py FINGERPRINT_SQL)"}
vu = C.Counter((r.get("version"), r.get("updated_at")) for r in OFFR)
P["R5b_rows_sharing_identical_version_and_updated_at"] = {"distinct_pairs": len(vu), "largest_group": vu.most_common(3)}

# ---------- R6: reload race (fingerprint read in a different transaction than the rows) ----------
race = {}
try:
    from uzcure_v4 import api as API
    state = {"db": "A"}
    rowsA = copy.deepcopy(OFFR[:30]); rowsB = copy.deepcopy(OFFR[:30])
    rowsB[0]["instructions"] = dict(rowsB[0]["instructions"], en=rowsB[0]["instructions"]["en"] + " CHANGED")
    def fake_load_rows(s):
        out = copy.deepcopy(rowsA if state["db"] == "A" else rowsB)
        state["db"] = "B"  # a concurrent COMMIT lands right after the export transaction finished
        return out
    def fake_fp(url):
        return {"rows": 30, "max_version": 0, "max_updated_at": "", "catalog_sha256": "fp-" + state["db"]}
    app = object.__new__(API.App)
    app.s = types.SimpleNamespace(registry_source="postgres", database_url="postgresql://probe", data_dir=None, openai_api_key="")
    app.lock = threading.Lock(); app.reload_lock = threading.Lock(); app._last_pg_fingerprint = None; app._last_sync_error = None
    app.svc = types.SimpleNamespace(reg=REG.Registry(copy.deepcopy(rowsA), None))
    orig = (API.load_rows, API.postgres_catalog_fingerprint)
    API.load_rows, API.postgres_catalog_fingerprint = fake_load_rows, fake_fp
    try:
        r1 = app.reload_registry(force=True)
        served_after_force = app.svc.reg.by_id[rowsA[0]["exercise_id"]]["instructions"]["en"].endswith("CHANGED")
        r2 = app.reload_registry(force=False)
        served_after_poll = app.svc.reg.by_id[rowsA[0]["exercise_id"]]["instructions"]["en"].endswith("CHANGED")
    finally:
        API.load_rows, API.postgres_catalog_fingerprint = orig
    race = {"db_state_after_commit": state["db"], "stored_last_fingerprint": app._last_pg_fingerprint,
            "force_reload_result_reloaded": r1.get("reloaded"), "served_registry_has_committed_change_after_force": served_after_force,
            "watcher_poll_reloaded": r2.get("reloaded"), "served_registry_has_committed_change_after_poll": served_after_poll,
            "lost_update": (not served_after_poll) and r2.get("reloaded") is False}
except Exception as e:
    race = {"probe_error": f"{type(e).__name__}: {str(e)[:300]}"}
P["R6_reload_fingerprint_race"] = race

# ---------- R7: ICF regex used by engine retrieval ----------
ENGINE_ICF = re.compile(r"\b[bsde]\d{3,4}\b")
P["R7_engine_icf_regex"] = {"query": "b28013 d4500 b7101 s75011", "matches": ENGINE_ICF.findall("b28013 d4500 b7101 s75011"),
                            "offerable_rows_with_5digit_icf": sum(any(re.fullmatch(r"[bsde]\d{5}", c or "") for c in r.get("icf_codes") or []) for r in OFFR)}

# ---------- R8: integrity gate scope ----------
r_bad_si = copy.deepcopy(OFFR[0])
r_bad_si["clinical_profile"]["structured_instructions"]["ru"] = {}
r_bad_si["clinical_profile"]["safety"]["localized"]["uz-Cyrl"] = {"stop_criteria": [], "pain_rule": ""}
P["R8_integrity_gate_ignores_structured_and_safety_localization"] = REG.verify_registry_integrity([r_bad_si])

# ---------- R9: packaged data files vs live catalog ----------
OFFI = {r["exercise_id"] for r in OFFR}; ALLI = {r["exercise_id"] for r in rows}
neutral = json.loads((REG.PKG_DATA / "neutral_names.json").read_text(encoding="utf-8"))["names"]
need = {"en", "ru", "uz-Latn", "uz-Cyrl"}
dose_review = json.loads((REG.PKG_DATA / "registry_dose_review.json").read_text(encoding="utf-8"))["placeholder"]
P["R9_packaged_data_vs_live"] = {
    "neutral_names_entries": len(neutral), "neutral_ids_not_offerable": len(set(neutral) - OFFI), "neutral_ids_not_in_dump": len(set(neutral) - ALLI),
    "neutral_entries_missing_4lang_keys": [k for k, v in neutral.items() if not need <= set(v)][:20],
    "tags_entries": len(tags), "tags_ids_not_in_dump": len(set(tags) - ALLI), "offerable_rows_without_tags_entry": len(OFFI - set(tags)),
    "placeholder_dose_ids": len(dose_review), "placeholder_ids_not_offerable": len(set(dose_review) - OFFI),
}
try:
    reg_full = REG.Registry(copy.deepcopy(OFFR), None, sync_source="probe")
    bad_shown = []
    for r in reg_full.rows:
        try:
            REG.shown_name(reg_full, r, [])
        except Exception as e:
            bad_shown.append(f"{r['exercise_id']}: {type(e).__name__}")
    P["R9b_full_registry_build"] = {"rows": len(reg_full.rows), "integrity": reg_full.integrity, "shown_name_errors": bad_shown[:20],
                                    "dose_quality": dict(C.Counter(r["dose_v1"]["quality"] for r in reg_full.rows)),
                                    "rows_with_codes": sum(bool(r["_codes"]) for r in reg_full.rows)}
except Exception as e:
    P["R9b_full_registry_build"] = {"error": f"{type(e).__name__}: {e}"}

# ---------- R10: EXPORT_SQL offerable predicate replica ----------
P["R10_offerable_predicate"] = {"python_offerable": len(OFFR), "approval_status_null_active": sum(1 for r in rows if r["is_active"] and r.get("approval_status") is None)}

json.dump(P, open(OUT, "w", encoding="utf-8"), ensure_ascii=False, indent=1, default=str)
print(json.dumps(P, ensure_ascii=False, indent=1, default=str)[:20000])

# ---- appendix: distinct (stem, matched string) pairs for substring hits that changed codes ----
pairs = C.Counter((x[3], x[4], x[2]) for x in sus_hits)
json.dump([[a, b, c, n] for (a, b, c), n in pairs.most_common()], open(OUT.replace("engine_results", "engine_stem_pairs"), "w", encoding="utf-8"), ensure_ascii=False, indent=0)
