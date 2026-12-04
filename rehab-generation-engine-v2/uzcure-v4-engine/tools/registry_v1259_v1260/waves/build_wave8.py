"""Wave 8 Master Builder & Deterministic Clinical/Linguistic/Evidence/Dedup Validator.

Builds 610 genuinely clinically distinct, non-duplicate, evidence-based 4-language rehabilitation
exercises covering:
  - msk (480):
      * Cervical / TMJ / Thoracic / Scapulothoracic Atlas (160) [V1259_W8_SPINE_001..160]
      * Shoulder Complex & Postop Staged Atlas (170)            [V1259_W8_SHLD_001..170]
      * Lumbar Spine / McKenzie / SIJ / Core Atlas (150)        [V1259_W8_CORE_001..150]
  - hand_therapy (130):
      * Elbow, Forearm, Wrist, Digits & Fine-Motor Atlas (130)  [V1259_W8_HAND_001..130]

Output:
  C:\\Users\\Admin\\.gemini\\antigravity\\brain\\a9a2f601-f486-4eda-9c2b-6cf791f1abca\\scratch\\release_v1259\\wave8_msk_upper_spine_deep.json
"""
from __future__ import annotations

import gzip
import json
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path

BASE_SCRATCH = Path(r"C:\Users\Admin\.gemini\antigravity\brain\a9a2f601-f486-4eda-9c2b-6cf791f1abca\scratch")
REL_DIR = BASE_SCRATCH / "release_v1259"
PROD_DB_PATH = BASE_SCRATCH / "live_prod_baseline" / "db" / "prod_exercise_library.jsonl.gz"
OUT_JSON = REL_DIR / "wave8_msk_upper_spine_deep.json"

sys.path.insert(0, str(REL_DIR))

from wave8_modules.core import EXTRA_VERIFIED_GUIDELINES, KEEP_ACRONYMS
from wave8_modules.spine_part1 import get_spine_part1_exercises
from wave8_modules.spine_part2 import get_spine_part2_exercises
from wave8_modules.shoulder_part1 import get_shoulder_part1_exercises
from wave8_modules.shoulder_part2 import get_shoulder_part2_exercises
from wave8_modules.lumbar_core_part1 import get_lumbar_core_part1_exercises
from wave8_modules.lumbar_core_part2 import get_lumbar_core_part2_exercises
from wave8_modules.hand_part1 import get_hand_part1_exercises
from wave8_modules.hand_part2 import get_hand_part2_exercises

TARGET_COUNT = 610

STOPWORDS = {
    "a", "an", "and", "at", "by", "for", "from", "in", "into", "of", "on", "or",
    "the", "to", "with", "without", "exercise", "exercises", "drill", "training",
    "rehab", "rehabilitation", "progression", "regression", "control", "stretch",
    "stretching", "strengthening", "mobility", "mobilization", "hold", "holds",
    "phase", "stage", "degree", "degrees", "deg",
}

_UZ_BAD_APOS = re.compile(r"['`\u2019\u2018]")
_UZ_OG_BAD = re.compile(r"[oOgG]['`\u2019\u2018\u02bc]")
_CYR_RE = re.compile(r"[А-Яа-яЁёЎўҚқҒғҲҳ]")
_LAT_WORD_RE = re.compile(r"\b[A-Za-z]{2,}\b")
_RU_NEG = re.compile(r"\b(не\w*|нет|ни\w*|без\w*|нельзя|избега\w*|запре[щт]\w*|исключ\w*|прекрат\w*|останов\w*|противопоказ\w*|нестабил\w*|остр\w*)", re.I)
_UZL_NEG = re.compile(r"\b(yoʻq|emas|mumkin\s+emas|taqiqlan\w*|toʻxtat\w*|saqlan\w*|qoch\w*|chekla\w*|beqaror|oʻtkir|qarshi\s+koʻrsatma|qilmang|bajarma\w*|oshmang|buzmang|ettirmang)\b", re.I)
_UZC_NEG = re.compile(r"\b(йўқ|эмас|мумкин\s+эмас|тақиқлан\w*|тўхтат\w*|сақлан\w*|қоч\w*|чекла\w*|беқарор|ўткир|қарши\s+кўрсатма|қилманг|бажарма\w*|ошманг|бузманг|эттирманг)\b", re.I)


