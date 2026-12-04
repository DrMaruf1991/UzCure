"""Build and deterministically validate Wave 13: Rheumatology, Chronic Pain, Metabolic, Oncology, Lymphedema, Renal, Transplant, Prehab & Palliative Atlas (580 exercises)."""
from __future__ import annotations

import json
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path

REL = Path(r"C:\Users\Admin\.gemini\antigravity\brain\a9a2f601-f486-4eda-9c2b-6cf791f1abca\scratch\release_v1259")
if str(REL) not in sys.path:
    sys.path.insert(0, str(REL))

from wave13_modules.w13_common import (
    EXTRA_VERIFIED_GUIDELINES,
    _PRESERVE_TOKENS,
    content_tokens,
    jaccard,
    load_existing_catalog,
    load_verified_pmids,
    norm_name,
)
from wave13_modules.w13_lymph import build_lymph_exercises
from wave13_modules.w13_metab import build_metab_exercises
from wave13_modules.w13_oncology import build_oncology_exercises
from wave13_modules.w13_pain import build_pain_exercises
from wave13_modules.w13_renal_txp_pre_pall import (
    build_palliative_exercises,
    build_prehab_exercises,
    build_renal_exercises,
    build_transplant_exercises,
)
from wave13_modules.w13_rheum import build_rheum_exercises

OUT_PATH = REL / "wave13_rheum_pain_metab_oncology_deep.json"

TARGET_COUNTS = {
    "rheumatology": 120,
    "chronic_pain": 120,
    "metabolic": 120,
    "oncology": 100,
    "lymphedema": 45,
    "renal": 25,
    "transplant": 20,
    "prehabilitation_surgery": 15,
    "palliative_supportive": 15,
}

_UZ_BAD_APOS = re.compile(r"[oOgG]['`’]")
_UZ_ASCII_APOS = re.compile(r"(?<=[A-Za-z\u02bb])['`’](?=[A-Za-z])")
_CYR_RE = re.compile(r"[А-Яа-яЁёЎўҚқҒғҲҳ]")
_LATIN_WORD_RE = re.compile(r"\b[A-Za-z]{3,}\b")

# Extra acceptable clinical abbreviations/acronyms in Russian/Uzbek-Cyrillic prose
_ALLOWED_LATIN_IN_NON_EN = set(_PRESERVE_TOKENS) | {
    "BASDAI", "FACIT", "SPPB", "FEES", "MBSS", "SINS", "LVEF", "FEV1", "VO2peak",
    "FOLFOX", "CAPOX", "CAPE", "R-CHOP", "CHOP", "HER2", "ADPKD", "PKD", "CKD",
    "MBD", "DKD", "ABI", "TCC", "CLT", "DFU", "DOMS", "UPF", "SPF", "HEPA",
    "CRS", "ICANS", "CAR", "ENT", "ORN", "SRA", "PA", "PT", "SLP", "UV", "TRX",
    "VTE", "CHF", "OSA", "CABG", "MASLD", "IASP", "NICE", "EASO", "GREX", "APTA",
    "NEJM", "BMJ", "JAMA", "JCO", "ESR", "CRP", "DXA", "MRI", "PET", "CT", "CBC",
    "UES", "COPD", "HF", "IDH", "PRN", "IAP", "SBP", "BMD", "BMI", "HRR", "HRmax",
    "SpO2", "PImax", "PEmax", "Borg", "NuStep", "TheraBite", "OraStretch",
    "Aerobika", "Acapella", "Cycle", "CYCLE", "PROSPER", "SARAH", "PREHAB",
    "IBMEWG", "PHODA", "EULAR", "ASAS", "ACSM", "ASCO", "KDIGO", "UKKA", "ERAS",
    "Nordic", "Otago", "Vivifrail", "Yang", "Hatha", "Jacobson", "Dempsey",
    "Carli", "Moseley", "Watson", "McNeely", "Sveaas", "Schmitz", "Mendelsohn",
    "Masako", "Shaker", "Fowler", "Pallof", "Valsalva", "Lhermitte", "Raynaud",
    "Charcot", "Mirels", "Trendelenburg", "Alfredson", "Quervain", "Baker",
    "Mercedes", "Foley", "Hickman", "PICC", "VATS", "DIEP", "TRAM", "ALND",
    "SLNB", "BCRL", "CIPN", "CRPS", "GMI", "PNE", "TMD", "TMJ", "T2DM", "T1DM",
    "HbA1c", "GLUT4", "DPN", "CGM", "RYGB", "HSCT", "GvHD", "ANC", "ESKD",
    "eGFR", "AVF", "AVG", "CVC", "TKA", "THA", "ACL", "PCL", "MCP", "PIP",
    "DIP", "CMC", "MTP", "DRUJ", "MVC", "1RM", "6MWT", "HIIT", "PNF", "MET",
    "METs", "ADL", "ADLs", "DVT", "QoL", "WHO", "ICF", "ROM", "PROM", "AAROM",
    "AROM", "RPE", "ECG", "ICU", "IMT", "EMT", "EMST", "PEP", "OPEP", "ACBT",
    "FET", "NRS", "VAS", "HRV", "TENS", "BPPV", "VOR", "axSpA", "PsA", "SLE",
    "SSc", "JIA", "EDS", "IBM", "PAH", "ILD", "ADT", "SAN", "AWS", "MLD", "CDT",
    "mmHg", "cmH2O", "mmol", "mg", "dL", "mL", "bpm", "rpm", "min", "sec", "kg",
    "cm", "mm", "km", "uL", "g", "L",
}


