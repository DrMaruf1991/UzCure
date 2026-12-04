"""Build & Deterministically Validate UzCure Wave 7 Clinical Exercise Catalog (520 distinct 4-language exercises).

Outputs:
  C:\\Users\\Admin\\.gemini\\antigravity\\brain\\a9a2f601-f486-4eda-9c2b-6cf791f1abca\\scratch\\release_v1259\\wave7_cardiopulm_sports_peds_pelvic_deep.json
Format:
  {"wave": "wave7", "extra_verified_guidelines": [...], "exercises": [...]}
"""
from __future__ import annotations

import glob
import gzip
import json
import os
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path

REL = Path(r"C:\Users\Admin\.gemini\antigravity\brain\a9a2f601-f486-4eda-9c2b-6cf791f1abca\scratch\release_v1259")
BASE = Path(r"C:\Users\Admin\.gemini\antigravity\brain\a9a2f601-f486-4eda-9c2b-6cf791f1abca\scratch")
DB_PATH = BASE / "live_prod_baseline" / "db" / "prod_exercise_library.jsonl.gz"
OUT_PATH = REL / "wave7_cardiopulm_sports_peds_pelvic_deep.json"

sys.path.insert(0, str(REL / "wave7_modules"))

from builder_core import ACRO_KEEP
from guidelines_w7 import EXTRA_VERIFIED_GUIDELINES
from mod_cardiac import build_cardiac_exercises
from mod_pulmonary import build_pulmonary_exercises
from mod_pediatric_a import build_pediatric_a_exercises
from mod_pediatric_b import build_pediatric_b_exercises
from mod_sports_a import build_sports_a_exercises
from mod_sports_b import build_sports_b_exercises
from mod_pelvic import build_pelvic_exercises
from mod_ot_sensory import build_ot_sensory_exercises

TARGET_TOTAL = 520

STOPWORDS = {
    "a", "an", "and", "the", "of", "for", "with", "in", "on", "to", "at", "by", "or",
    "from", "into", "over", "under", "through", "no", "non", "without", "post", "pre",
    "exercise", "training", "drill", "program", "protocol", "practice", "progression",
    "control", "rehab", "rehabilitation", "conditioning", "therapy",
}

ALLOWED_WAVE7_SPECIALTIES = {
    "cardiac", "pulmonary", "pediatric", "sports",
    "womens_health", "pelvic_health_male",
    "occupational", "vocational_community",
    "low_vision", "hearing_auditory", "mental_psychosocial",
}

BAD_UZ_APOS = re.compile(r"['`’]")
CYR_RE = re.compile(r"[А-Яа-яЁёЎўҚқҒғҲҳ]")
LATIN_WORD_RE = re.compile(r"[A-Za-z][A-Za-z0-9\-]*")