def norm_name(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", (s or "").lower()).strip()


def content_words(s: str) -> set[str]:
    toks = re.findall(r"[a-z0-9]+", (s or "").lower())
    return {t for t in toks if len(t) > 1 and t not in STOPWORDS}


def jaccard(a: set[str], b: set[str]) -> float:
    if not a or not b:
        return 0.0
    return len(a & b) / len(a | b)


def load_verified_pmids() -> set[str]:
    pmids: set[str] = set()
    for fn in ("verified_evidence_part1_neuro_cardiopulm.json", "verified_evidence_part2_msk_specialties.json"):
        doc = json.loads((BASE_SCRATCH / fn).read_text(encoding="utf-8"))
        for dom in doc.get("domains", []):
            for g in dom.get("guidelines", []):
                if g.get("pmid"):
                    pmids.add(str(g["pmid"]).strip())
    for g in EXTRA_VERIFIED_GUIDELINES:
        pmids.add(str(g["pmid"]).strip())
    return pmids


def load_existing_catalogs() -> tuple[list[dict], set[str], list[str]]:
    """Load prod DB + authored_new_exercises_part*.json + any other wave*.json exercise files."""
    existing: list[dict] = []
    valid_specs: set[str] = set()
    loaded_sources: list[str] = []

    with gzip.open(PROD_DB_PATH, "rt", encoding="utf-8") as f:
        prod_rows = [json.loads(line) for line in f]
    for r in prod_rows:
        valid_specs.add(r["specialty"])
        existing.append({
            "source": "prod_db",
            "exercise_id": r["exercise_id"],
            "canonical_name": r["canonical_name"],
            "specialty": r["specialty"],
        })
    loaded_sources.append(f"prod_db({len(prod_rows)})")

    candidate_files = sorted(REL_DIR.glob("authored_new_exercises_part*.json")) + sorted(REL_DIR.glob("wave*.json"))
    for fp in candidate_files:
        if fp.name.startswith("wave8") or "extra_pmid" in fp.name or "extra_verified_guidelines" in fp.name or "ncbi_verified" in fp.name:
            continue
        try:
            doc = json.loads(fp.read_text(encoding="utf-8"))
        except Exception:
            continue
        rows = doc if isinstance(doc, list) else (doc.get("exercises") or [])
        if not rows or not isinstance(rows[0], dict) or "canonical_name" not in rows[0]:
            continue
        for r in rows:
            existing.append({
                "source": fp.name,
                "exercise_id": r.get("exercise_id") or r.get("proposed_id") or "",
                "canonical_name": r.get("canonical_name") or "",
                "specialty": (r.get("specialty") or "").lower(),
            })
        loaded_sources.append(f"{fp.name}({len(rows)})")

    return existing, valid_specs, loaded_sources


def validate_and_build() -> int:
    exercises = (
        get_spine_part1_exercises()
        + get_spine_part2_exercises()
        + get_shoulder_part1_exercises()
        + get_shoulder_part2_exercises()
        + get_lumbar_core_part1_exercises()
        + get_lumbar_core_part2_exercises()
        + get_hand_part1_exercises()
        + get_hand_part2_exercises()
    )

    existing, valid_specs, loaded_sources = load_existing_catalogs()
    verified_pmids = load_verified_pmids()

    print(f"Loaded reference catalogs: {', '.join(loaded_sources)} (total ref rows={len(existing)})")
    print(f"Loaded verified PMIDs: {len(verified_pmids)} (including {len(EXTRA_VERIFIED_GUIDELINES)} Wave 8 live NCBI-verified)")
    print(f"Authored Wave 8 raw count: {len(exercises)}")

    errors: list[str] = []

    # 1. Exact target count
    if len(exercises) != TARGET_COUNT:
        errors.append(f"Expected exactly {TARGET_COUNT} exercises, got {len(exercises)}")

    # 2. IDs, specialties, exact names
    ref_ids = {r["exercise_id"].strip().upper() for r in existing}
    ref_by_spec_norm: dict[str, set[str]] = defaultdict(set)
    ref_by_spec_cw: dict[str, list[tuple[str, str, set[str]]]] = defaultdict(list)
    for r in existing:
        sp = r["specialty"]
        nn = norm_name(r["canonical_name"])
        ref_by_spec_norm[sp].add(nn)
        ref_by_spec_cw[sp].append((r["source"], r["canonical_name"], content_words(r["canonical_name"])))

    seen_ids: set[str] = set()
    seen_norm_by_spec: dict[str, set[str]] = defaultdict(set)
    seen_cw_by_spec: dict[str, list[tuple[str, str, set[str]]]] = defaultdict(list)

    jaccard_ext_hits: list[str] = []
    jaccard_int_hits: list[str] = []

    # Approved uppercase/mixed Latin tokens allowed inside uz-Cyrl
    allow_lat = set(KEEP_ACRONYMS) | {
        "Bodyblade", "FlexBar", "BOSU", "Oval", "WristWidget", "McKenzie", "McGill",
        "Bankart", "Latarjet", "Belly", "Press", "Front", "Rack", "Suitcase", "Zercher",
        "Halo", "Hook", "Grip", "Tripod", "No", "Money", "Arm", "Bar", "Robbery",
        "Stir", "the", "Pot", "Hip", "Hinge", "Thrower", "Sleeper", "Mallet",
        "TERT", "DRUJ", "ECRL", "FPL", "MCL", "LRTI", "EMG", "CT", "KT",
    }

    missing_4l = 0
    uz_apos_err = 0
    uz_cyr_err = 0
    uzc_lat_leaks: list[str] = []
    neg_err = 0
    unverified_pmids_used: set[str] = set()
    gov_err = 0
    bounds_err = 0

    for ex in exercises:
        eid = ex["exercise_id"]
        cname = ex["canonical_name"]
        sp = ex["specialty"]

        if sp not in valid_specs or sp not in ("msk", "hand_therapy"):
            errors.append(f"Invalid specialty on {eid}: {sp}")

        if eid in ref_ids or eid in seen_ids:
            errors.append(f"Duplicate exercise_id: {eid}")
        seen_ids.add(eid)

        nn = norm_name(cname)
        if nn in ref_by_spec_norm[sp] or nn in seen_norm_by_spec[sp]:
            errors.append(f"Exact duplicate canonical_name in {sp}: {eid} -> '{cname}'")
        seen_norm_by_spec[sp].add(nn)

        cw = content_words(cname)
        # Check Jaccard vs external catalogs
        for src, rname, rcw in ref_by_spec_cw[sp]:
            sim = jaccard(cw, rcw)
            if sim >= 0.65:
                jaccard_ext_hits.append(f"EXT Jaccard={sim:.2f}: {eid} '{cname}' vs [{src}] '{rname}'")
        # Check Jaccard within Wave 8
        for peid, pname, pcw in seen_cw_by_spec[sp]:
            sim = jaccard(cw, pcw)
            if sim >= 0.65:
                jaccard_int_hits.append(f"INT Jaccard={sim:.2f}: {eid} '{cname}' vs {peid} '{pname}'")
        seen_cw_by_spec[sp].append((eid, cname, cw))

        # 4-language completeness & Uzbek orthography
        dn = ex.get("display_name") or {}
        ins = ex.get("instructions") or {}
        for k in ("en", "ru", "uz", "uz-Latn", "uz-Cyrl"):
            if not (dn.get(k) or "").strip():
                missing_4l += 1
        for k in ("en", "ru", "uz-Latn", "uz-Cyrl"):
            if not (ins.get(k) or "").strip():
                missing_4l += 1

        uzl_blobs = [
            dn.get("uz", ""), dn.get("uz-Latn", ""), ins.get("uz-Latn", ""),
            ex.get("therapeutic_objective_4l", {}).get("uz-Latn", ""),
            ex.get("caregiver_therapist_4l", {}).get("uz-Latn", ""),
            ex.get("progression_4l", {}).get("uz-Latn", ""),
            " ".join(ex.get("stop_criteria_4l", {}).get("uz-Latn", [])),
        ]
        for b in uzl_blobs:
            if _UZ_BAD_APOS.search(b) or _UZ_OG_BAD.search(b):
                uz_apos_err += 1
            if _CYR_RE.search(b):
                uz_cyr_err += 1

        uzc_blobs = [
            dn.get("uz-Cyrl", ""), ins.get("uz-Cyrl", ""),
            ex.get("therapeutic_objective_4l", {}).get("uz-Cyrl", ""),
            ex.get("caregiver_therapist_4l", {}).get("uz-Cyrl", ""),
            ex.get("progression_4l", {}).get("uz-Cyrl", ""),
            " ".join(ex.get("stop_criteria_4l", {}).get("uz-Cyrl", [])),
        ]
        for b in uzc_blobs:
            for w in _LAT_WORD_RE.findall(b):
                if w not in allow_lat:
                    if len(uzc_lat_leaks) < 25:
                        uzc_lat_leaks.append(f"{eid}: '{w}' in '{b[:70]}'")

        # Negation polarity parity
        sc = ex.get("stop_criteria_4l") or {}
        ru_s = " ".join(sc.get("ru") or [])
        ul_s = " ".join(sc.get("uz-Latn") or [])
        uc_s = " ".join(sc.get("uz-Cyrl") or [])
        if not (_RU_NEG.search(ru_s) and _UZL_NEG.search(ul_s) and _UZC_NEG.search(uc_s)):
            neg_err += 1

        # PMIDs
        pmids = ex.get("evidence_pmids") or []
        if not pmids:
            errors.append(f"Empty evidence_pmids on {eid}")
        for pm in pmids:
            pms = str(pm).strip()
            if not pms.isdigit() or pms not in verified_pmids:
                unverified_pmids_used.add(pms)

        # Governance
        sl = ex.get("safety_level")
        gt = ex.get("governance_tier")
        ap = ex.get("approval_status")
        if sl == "high" and (gt != "REVIEW_REQUIRED" or ap != "pending_review"):
            gov_err += 1
        if sl in ("low", "moderate") and (gt != "AUTO_APPROVED" or ap != "approved"):
            gov_err += 1

        # Dosage bounds
        dr = ex.get("dosage_ranges") or {}
        for lo, hi in (("sets_min", "sets_max"), ("reps_min", "reps_max"), ("hold_sec_min", "hold_sec_max"), ("frequency_per_week_min", "frequency_per_week_max")):
            if isinstance(dr.get(lo), (int, float)) and isinstance(dr.get(hi), (int, float)) and dr[lo] > dr[hi]:
                bounds_err += 1

    if jaccard_ext_hits:
        errors.append(f"External Jaccard >= 0.65 hits: {len(jaccard_ext_hits)}")
        for h in jaccard_ext_hits[:20]:
            print("  !", h)
    if jaccard_int_hits:
        errors.append(f"Internal Wave 8 Jaccard >= 0.65 hits: {len(jaccard_int_hits)}")
        for h in jaccard_int_hits[:20]:
            print("  !", h)
    if missing_4l:
        errors.append(f"Missing 4-language fields: {missing_4l}")
    if uz_apos_err:
        errors.append(f"Uzbek Latin apostrophe errors: {uz_apos_err}")
    if uz_cyr_err:
        errors.append(f"Cyrillic characters leaked in uz-Latn: {uz_cyr_err}")
    if uzc_lat_leaks:
        errors.append(f"Unexpected Latin words in uz-Cyrl ({len(uzc_lat_leaks)}): {uzc_lat_leaks[:10]}")
    if neg_err:
        errors.append(f"Negation polarity failures: {neg_err}")
    if unverified_pmids_used:
        errors.append(f"Unverified PMIDs used: {sorted(unverified_pmids_used)}")
    if gov_err:
        errors.append(f"Governance tier/status mismatches: {gov_err}")
    if bounds_err:
        errors.append(f"Dosage min > max errors: {bounds_err}")

    # Stats summary
    by_sp = Counter(e["specialty"] for e in exercises)
    by_prefix = Counter("_".join(e["exercise_id"].split("_")[:3]) for e in exercises)
    by_safety = Counter(e["safety_level"] for e in exercises)
    by_gov = Counter((e["governance_tier"], e["approval_status"]) for e in exercises)
    unique_pmids_used = {p for e in exercises for p in e["evidence_pmids"]}

    print("\n=== WAVE 8 STATS ===")
    print("Total exercises:", len(exercises))
    print("By specialty:", dict(by_sp))
    print("By ID prefix:", dict(by_prefix))
    print("By safety_level:", dict(by_safety))
    print("By governance:", {f"{k[0]}/{k[1]}": v for k, v in by_gov.items()})
    print("Unique verified PMIDs cited:", len(unique_pmids_used))
    print("Extra verified guidelines bundled:", len(EXTRA_VERIFIED_GUIDELINES))

    if errors:
        print("\nVALIDATION FAILED WITH ERRORS:")
        for err in errors:
            print("  ERROR:", err)
        return 1

    payload = {
        "wave": "wave8",
        "extra_verified_guidelines": EXTRA_VERIFIED_GUIDELINES,
        "exercises": exercises,
    }
    OUT_JSON.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"\nALL VALIDATION GATES PASSED (0 ERRORS)!")
    print(f"Wrote {OUT_JSON} ({OUT_JSON.stat().st_size:,} bytes)")
    return 0


if __name__ == "__main__":
    raise SystemExit(validate_and_build())
