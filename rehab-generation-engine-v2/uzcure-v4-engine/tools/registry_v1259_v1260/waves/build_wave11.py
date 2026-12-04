"""Build and rigorously validate Wave 11: Cardiac, Vascular, Pulmonary, RMT, ICU/PICS, Long-COVID & Dysphagia Atlas.

Outputs:
  C:\\Users\\Admin\\.gemini\\antigravity\\brain\\a9a2f601-f486-4eda-9c2b-6cf791f1abca\\scratch\\release_v1259\\wave11_cardiac_pulm_icu_dysphagia_deep.json
"""
from __future__ import annotations

import json
import re
import sys
from collections import Counter
from pathlib import Path

REL = Path(r"C:\Users\Admin\.gemini\antigravity\brain\a9a2f601-f486-4eda-9c2b-6cf791f1abca\scratch\release_v1259")
if str(REL) not in sys.path:
    sys.path.insert(0, str(REL))

from wave11_data import cardiac_p1, cardiac_p2, dysphagia_p1, dysphagia_p2, icu_pics, long_covid, pulmonary_p1, pulmonary_p2
from wave11_data.common import (
    EXTRA_VERIFIED_GUIDELINES,
    VALID_37_SPECIALTIES,
    WAVE11_SPECIALTIES,
    _PRESERVE_TOKENS,
    content_words,
    jaccard,
    load_all_verified_pmids,
    load_existing_corpus,
    norm_name,
)

OUT_PATH = REL / "wave11_cardiac_pulm_icu_dysphagia_deep.json"

_UZ_BAD_APOS = re.compile(r"['`’\u2018\u2019]")
_CYR_RE = re.compile(r"[А-Яа-яЁёЎўҚқҒғҲҳ]")
_LAT_WORD_RE = re.compile(r"\b[A-Za-z][A-Za-z0-9-]{2,}\b")
_RU_NEG = re.compile(r"\b(не\w*|нет|ни\w*|без\w*|нельзя|избега\w*|запре[щт]\w*|исключ\w*|прекрат\w*|останов\w*|противопоказ\w*|нестабил\w*|остр\w*)", re.I)
_UZL_NEG = re.compile(r"\b(yoʻq|emas|mumkin\s+emas|taqiqlan\w*|toʻxtat\w*|saqlan\w*|qoch\w*|chekla\w*|beqaror|oʻtkir|qarshi\s+koʻrsatma|qilmang|bajarma\w*|oshirma\w*|yoʻl\s+qoʻyma\w*|qoʻshma\w*)", re.I)
_UZC_NEG = re.compile(r"\b(йўқ|эмас|мумкин\s+эмас|тақиқлан\w*|тўхтат\w*|сақлан\w*|қоч\w*|чекла\w*|беқарор|ўткир|қарши\s+кўрсатма|қилманг|бажарма\w*|оширма\w*|йўл\s+қўйма\w*|қўшма\w*)", re.I)

_ALLOWED_LAT_IN_CYRL = {t.lower() for t in _PRESERVE_TOKENS} | {
    "hr", "bp", "sbp", "dbp", "rom", "rpe", "spo2", "map", "icu", "copd", "imt", "emt",
    "emst", "pep", "opep", "acbt", "fet", "eltgol", "ild", "ipf", "cabg", "pci", "acs",
    "hfref", "hfpef", "pad", "abi", "tavr", "tavi", "savr", "afib", "icd", "crt", "lvad",
    "pese", "pots", "pem", "pics", "ims", "nmes", "niv", "cpap", "bipap", "rass", "sbt",
    "ctar", "joar", "iopi", "semg", "sovt", "lvr", "met", "mets", "mvc", "pimax", "pemax",
    "mip", "mep", "6mwt", "hiit", "mict", "pnf", "vats", "eib", "lsvt", "adl", "adls",
    "dvt", "cvi", "pts", "vo2", "vo2peak", "ues", "bot", "vcd", "ilo", "pah", "htn",
    "who", "icf", "kymitt", "eras", "afo", "slr", "borg", "nustep", "airdyne", "powerbreathe",
    "acapella", "flutter", "aerobika", "coughassist", "sara-plus", "therabite", "orastretch",
    "shaker", "masako", "mendelsohn", "levine", "papworth", "buteyko", "valsalva", "fowler",
    "nordic", "mmhg", "cmh2o", "kpa", "bpm", "min", "sec", "mrc", "iddsi", "vfss", "fees",
    "tmj", "mio", "mpt", "hrv", "rmssd", "hfnc", "peep", "fio2", "rsbi", "vhi", "pmv",
    "erigo", "motomed", "letto", "bissett", "martin", "yoon", "wada", "steele", "kuehn",
    "troche", "sapienza", "spirotiger", "lax-vox", "gerd", "nyha", "fev1", "paco2", "dpi",
    "ohs", "als", "ett", "picc", "crrt", "cip", "ards", "ptsd", "paco2", "knack", "fvc",
    "hipep", "hi-pep", "mctar", "k-series", "vncv", "ccw", "cw", "prn", "pod0-1", "pod1",
    "pod2", "1rm", "max-inflate", "dead-bug", "passy-muir", "in-check", "phagiaflex", "koken",
    "abcdef", "5xsts", "t-piece", "enac", "s-index", "lsvt-loud", "bws", "utr", "hrpeak",
    "hrmax", "hrr", "cm", "mm", "ml", "kg", "rpm", "rad", "ent", "slp", "fes", "nmd",
    "long-covid", "covid", "covid-19",
}