# Whitelisted medical/proper tokens allowed inside uz-Cyrl and ru
ACRO_WHITELIST = set(ACRO_KEEP) | {
    "ROM", "RPE", "SpO2", "ETCO2", "BP", "SBP", "DBP", "HR", "HRR", "HRmax", "HRt", "ECG",
    "ICU", "COPD", "IMT", "EMT", "PEP", "OPEP", "ACBT", "FET", "ELTGOL", "HFCWO", "TAVR",
    "TAVI", "SAVR", "ACHD", "rTOF", "ccTGA", "ASD", "VSD", "PAH", "CTEPH", "PEA", "BPA",
    "WHO", "FC", "CVI", "DVT", "PTS", "PE", "POTS", "MSS", "TOS", "nTOS", "vTOS", "aTOS",
    "VATS", "ERAS", "CF", "VCD", "ILO", "EILO", "SOVT", "NMD", "LVR", "MAC", "MI-E", "MIC",
    "NIV", "PAP", "CPAP", "BiPAP", "OHS", "DMD", "BMD", "SBA", "KAFO", "AFO", "HKAFO", "RGO",
    "AMC", "OBPI", "OI", "HSCT", "iPOEG", "VIPN", "VOR", "BESS", "RTL", "RTP", "EDS", "hEDS",
    "HSD", "OSD", "SLJ", "RDL", "TRX", "DWR", "ACL", "TKA", "THA", "BPPV", "ICF", "GMFCS",
    "IC", "BPS", "IC/BPS", "OASIS", "PFM", "PFMT", "EAS", "TURP", "MAPS", "IIEF", "ED",
    "eNOS", "NO", "AOTA", "RSI", "ADL", "ADLs", "UFOV", "PRL", "AMD", "CI", "SNR", "HRV",
    "HRVB", "RSA", "DBT", "TIPP", "CDRS", "O&M", "O", "M", "EMG", "MIP", "FVC", "VO2",
    "VO2max", "VO2peak", "1RM", "10", "RM", "CBC", "ANC", "SUI", "OAB", "IAP", "GIRD",
    "SICK", "PNF", "QL", "TFL", "ITB", "MCP", "IP", "MTSS", "MWM", "NIOSH", "RTW", "TMJ",
    "MPCETT", "CIMT", "GVHD", "BMD", "BW", "C", "W", "dB", "SPL", "Hz", "kg", "g", "cm",
    "mm", "m", "m/s", "L", "mL", "min", "sec", "s", "ms", "rpm", "bpm", "mmHg", "cmH2O",
    "km/h", "pt", "Borg", "Levine", "Mereles", "Dorey", "Buffalo", "Amsterdam", "Copenhagen",
    "Pallof", "McGill", "Thomas", "Fowler", "Schroth", "Erb-Duchenne", "Klumpke",
    "Osgood-Schlatter", "Sever", "Paget-Schroetter", "Fontan", "Eisenmenger", "MitraClip",
    "FitzGerald", "Lehrer", "Flutter", "Acapella", "Aerobika", "Kegel", "Renegade", "Row",
    "Hollow-Body", "Bottoms-Up", "Robbery", "Rathleff", "Mulligan", "Dakins", "Bodyblade",
    "CoughAssist", "Ponseti", "Lofstrand", "Malasana", "Supta", "Baddha", "Konasana",
    "Mustard", "Senning", "Trendelenburg", "Bristol-4", "Knack", "The", "Anal", "SB",
    "PaCO2", "SpO", "II-III", "III-IV", "I/IV", "C8-T1", "L3-L4", "L4-L5", "L5-S1", "L4-S1", "S2-S4",
    "Bluetooth", "GPS", "PE", "D", "K", "S", "F", "Y", "T", "Y-T", "N", "U", "L", "O",
    "1-2", "2-3", "3-4", "4-5", "0-10", "3D", "360", "20-20-20", "5-4-3-2-1", "4-4-4-4",
    "1:12", "1:2", "90/90", "30/15", "30s/30s", "15s/45s", "4x4", "3x5", "20k", "30k", "50k",
    "10k", "80%", "90%", "100%",
}