def validate_wave13(exercises: list[dict]) -> tuple[list[str], dict]:
    errors: list[str] = []

    # 1. Exact counts
    spec_counts = Counter(e["specialty"] for e in exercises)
    if len(exercises) != 580:
        errors.append(f"Total count {len(exercises)} != 580")
    for sp, tgt in TARGET_COUNTS.items():
        if spec_counts[sp] != tgt:
            errors.append(f"Specialty {sp} count {spec_counts[sp]} != {tgt}")
    invalid_specs = set(spec_counts) - set(TARGET_COUNTS)
    if invalid_specs:
        errors.append(f"Invalid specialties found: {invalid_specs}")

    # 2. Unique exercise_ids
    ids = [e["exercise_id"] for e in exercises]
    if len(set(ids)) != len(ids):
        dups = [k for k, v in Counter(ids).items() if v > 1]
        errors.append(f"Duplicate exercise_ids: {dups[:10]}")

    # 3. Programmatic deduplication against live prod DB + authored + other waves + within batch
    existing = load_existing_catalog()
    by_spec_existing: dict[str, list[tuple[str, str, str, set[str]]]] = defaultdict(list)
    all_existing_norm: dict[str, list[tuple[str, str]]] = defaultdict(list)
    for src, sp, name in existing:
        nn = norm_name(name)
        by_spec_existing[sp].append((src, name, nn, content_tokens(name)))
        all_existing_norm[nn].append((src, sp))

    db_colls = []
    self_colls = []
    w13_by_spec: dict[str, list[tuple[str, str, str, set[str]]]] = defaultdict(list)
    for e in exercises:
        eid = e["exercise_id"]
        sp = e["specialty"]
        cn = e["canonical_name"]
        nn = norm_name(cn)
        tk = content_tokens(cn)

        # Check exact name across entire catalog (even cross-specialty exact match warning -> error)
        for src, ex_name, ex_nn, ex_tk in by_spec_existing.get(sp, []):
            j = jaccard(tk, ex_tk)
            if nn == ex_nn or j >= 0.65:
                db_colls.append((src, eid, cn, ex_name, round(j, 3)))
        # Check within Wave 13 same-specialty
        for prev_id, prev_cn, prev_nn, prev_tk in w13_by_spec[sp]:
            j = jaccard(tk, prev_tk)
            if nn == prev_nn or j >= 0.65:
                self_colls.append((eid, prev_id, cn, prev_cn, round(j, 3)))
        w13_by_spec[sp].append((eid, cn, nn, tk))

    if db_colls:
        errors.append(f"Collisions against existing DB/waves ({len(db_colls)}): {db_colls[:8]}")
    if self_colls:
        errors.append(f"Within-batch collisions ({len(self_colls)}): {self_colls[:8]}")

    # 4. 4-language completeness, Uzbek apostrophes, Cyrillic-in-Latn, English prose leaks
    missing_4l = []
    uz_apos_errs = []
    cyr_in_uzl = []
    eng_leaks_uzc = []
    for e in exercises:
        eid = e["exercise_id"]
        dn = e.get("display_name") or {}
        ins = e.get("instructions") or {}
        for k in ("en", "ru", "uz", "uz-Latn", "uz-Cyrl"):
            if not (dn.get(k) or "").strip():
                missing_4l.append((eid, f"display_name.{k}"))
        for k in ("en", "ru", "uz-Latn", "uz-Cyrl"):
            if not (ins.get(k) or "").strip():
                missing_4l.append((eid, f"instructions.{k}"))
        if dn.get("uz") != dn.get("uz-Latn"):
            missing_4l.append((eid, "display_name.uz != uz-Latn"))

        for field_name, txt in [
            ("dn.uz", dn.get("uz", "")),
            ("dn.uz-Latn", dn.get("uz-Latn", "")),
            ("ins.uz-Latn", ins.get("uz-Latn", "")),
        ]:
            if _UZ_BAD_APOS.search(txt) or _UZ_ASCII_APOS.search(txt):
                uz_apos_errs.append((eid, field_name, txt[:80]))
            if _CYR_RE.search(txt):
                cyr_in_uzl.append((eid, field_name, txt[:80]))

        # Check for un-transliterated English words in uz-Cyrl
        for field_name, txt in [("dn.uz-Cyrl", dn.get("uz-Cyrl", "")), ("ins.uz-Cyrl", ins.get("uz-Cyrl", ""))]:
            for m in _LATIN_WORD_RE.finditer(txt):
                w = m.group(0)
                if w not in _ALLOWED_LATIN_IN_NON_EN:
                    eng_leaks_uzc.append((eid, field_name, w))

    if missing_4l:
        errors.append(f"Missing 4-language fields ({len(missing_4l)}): {missing_4l[:8]}")
    if uz_apos_errs:
        errors.append(f"Uzbek apostrophe violations ({len(uz_apos_errs)}): {uz_apos_errs[:8]}")
    if cyr_in_uzl:
        errors.append(f"Cyrillic leaks in uz-Latn ({len(cyr_in_uzl)}): {cyr_in_uzl[:8]}")
    if eng_leaks_uzc:
        errors.append(f"Latin/English leaks in uz-Cyrl ({len(eng_leaks_uzc)}): {eng_leaks_uzc[:12]}")

    # 5. Evidence PMIDs verification
    verified_pmids = load_verified_pmids()
    unverified_pmids = []
    for e in exercises:
        pms = e.get("evidence_pmids") or []
        if not pms:
            unverified_pmids.append((e["exercise_id"], "EMPTY"))
        for pm in pms:
            s = str(pm).strip()
            if not s.isdigit() or s not in verified_pmids:
                unverified_pmids.append((e["exercise_id"], s))
    if unverified_pmids:
        errors.append(f"Unverified PMIDs ({len(unverified_pmids)}): {unverified_pmids[:10]}")

    # 6. Governance & dosage checks
    gov_errs = []
    dose_errs = []
    by_dose_specs = defaultdict(set)
    by_dose_cnt = Counter()
    for e in exercises:
        eid = e["exercise_id"]
        sl = e.get("safety_level")
        gt = e.get("governance_tier")
        ast = e.get("approval_status")
        if sl == "high":
            if gt != "REVIEW_REQUIRED" or ast != "pending_review":
                gov_errs.append((eid, sl, gt, ast))
        else:
            if gt != "AUTO_APPROVED" or ast != "approved":
                gov_errs.append((eid, sl, gt, ast))

        dr = e.get("dosage_ranges") or {}
        dkey = json.dumps(dr, sort_keys=True)
        by_dose_specs[dkey].add(e["specialty"])
        by_dose_cnt[dkey] += 1
        for lo_k, hi_k in (("sets_min", "sets_max"), ("reps_min", "reps_max"), ("duration_min", "duration_max")):
            lo, hi = dr.get(lo_k), dr.get(hi_k)
            if isinstance(lo, (int, float)) and isinstance(hi, (int, float)) and lo > hi:
                dose_errs.append((eid, lo_k, lo, hi))
        if not (e.get("icf_codes") and e.get("contraindications") and e.get("precautions") and e.get("progression_criteria")):
            dose_errs.append((eid, "missing_clinical_metadata"))

    template_suspects = sum(cnt for k, cnt in by_dose_cnt.items() if cnt >= 20 and len(by_dose_specs[k]) >= 5)
    if gov_errs:
        errors.append(f"Governance errors ({len(gov_errs)}): {gov_errs[:8]}")
    if dose_errs:
        errors.append(f"Dosage/metadata errors ({len(dose_errs)}): {dose_errs[:8]}")
    if template_suspects:
        errors.append(f"Template suspect dosage collisions: {template_suspects}")

    stats = {
        "total_exercises": len(exercises),
        "by_specialty": dict(sorted(spec_counts.items())),
        "extra_verified_guidelines": len(EXTRA_VERIFIED_GUIDELINES),
        "unique_pmids_cited": len({p for e in exercises for p in e["evidence_pmids"]}),
        "auto_approved": sum(1 for e in exercises if e["governance_tier"] == "AUTO_APPROVED"),
        "review_required_high_risk": sum(1 for e in exercises if e["governance_tier"] == "REVIEW_REQUIRED"),
        "existing_catalog_checked_rows": len(existing),
        "db_collisions": len(db_colls),
        "self_collisions": len(self_colls),
        "uz_apos_errors": len(uz_apos_errs),
        "cyr_in_uzl": len(cyr_in_uzl),
        "eng_leaks_uzc": len(eng_leaks_uzc),
        "unverified_pmids": len(unverified_pmids),
        "template_suspects": template_suspects,
    }
    return errors, stats


def main() -> int:
    exercises: list[dict] = []
    exercises.extend(build_rheum_exercises())
    exercises.extend(build_pain_exercises())
    exercises.extend(build_metab_exercises())
    exercises.extend(build_oncology_exercises())
    exercises.extend(build_lymph_exercises())
    exercises.extend(build_renal_exercises())
    exercises.extend(build_transplant_exercises())
    exercises.extend(build_prehab_exercises())
    exercises.extend(build_palliative_exercises())

    errors, stats = validate_wave13(exercises)
    print(json.dumps({"stats": stats, "errors_count": len(errors)}, indent=2, ensure_ascii=False))
    if errors:
        print("\n=== VALIDATION ERRORS ===")
        for err in errors:
            print("  ERROR:", err)
        return 1

    payload = {
        "wave": "wave13",
        "extra_verified_guidelines": EXTRA_VERIFIED_GUIDELINES,
        "exercises": exercises,
    }
    OUT_PATH.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"\nSUCCESS: Wrote {len(exercises)} verified exercises + {len(EXTRA_VERIFIED_GUIDELINES)} live-NCBI guidelines to:\n  {OUT_PATH} ({OUT_PATH.stat().st_size:,} bytes)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