_PREFIX_MAP = {
    "cardiac": "V1259_W11_CARD_",
    "pulmonary": "V1259_W11_PULM_",
    "icu_pics": "V1259_W11_ICU_",
    "long_covid": "V1259_W11_LCVD_",
    "dysphagia": "V1259_W11_DYSP_",
}


def collect_exercises() -> list[dict]:
    return (
        cardiac_p1.get_exercises()
        + cardiac_p2.get_exercises()
        + pulmonary_p1.get_exercises()
        + pulmonary_p2.get_exercises()
        + icu_pics.get_exercises()
        + long_covid.get_exercises()
        + dysphagia_p1.get_exercises()
        + dysphagia_p2.get_exercises()
    )


def validate_wave11(exercises: list[dict]) -> dict:
    errors: list[str] = []
    warnings: list[str] = []

    verified_pmids = load_all_verified_pmids()
    existing_corpus = load_existing_corpus()

    # 1. Exact count & specialty distribution
    spec_counts = Counter(e["specialty"] for e in exercises)
    if len(exercises) != 580:
        errors.append(f"Expected 580 exercises, got {len(exercises)}")

    expected_counts = {
        "cardiac": 180,
        "pulmonary": 160,
        "icu_pics": 90,
        "long_covid": 40,
        "dysphagia": 110,
    }
    for sp, exp_n in expected_counts.items():
        if spec_counts[sp] != exp_n:
            errors.append(f"Specialty {sp} expected {exp_n}, got {spec_counts[sp]}")

    # 2. IDs, prefixes, valid specialties
    seen_ids: set[str] = set()
    batch_by_spec: dict[str, list[tuple[str, str, set[str], str]]] = {}

    exact_dupes_ext: list[str] = []
    jacc_dupes_ext: list[str] = []
    exact_dupes_int: list[str] = []
    jacc_dupes_int: list[str] = []
    missing_4l = 0
    uz_apos_err: list[str] = []
    uz_cyr_err: list[str] = []
    uz_cyrl_eng_leak: list[str] = []
    neg_err = 0
    unverified_pmids: set[str] = set()
    gov_err: list[str] = []
    bounds_err = 0

    for e in exercises:
        eid = e["exercise_id"]
        sp = e["specialty"]
        cn = e["canonical_name"]
        nn = norm_name(cn)
        cw = content_words(cn)

        if eid in seen_ids:
            errors.append(f"Duplicate exercise_id: {eid}")
        seen_ids.add(eid)

        if sp not in VALID_37_SPECIALTIES or sp not in WAVE11_SPECIALTIES:
            errors.append(f"Invalid specialty {sp} on {eid}")
        elif not eid.startswith(_PREFIX_MAP[sp]):
            errors.append(f"Invalid ID prefix on {eid} for specialty {sp}")

        # Dedupe against prod DB & existing wave/authored JSONs
        for ex_nn, ex_cn, ex_cw, src in existing_corpus.get(sp, []):
            if nn == ex_nn:
                exact_dupes_ext.append(f"{eid} '{cn}' == [{src}] '{ex_cn}'")
                break
            sim = jaccard(cw, ex_cw)
            if sim >= 0.65:
                jacc_dupes_ext.append(f"{eid} '{cn}' ~ ({sim:.2f}) [{src}] '{ex_cn}'")

        # Dedupe within Wave 11 itself
        for b_nn, b_cn, b_cw, b_id in batch_by_spec.get(sp, []):
            if nn == b_nn:
                exact_dupes_int.append(f"{eid} '{cn}' == {b_id} '{b_cn}'")
            else:
                sim = jaccard(cw, b_cw)
                if sim >= 0.65:
                    jacc_dupes_int.append(f"{eid} '{cn}' ~ ({sim:.2f}) {b_id} '{b_cn}'")
        batch_by_spec.setdefault(sp, []).append((nn, cn, cw, eid))

        # 4-language completeness & orthography
        dn = e.get("display_name") or {}
        ins = e.get("instructions") or {}
        for k in ("en", "ru", "uz", "uz-Latn", "uz-Cyrl"):
            if not (dn.get(k) or "").strip():
                missing_4l += 1
        for k in ("en", "ru", "uz-Latn", "uz-Cyrl"):
            if not (ins.get(k) or "").strip():
                missing_4l += 1
            for blk_k in ("stop_criteria_4l", "therapeutic_objective_4l", "progression_4l"):
                val = (e.get(blk_k) or {}).get(k)
                if not val or (isinstance(val, list) and not any(str(x).strip() for x in val)):
                    missing_4l += 1

        # Uzbek Latin apostrophe & Cyrillic leak checks
        for fld_name, txt in [
            ("dn.uz", dn.get("uz", "")),
            ("dn.uz-Latn", dn.get("uz-Latn", "")),
            ("ins.uz-Latn", ins.get("uz-Latn", "")),
            ("obj.uz-Latn", (e.get("therapeutic_objective_4l") or {}).get("uz-Latn", "")),
            ("prog.uz-Latn", (e.get("progression_4l") or {}).get("uz-Latn", "")),
            ("stop.uz-Latn", json.dumps((e.get("stop_criteria_4l") or {}).get("uz-Latn", []), ensure_ascii=False)),
        ]:
            if _UZ_BAD_APOS.search(txt):
                uz_apos_err.append(f"{eid}.{fld_name}: {txt[:80]}")
            if _CYR_RE.search(txt):
                uz_cyr_err.append(f"{eid}.{fld_name}: {txt[:80]}")

        # Check Uzbek Cyrillic for stray non-acronym English words
        for fld_name, txt in [
            ("dn.uz-Cyrl", dn.get("uz-Cyrl", "")),
            ("ins.uz-Cyrl", ins.get("uz-Cyrl", "")),
        ]:
            for m in _LAT_WORD_RE.finditer(txt):
                tok = m.group(0).strip("-").lower()
                parts = [p for p in tok.split("-") if p and not p.isdigit()]
                if tok not in _ALLOWED_LAT_IN_CYRL and not all(p in _ALLOWED_LAT_IN_CYRL for p in parts) and not any(tok.startswith(p) for p in ("pod", "ims", "emst", "ctar", "joar", "iopi")):
                    uz_cyrl_eng_leak.append(f"{eid}.{fld_name}: '{m.group(0)}'")

        # Stop criteria negation polarity
        sc = e.get("stop_criteria_4l") or {}
        if not (
            _RU_NEG.search(json.dumps(sc.get("ru", []), ensure_ascii=False))
            and _UZL_NEG.search(json.dumps(sc.get("uz-Latn", []), ensure_ascii=False))
            and _UZC_NEG.search(json.dumps(sc.get("uz-Cyrl", []), ensure_ascii=False))
        ):
            neg_err += 1

        # PMIDs check
        pmids = e.get("evidence_pmids") or []
        if not pmids:
            errors.append(f"{eid} missing evidence_pmids")
        for pm in pmids:
            pms = str(pm).strip()
            if not pms.isdigit() or pms not in verified_pmids:
                unverified_pmids.add(pms)

        # Governance check
        if e.get("safety_level") == "high":
            if e.get("governance_tier") != "REVIEW_REQUIRED" or e.get("approval_status") != "pending_review":
                gov_err.append(f"{eid}: high safety_level must be REVIEW_REQUIRED/pending_review")
        else:
            if e.get("governance_tier") != "AUTO_APPROVED" or e.get("approval_status") != "approved":
                gov_err.append(f"{eid}: non-high safety_level must be AUTO_APPROVED/approved")

        # Dosage bounds
        dr = e.get("dosage_ranges") or {}
        for lo_k, hi_k in (("sets_min", "sets_max"), ("reps_min", "reps_max"), ("duration_min", "duration_max")):
            lo, hi = dr.get(lo_k), dr.get(hi_k)
            if isinstance(lo, (int, float)) and isinstance(hi, (int, float)) and lo > hi:
                bounds_err += 1

    if exact_dupes_ext:
        errors.append(f"External exact duplicates ({len(exact_dupes_ext)}): {exact_dupes_ext[:8]}")
    if jacc_dupes_ext:
        errors.append(f"External Jaccard >=0.65 collisions ({len(jacc_dupes_ext)}): {jacc_dupes_ext[:10]}")
    if exact_dupes_int:
        errors.append(f"Internal exact duplicates ({len(exact_dupes_int)}): {exact_dupes_int[:8]}")
    if jacc_dupes_int:
        errors.append(f"Internal Jaccard >=0.65 collisions ({len(jacc_dupes_int)}): {jacc_dupes_int[:10]}")
    if missing_4l:
        errors.append(f"Missing 4-language fields: {missing_4l}")
    if uz_apos_err:
        errors.append(f"Uzbek Latin apostrophe errors ({len(uz_apos_err)}): {uz_apos_err[:5]}")
    if uz_cyr_err:
        errors.append(f"Cyrillic leaks in uz-Latn ({len(uz_cyr_err)}): {uz_cyr_err[:5]}")
    if uz_cyrl_eng_leak:
        warnings.append(f"Potential Latin tokens in uz-Cyrl ({len(uz_cyrl_eng_leak)}): {sorted(set(uz_cyrl_eng_leak))[:15]}")
    if neg_err:
        errors.append(f"Stop criteria negation polarity errors: {neg_err}")
    if unverified_pmids:
        errors.append(f"Unverified PMIDs ({len(unverified_pmids)}): {sorted(unverified_pmids)}")
    if gov_err:
        errors.append(f"Governance errors ({len(gov_err)}): {gov_err[:5]}")
    if bounds_err:
        errors.append(f"Dosage range min>max errors: {bounds_err}")

    high_risk = sum(1 for e in exercises if e["safety_level"] == "high")
    mod_risk = sum(1 for e in exercises if e["safety_level"] == "moderate")
    low_risk = sum(1 for e in exercises if e["safety_level"] == "low")
    unique_pmids_used = sorted({p for e in exercises for p in e["evidence_pmids"]})

    return {
        "ok": len(errors) == 0,
        "errors": errors,
        "warnings": warnings,
        "stats": {
            "total_exercises": len(exercises),
            "by_specialty": dict(spec_counts),
            "safety_levels": {"low": low_risk, "moderate": mod_risk, "high": high_risk},
            "governance": {
                "AUTO_APPROVED_approved": sum(1 for e in exercises if e["governance_tier"] == "AUTO_APPROVED" and e["approval_status"] == "approved"),
                "REVIEW_REQUIRED_pending_review": sum(1 for e in exercises if e["governance_tier"] == "REVIEW_REQUIRED" and e["approval_status"] == "pending_review"),
            },
            "extra_verified_guidelines_count": len(EXTRA_VERIFIED_GUIDELINES),
            "unique_verified_pmids_used": len(unique_pmids_used),
            "exact_dupes_ext": len(exact_dupes_ext),
            "jacc_dupes_ext": len(jacc_dupes_ext),
            "exact_dupes_int": len(exact_dupes_int),
            "jacc_dupes_int": len(jacc_dupes_int),
            "missing_4l": missing_4l,
            "uz_apos_errors": len(uz_apos_err),
            "uz_cyr_leaks": len(uz_cyr_err),
            "unverified_pmids": len(unverified_pmids),
        },
    }


def main() -> int:
    exercises = collect_exercises()
    report = validate_wave11(exercises)

    payload = {
        "wave": "wave11",
        "extra_verified_guidelines": EXTRA_VERIFIED_GUIDELINES,
        "exercises": exercises,
    }
    with open(OUT_PATH, "w", encoding="utf-8") as f:
        json.dump(payload, f, indent=2, ensure_ascii=False)

    print(json.dumps(report, indent=2, ensure_ascii=False))
    print(f"\nWrote {len(exercises)} exercises to {OUT_PATH} ({OUT_PATH.stat().st_size:,} bytes)")
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
