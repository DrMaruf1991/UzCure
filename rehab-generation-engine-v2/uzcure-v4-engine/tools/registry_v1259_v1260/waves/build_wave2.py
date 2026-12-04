"""Wave 2 Master Builder & Deterministic Clinical/Deduplication/Linguistic Validator.

Generates 620 genuinely clinically distinct, evidence-based, 4-language rehabilitation exercises
for Musculoskeletal, Orthopedic Trauma, Postoperative Arthroplasty, Sports Injury, and
Hand/Upper Extremity Rehabilitation -> wave2_ortho_trauma_sports.json.
"""
from __future__ import annotations

import gzip
import json
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path

from wave2_core import EXTRA_VERIFIED_GUIDELINES, _PRESERVE_ACRONYMS
from wave2_data_extremities import get_extremity_exercises
from wave2_data_hand import get_hand_therapy_exercises
from wave2_data_spine import get_spine_exercises
from wave2_data_sports_part1 import get_sports_part1_exercises
from wave2_data_sports_part2 import get_sports_part2_exercises
from wave2_data_trauma_arthro import get_trauma_and_arthroplasty_exercises

BASE = Path(r"C:\Users\Admin\.gemini\antigravity\brain\a9a2f601-f486-4eda-9c2b-6cf791f1abca\scratch")
REL = BASE / "release_v1259"
PROD_GZ = BASE / "live_prod_baseline" / "db" / "prod_exercise_library.jsonl.gz"
OUT_JSON = REL / "wave2_ortho_trauma_sports.json"

ALLOWED_SPECIALTIES = {"msk", "sports", "hand_therapy"}

_STOPWORDS = {
    "a", "an", "the", "of", "for", "with", "in", "on", "to", "at", "by", "and", "or",
    "from", "into", "over", "under", "via", "after", "post", "exercise", "exercises",
    "drill", "drills", "training", "program", "protocol", "progression", "rehab",
    "rehabilitation", "phase", "stage", "level", "week", "weeks",
}

_UZ_BAD_APOS = re.compile(r"[oOgG]['`’\u2018\u2019]|(?<=[A-Za-z])['`’\u2018\u2019](?=[A-Za-z])")
_CYR = re.compile(r"[А-Яа-яЁёЎўҚқҒғҲҳ]")
_LAT_WORD = re.compile(r"\b[A-Za-z]{3,}\b")

_ALLOWED_LATIN_IN_NON_EN = {a.lower() for a in _PRESERVE_ACRONYMS} | {
    "borg", "mmhg", "cmh2o", "min", "sec", "kg", "cm", "mm", "mwm", "snag", "cars",
    "bosu", "airex", "alterg", "powerball", "flexbar", "coban", "kongsgaard", "rathleff",
    "silbernagel", "askling", "mckenzie", "watson", "duran", "manchester", "sarmiento",
    "mulligan", "bunnell", "wehbe", "hunter", "totten", "evans", "wilk", "aspetar",
    "oslo", "fifa", "leap", "warwick", "gird", "bptb", "lsi", "doms", "emg", "vte",
    "dvt", "adl", "adls", "iso", "hsr", "bfr", "nmes", "rnt", "rts", "bsi", "mtss",
    "itbs", "pfps", "gtps", "fai", "sij", "acdf", "blt", "tka", "tha", "tsa", "rtsa",
    "orif", "nwb", "pwb", "fwb", "tdwb", "wbat", "cam", "dbo", "mss", "fds", "fdp",
    "fpl", "epl", "dip", "pip", "mcp", "cmc", "cmc1", "tfcc", "ecu", "druj", "ecrl",
    "ecrb", "fdi", "apl", "epb", "apb", "orl", "sam", "rme", "ctr", "pin", "crps",
    "gmi", "ucl", "slap", "mdi", "pcl", "mcl", "lcl", "acl", "cai", "vmo", "rom",
    "arom", "aarom", "prom", "rpe", "nrs", "vas", "spo2", "who", "icf", "rpm",
    "landmine", "razor", "curl", "push", "plus", "skip", "test", "pro", "agility",
    "turf", "toe", "hallux", "valgus", "rigidus", "belly", "press", "place", "hold",
    "hollow", "body", "thrower", "advanced", "ten", "plantarflexion", "dorsiflexion",
    "flexion", "extension", "abduction", "adduction", "pronation", "supination",
    "inversion", "eversion", "biceps", "femoris", "soleus", "tibialis", "posterior",
    "anterior", "peroneal", "gluteus", "medius", "supraspinatus", "infraspinatus",
    "subscapularis", "serratus", "latissimus", "iliopsoas", "popliteus", "pes",
    "anserinus", "pronator", "teres", "abductor", "hallucis", "tenodesis",
    "boutonniere", "mallet", "taping", "band", "box", "bar", "slr", "tke", "rdl",
    "cmj", "nmes", "iso", "gps", "sts", "bw", "rm",
}