def norm_name(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", (s or "").lower()).strip()


def content_words(s: str) -> set[str]:
    toks = re.findall(r"[a-z0-9]+", (s or "").lower())
    return {t for t in toks if len(t) >= 2 and t not in STOPWORDS}


def jaccard(a: set[str], b: set[str]) -> float:
    if not a or not b:
        return 0.0
    return len(a & b) / len(a | b)


def load_verified_base_pmids() -> set[str]:
    pmids = set()
    for fn in ("verified_evidence_part1_neuro_cardiopulm.json", "verified_evidence_part2_msk_specialties.json"):
        doc = json.loads((BASE / fn).read_text(encoding="utf-8"))
        for dom in doc.get("domains") or []:
            for g in dom.get("guidelines") or []:
                pmids.add(str(g["pmid"]).strip())
    return pmids


def load_existing_catalog() -> tuple[set[str], set[str], dict[str, list[tuple[str, str, set[str]]]]]:
    """Load all 2,461 live DB rows + all prior wave/input JSONs for deduplication."""
    valid_db_specs = set()
    existing_ids = set()
    by_spec: dict[str, list[tuple[str, str, set[str]]]] = defaultdict(list)

    with gzip.open(DB_PATH, "rt", encoding="utf-8") as f:
        for line in f:
            r = json.loads(line)
            sp = (r.get("specialty") or "").strip().lower()
            valid_db_specs.add(sp)
            eid = (r.get("exercise_id") or "").strip().upper()
            cn = r.get("canonical_name") or ""
            existing_ids.add(eid)
            by_spec[sp].append((f"DB:{eid}", norm_name(cn), content_words(cn)))

    # Also load any prior wave*.json (not wave7), authored_new_exercises_*.json, new_ex_input_*.json
    prior_files = []
    for pat in ("wave*.json", "authored_new_exercises_*.json", "new_ex_input_*.json"):
        for fp in sorted(REL.glob(pat)):
            if fp.name.startswith("wave7") or "extra_pmids" in fp.name:
                continue
            prior_files.append(fp)

    for fp in prior_files:
        doc = json.loads(fp.read_text(encoding="utf-8"))
        items = doc if isinstance(doc, list) else (doc.get("exercises") or [])
        for it in items:
            if not isinstance(it, dict):
                continue
            sp = (it.get("specialty") or "").strip().lower()
            eid = str(it.get("exercise_id") or it.get("proposed_id") or "").strip().upper()
            cn = it.get("canonical_name") or ""
            if eid:
                existing_ids.add(eid)
            if sp and cn:
                by_spec[sp].append((f"{fp.name}:{eid}", norm_name(cn), content_words(cn)))

    return valid_db_specs, existing_ids, by_spec


def main() -> int:
    exercises = (
        build_cardiac_exercises()
        + build_pulmonary_exercises()
        + build_pediatric_a_exercises()
        + build_pediatric_b_exercises()
        + build_sports_a_exercises()
        + build_sports_b_exercises()
        + build_pelvic_exercises()
        + build_ot_sensory_exercises()
    )

    valid_db_specs, existing_ids, existing_by_spec = load_existing_catalog()
    base_pmids = load_verified_base_pmids()
    extra_pmids = {str(g["pmid"]).strip() for g in EXTRA_VERIFIED_GUIDELINES}
    all_verified_pmids = base_pmids | extra_pmids

    errors: list[str] = []

    # 1. Exact count check
    if len(exercises) != TARGET_TOTAL:
        errors.append(f"Expected {TARGET_TOTAL} exercises, got {len(exercises)}")

    # 2. Deduplication (IDs, exact normalized names, and Jaccard >= 0.65 against DB/prior AND intra-batch)
    seen_ids: set[str] = set()
    w7_by_spec: dict[str, list[tuple[str, str, set[str]]]] = defaultdict(list)

    for ex in exercises:
        eid = ex["exercise_id"]
        sp = ex["specialty"]
        cn = ex["canonical_name"]
        nn = norm_name(cn)
        cw = content_words(cn)

        if sp not in valid_db_specs or sp not in ALLOWED_WAVE7_SPECIALTIES:
            errors.append(f"Invalid specialty {sp!r} on {eid}")

        if eid in existing_ids:
            errors.append(f"ID collision with DB/prior: {eid}")
        if eid in seen_ids:
            errors.append(f"Duplicate ID inside Wave 7: {eid}")
        seen_ids.add(eid)

        # Against DB + prior waves
        for ref_id, ref_nn, ref_cw in existing_by_spec.get(sp, []):
            if nn == ref_nn:
                errors.append(f"Exact canonical_name duplicate vs {ref_id}: {eid} ({cn})")
            else:
                j = jaccard(cw, ref_cw)
                if j >= 0.65:
                    errors.append(f"Jaccard {j:.2f} >= 0.65 vs {ref_id}: {eid} ({cn}) <-> ({ref_nn})")

        # Against earlier exercises in Wave 7 (same specialty)
        for ref_id, ref_nn, ref_cw in w7_by_spec.get(sp, []):
            if nn == ref_nn:
                errors.append(f"Exact canonical_name duplicate inside Wave 7: {eid} vs {ref_id} ({cn})")
            else:
                j = jaccard(cw, ref_cw)
                if j >= 0.65:
                    errors.append(f"Intra-Wave7 Jaccard {j:.2f} >= 0.65: {eid} ({cn}) <-> {ref_id} ({ref_nn})")

        w7_by_spec[sp].append((eid, nn, cw))

        # 3. Evidence PMID gate
        pmids = ex.get("evidence_pmids") or []
        if not pmids:
            errors.append(f"Missing evidence_pmids on {eid}")
        for p in pmids:
            ps = str(p).strip()
            if not ps.isdigit() or ps not in all_verified_pmids:
                errors.append(f"Unverified PMID {ps!r} on {eid}")

        # 4. 4-language completeness & script purity
        dn = ex.get("display_name") or {}
        ins = ex.get("instructions") or {}
        for k in ("en", "ru", "uz", "uz-Latn", "uz-Cyrl"):
            if not (dn.get(k) or "").strip():
                errors.append(f"Missing display_name[{k}] on {eid}")
        for k in ("en", "ru", "uz-Latn", "uz-Cyrl"):
            if not (ins.get(k) or "").strip():
                errors.append(f"Missing instructions[{k}] on {eid}")

        # Never English copied into ru/uz-Latn/uz-Cyrl
        for k in ("ru", "uz-Latn", "uz-Cyrl"):
            if dn.get(k) == dn.get("en"):
                errors.append(f"display_name[{k}] identical to English on {eid}")
            if ins.get(k) == ins.get("en"):
                errors.append(f"instructions[{k}] identical to English on {eid}")

        # Uzbek Latin strict orthography (zero ASCII apostrophes, zero Cyrillic)
        for field_name, txt in [("dn.uz", dn.get("uz", "")), ("dn.uz-Latn", dn.get("uz-Latn", "")), ("ins.uz-Latn", ins.get("uz-Latn", ""))]:
            if BAD_UZ_APOS.search(txt):
                errors.append(f"Bad Uzbek apostrophe in {field_name} on {eid}: {txt[:80]}")
            if CYR_RE.search(txt):
                errors.append(f"Cyrillic leak in {field_name} on {eid}: {txt[:80]}")

        # Uzbek Cyrillic: zero stray English prose words outside clinical acronyms
        for field_name, txt in [("dn.uz-Cyrl", dn.get("uz-Cyrl", "")), ("ins.uz-Cyrl", ins.get("uz-Cyrl", ""))]:
            for m in LATIN_WORD_RE.finditer(txt):
                tok = m.group(0)
                if tok not in ACRO_WHITELIST and not tok.isdigit():
                    # Check slash-separated tokens
                    if "/" in tok and all(part in ACRO_WHITELIST or part.isdigit() for part in tok.split("/")):
                        continue
                    errors.append(f"Non-whitelisted Latin token {tok!r} in {field_name} on {eid}")

        # 5. Governance & FITT-VP bounds
        sl = ex.get("safety_level")
        if sl == "high":
            if ex.get("governance_tier") != "REVIEW_REQUIRED" or ex.get("approval_status") != "pending_review":
                errors.append(f"High-risk governance violation on {eid}")
        else:
            if ex.get("governance_tier") != "AUTO_APPROVED" or ex.get("approval_status") != "approved":
                errors.append(f"Standard governance violation on {eid}")

        dr = ex.get("dosage_ranges") or {}
        for lo_k, hi_k in (("sets_min", "sets_max"), ("reps_min", "reps_max"), ("duration_min", "duration_max"), ("rpe_min", "rpe_max")):
            lo, hi = dr.get(lo_k), dr.get(hi_k)
            if lo is not None and hi is not None and lo > hi:
                errors.append(f"Invalid dosage bounds {lo_k}={lo} > {hi_k}={hi} on {eid}")

    if errors:
        print(f"VALIDATION FAILED ({len(errors)} errors):")
        for e in errors[:50]:
            print("  -", e)
        return 1

    payload = {
        "wave": "wave7",
        "extra_verified_guidelines": EXTRA_VERIFIED_GUIDELINES,
        "exercises": exercises,
    }
    OUT_PATH.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")

    spec_counts = Counter(ex["specialty"] for ex in exercises)
    gov_counts = Counter((ex["safety_level"], ex["governance_tier"], ex["approval_status"]) for ex in exercises)
    used_pmids = {p for ex in exercises for p in ex["evidence_pmids"]}

    print("=" * 70)
    print(f"WAVE 7 BUILD & VALIDATION PASSED 100% -> {OUT_PATH}")
    print(f"Total exercises: {len(exercises)}")
    print(f"Extra live-NCBI-verified guidelines: {len(EXTRA_VERIFIED_GUIDELINES)}")
    print(f"Distinct verified PMIDs cited across Wave 7: {len(used_pmids)}")
    print("Specialty breakdown:")
    for sp, cnt in sorted(spec_counts.items()):
        print(f"  - {sp}: {cnt}")
    print("Governance breakdown:")
    for k, cnt in sorted(gov_counts.items()):
        print(f"  - safety={k[0]}, tier={k[1]}, status={k[2]}: {cnt}")
    print(f"Output file size: {OUT_PATH.stat().st_size:,} bytes")
    print("=" * 70)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