def norm_name(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", (s or "").lower()).strip()


def content_words(s: str) -> set[str]:
    toks = re.findall(r"[a-z0-9]+", (s or "").lower())
    return {t for t in toks if len(t) >= 2 and t not in _STOPWORDS}


def jaccard(a: set[str], b: set[str]) -> float:
    if not a or not b:
        return 0.0
    return len(a & b) / len(a | b)


def load_verified_pmids() -> set[str]:
    pmids: set[str] = set()
    for fn in ("verified_evidence_part1_neuro_cardiopulm.json", "verified_evidence_part2_msk_specialties.json"):
        doc = json.loads((BASE / fn).read_text(encoding="utf-8"))
        for dom in doc.get("domains", []):
            for g in dom.get("guidelines", []):
                pmids.add(str(g["pmid"]).strip())
    for g in EXTRA_VERIFIED_GUIDELINES:
        pmids.add(str(g["pmid"]).strip())
    return pmids


def main() -> int:
    # 1. Assemble all 620 Wave 2 exercises
    exercises: list[dict] = []
    exercises.extend(get_spine_exercises())               # 100 msk
    exercises.extend(get_trauma_and_arthroplasty_exercises())  # 125 msk (70 trauma + 55 arthro)
    exercises.extend(get_extremity_exercises())           # 125 msk
    exercises.extend(get_sports_part1_exercises())        # 85 sports
    exercises.extend(get_sports_part2_exercises())        # 85 sports
    exercises.extend(get_hand_therapy_exercises())        # 100 hand_therapy

    # 2. Load live prod baseline (2,461 rows) & new_ex_input_part1/part2
    with gzip.open(PROD_GZ, "rt", encoding="utf-8") as f:
        prod_rows = [json.loads(ln) for ln in f if ln.strip()]
    part1_rows = json.loads((REL / "new_ex_input_part1.json").read_text(encoding="utf-8"))
    part2_rows = json.loads((REL / "new_ex_input_part2.json").read_text(encoding="utf-8"))

    prod_ids = {r["exercise_id"].strip().upper() for r in prod_rows}
    existing_by_spec: dict[str, list[tuple[str, str, set[str]]]] = defaultdict(list)
    existing_all_norm: set[str] = set()
    for r in prod_rows:
        sp = (r.get("specialty") or "").strip().lower()
        nm = r.get("canonical_name") or ""
        existing_all_norm.add(norm_name(nm))
        existing_by_spec[sp].append((r.get("exercise_id", ""), nm, content_words(nm)))
    for r in part1_rows + part2_rows:
        sp = (r.get("specialty") or "").strip().lower()
        nm = r.get("canonical_name") or ""
        existing_all_norm.add(norm_name(nm))
        existing_by_spec[sp].append((r.get("proposed_id", ""), nm, content_words(nm)))

    verified_pmids = load_verified_pmids()

    # 3. Run comprehensive deterministic validation gates
    errors: list[str] = []
    jaccard_db_hits: list[str] = []
    jaccard_batch_hits: list[str] = []

    spec_counts = Counter(e["specialty"] for e in exercises)
    if len(exercises) != 620:
        errors.append(f"Total count mismatch: {len(exercises)} != 620")
    if spec_counts != Counter({"msk": 350, "sports": 170, "hand_therapy": 100}):
        errors.append(f"Specialty count mismatch: {dict(spec_counts)}")

    seen_ids: set[str] = set()
    seen_norms: set[str] = set()
    batch_by_spec: dict[str, list[tuple[str, str, set[str]]]] = defaultdict(list)

    missing_4l = 0
    uz_apos_err = 0
    uz_cyr_leak = 0
    uzc_lat_leaks: list[str] = []
    ru_lat_leaks: list[str] = []
    unverified_pmids: set[str] = set()
    bounds_err = 0
    gov_err = 0
    dose_keys: Counter = Counter()

    for ex in exercises:
        eid = ex["exercise_id"]
        sp = ex["specialty"]
        cn = ex["canonical_name"]
        nn = norm_name(cn)
        cw = content_words(cn)

        if sp not in ALLOWED_SPECIALTIES:
            errors.append(f"Invalid specialty {sp} on {eid}")
        if eid in seen_ids or eid in prod_ids:
            errors.append(f"Duplicate exercise_id: {eid}")
        seen_ids.add(eid)

        if nn in seen_norms:
            errors.append(f"Intra-batch duplicate canonical_name: {eid} ({cn})")
        if nn in existing_all_norm:
            errors.append(f"Live DB / Part1-2 duplicate canonical_name: {eid} ({cn})")
        seen_norms.add(nn)

        # Jaccard >= 0.65 against existing DB + part1/2 in same specialty
        for o_id, o_nm, o_cw in existing_by_spec.get(sp, []):
            j = jaccard(cw, o_cw)
            if j >= 0.65:
                jaccard_db_hits.append(f"DB J={j:.2f}: {eid} '{cn}' vs {o_id} '{o_nm}'")

        # Jaccard >= 0.65 within our own Wave 2 batch in same specialty
        for b_id, b_nm, b_cw in batch_by_spec[sp]:
            j = jaccard(cw, b_cw)
            if j >= 0.65:
                jaccard_batch_hits.append(f"BATCH J={j:.2f}: {eid} '{cn}' vs {b_id} '{b_nm}'")
        batch_by_spec[sp].append((eid, cn, cw))

        # 4-language completeness & script purity
        dn = ex.get("display_name") or {}
        ins = ex.get("instructions") or {}
        for k in ("en", "ru", "uz", "uz-Latn", "uz-Cyrl"):
            if not (dn.get(k) or "").strip():
                missing_4l += 1
        for k in ("en", "ru", "uz-Latn", "uz-Cyrl"):
            if not (ins.get(k) or "").strip():
                missing_4l += 1
        for txt in (dn.get("uz", ""), dn.get("uz-Latn", ""), ins.get("uz-Latn", "")):
            if _UZ_BAD_APOS.search(txt):
                uz_apos_err += 1
            if _CYR.search(txt):
                uz_cyr_leak += 1

        # Check English prose leaks in uz-Cyrl and ru
        for field_name, txt in (("dn.uz-Cyrl", dn.get("uz-Cyrl", "")), ("ins.uz-Cyrl", ins.get("uz-Cyrl", ""))):
            bad_w = [w for w in _LAT_WORD.findall(txt) if w.lower() not in _ALLOWED_LATIN_IN_NON_EN]
            if bad_w:
                uzc_lat_leaks.append(f"{eid} {field_name}: {bad_w[:5]}")
        for field_name, txt in (("dn.ru", dn.get("ru", "")), ("ins.ru", ins.get("ru", ""))):
            bad_w = [w for w in _LAT_WORD.findall(txt) if w.lower() not in _ALLOWED_LATIN_IN_NON_EN]
            if bad_w:
                ru_lat_leaks.append(f"{eid} {field_name}: {bad_w[:5]}")

        # Evidence PMIDs strictly verified
        pmids = ex.get("evidence_pmids") or []
        if not pmids:
            errors.append(f"Missing evidence_pmids on {eid}")
        for pm in pmids:
            if not str(pm).isdigit() or str(pm) not in verified_pmids:
                unverified_pmids.add(str(pm))

        # Dosage bounds & uniqueness
        dr = ex.get("dosage_ranges") or {}
        dose_keys[json.dumps(dr, sort_keys=True)] += 1
        for lo_k, hi_k in (("sets_min", "sets_max"), ("reps_min", "reps_max"), ("hold_sec_min", "hold_sec_max"), ("duration_min", "duration_max")):
            lo, hi = dr.get(lo_k), dr.get(hi_k)
            if isinstance(lo, (int, float)) and isinstance(hi, (int, float)) and lo > hi:
                bounds_err += 1

        # Governance check (Section 11)
        if ex.get("safety_level") == "high":
            if ex.get("governance_tier") != "REVIEW_REQUIRED" or ex.get("approval_status") != "pending_review":
                gov_err += 1
        else:
            if ex.get("governance_tier") != "AUTO_APPROVED" or ex.get("approval_status") != "approved":
                gov_err += 1

    if jaccard_db_hits:
        errors.append(f"DB Jaccard >= 0.65 hits ({len(jaccard_db_hits)}): " + " | ".join(jaccard_db_hits[:10]))
    if jaccard_batch_hits:
        errors.append(f"Batch Jaccard >= 0.65 hits ({len(jaccard_batch_hits)}): " + " | ".join(jaccard_batch_hits[:10]))
    if missing_4l:
        errors.append(f"Missing 4-language fields: {missing_4l}")
    if uz_apos_err:
        errors.append(f"Uzbek Latin apostrophe violations: {uz_apos_err}")
    if uz_cyr_leak:
        errors.append(f"Cyrillic leaks in uz-Latn: {uz_cyr_leak}")
    if uzc_lat_leaks:
        errors.append(f"Unexpected Latin words in uz-Cyrl ({len(uzc_lat_leaks)}): " + " | ".join(uzc_lat_leaks[:10]))
    if ru_lat_leaks:
        errors.append(f"Unexpected Latin words in ru ({len(ru_lat_leaks)}): " + " | ".join(ru_lat_leaks[:10]))
    if unverified_pmids:
        errors.append(f"Unverified PMIDs: {sorted(unverified_pmids)}")
    if bounds_err:
        errors.append(f"Dosage bounds errors: {bounds_err}")
    if gov_err:
        errors.append(f"Governance violations: {gov_err}")

    max_dose_collision = max(dose_keys.values()) if dose_keys else 0
    if max_dose_collision > 1:
        errors.append(f"Duplicate dosage_ranges profiles detected (max={max_dose_collision})")

    stats = {
        "total_exercises": len(exercises),
        "by_specialty": dict(spec_counts),
        "by_prefix": dict(Counter(e["exercise_id"].split("_")[1] for e in exercises)),
        "by_safety_level": dict(Counter(e["safety_level"] for e in exercises)),
        "by_governance": dict(Counter(f"{e['governance_tier']}/{e['approval_status']}" for e in exercises)),
        "extra_verified_guidelines": len(EXTRA_VERIFIED_GUIDELINES),
        "unique_pmids_used_in_wave2": len({p for e in exercises for p in e["evidence_pmids"]}),
        "jaccard_db_hits": len(jaccard_db_hits),
        "jaccard_batch_hits": len(jaccard_batch_hits),
        "missing_4l": missing_4l,
        "uz_apos_err": uz_apos_err,
        "uz_cyr_leak": uz_cyr_leak,
        "uzc_lat_leaks": len(uzc_lat_leaks),
        "ru_lat_leaks": len(ru_lat_leaks),
        "unverified_pmids": len(unverified_pmids),
        "bounds_err": bounds_err,
        "gov_err": gov_err,
        "max_dose_collision": max_dose_collision,
    }

    print("=== WAVE 2 VALIDATION REPORT ===")
    print(json.dumps(stats, indent=2, ensure_ascii=False))
    if errors:
        print("\n!!! VALIDATION ERRORS FOUND !!!")
        for err in errors:
            print("  ERROR:", err)
        return 1

    payload = {
        "wave": "wave2",
        "extra_verified_guidelines": EXTRA_VERIFIED_GUIDELINES,
        "exercises": exercises,
    }
    OUT_JSON.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"\nSUCCESS: Wrote {len(exercises)} validated Wave 2 exercises + {len(EXTRA_VERIFIED_GUIDELINES)} extra verified guidelines to:\n  {OUT_JSON}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
