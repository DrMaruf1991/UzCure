"""Build and rigorously validate Wave 4 of the UzCure Clinical Exercise Catalog:
Geriatric & Fall Prevention (150), Pediatric (110), Neonatal/Infant (40),
Rheumatology (80), Chronic Pain (80), Metabolic/Diabetes/Obesity/Bariatric (80) = 540 exercises.

Outputs:
  wave4_geriatric_peds_rheum_pain_metab.json
"""
from __future__ import annotations

import gzip
import json
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

from wave4_data import (
    EXTRA_VERIFIED_GUIDELINES,
    build_chronic_pain_exercises,
    build_geriatric_exercises,
    build_metabolic_exercises,
    build_neonatal_exercises,
    build_pediatric_exercises,
    build_rheumatology_exercises,
)

BASE = Path(r"C:\Users\Admin\.gemini\antigravity\brain\a9a2f601-f486-4eda-9c2b-6cf791f1abca\scratch")
REL = BASE / "release_v1259"
DB_PATH = BASE / "live_prod_baseline" / "db" / "prod_exercise_library.jsonl.gz"
OUT_PATH = REL / "wave4_geriatric_peds_rheum_pain_metab.json"

TARGET_COUNTS = {
    "geriatric": 150,
    "pediatric": 110,
    "neonatal_infant": 40,
    "rheumatology": 80,
    "chronic_pain": 80,
    "metabolic": 80,
}

STOPWORDS = {
    "a", "an", "and", "at", "by", "for", "from", "in", "into", "of", "on",
    "or", "over", "per", "the", "to", "under", "up", "via", "with", "without",
}

ALLOWED_LATIN_IN_CYRL = {
    "ROM", "RPE", "SpO2", "BP", "HR", "HRmax", "HRR", "ECG", "ICU", "COPD", "IMT", "EMT",
    "ACL", "TKA", "THA", "BPPV", "VOR", "WHO", "ICF", "GMFCS", "Borg", "mmHg", "cmH2O",
    "VAS", "BMI", "SPPB", "CO-OP", "HABIT", "HABIT-ILE", "PSSE", "RAB", "GMI", "CRPS",
    "JIA", "SLE", "SSc", "DPN", "T2D", "axSpA", "HIIT", "1RM", "MCP", "PIP", "DIP", "TMJ",
    "ADL", "LIFTMOR", "NICU", "CMT", "OSD", "EULAR", "SOSORT", "NICE", "ADA", "ACSM", "EASO",
    "ESPEN", "APTA", "ACR", "ASAS", "SEMLS", "AFO", "SABA", "PEF", "SRA", "SCALE", "ATNR",
    "GLUT4", "AGE", "OSA", "CAN", "DVT", "PE", "ILD", "PAH", "BASMI", "DAS28", "PNE",
    "DOMS", "HRV", "TMD", "LBP", "RA", "PsA", "AS", "CP", "DCD", "ESPA", "NG193", "CMC",
    "SCM", "SPF", "UV", "IVH", "VO2max", "RM", "mCIMT", "CIMT", "PMR", "PHODA", "TSK",
    "Vivifrail", "Otago", "Schroth", "Ponseti", "Raynaud", "Jacobson", "Valsalva",
    "Rathleff", "Karstoft", "Knack", "Pallof", "Watson", "BMJ", "NEJM", "O", "C", "W", "Y", "N", "U", "Z",
    "A", "B", "D", "E", "I", "II", "III", "IV", "V", "mg", "dL", "mmol", "L", "m", "s", "C1", "C2",
    "min", "sec", "kg", "cm", "km", "h", "BPM", "RPM", "m/s", "mg/dL", "mmol/L", "km/h",
    "CPG", "HbA1c",
}


def _is_allowed_latin_token(tok: str) -> bool:
    t = tok.strip("-/")
    if not t or re.match(r"^[0-9]+$", t):
        return True
    if t in ALLOWED_LATIN_IN_CYRL:
        return True
    parts = [p for p in re.split(r"[-/]", t) if p]
    if len(parts) > 1 and all(p in ALLOWED_LATIN_IN_CYRL or re.match(r"^[0-9]+$", p) for p in parts):
        return True
    return False

_UZ_BAD_APOS = re.compile(r"[oOgG]['`’ʼ]|(?<=[A-Za-z])['`’](?=[A-Za-z])")
_CYR = re.compile(r"[А-Яа-яЁёЎўҚқҒғҲҳ]")
_LATIN_WORD = re.compile(r"\b[A-Za-z][A-Za-z0-9\-/]*\b")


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
        doc = json.loads((BASE / fn).read_text(encoding="utf-8"))
        doms = doc if isinstance(doc, list) else (doc.get("domains") or doc.get("data") or [doc])
        for dom in doms:
            for g in dom.get("guidelines") or []:
                p = str(g.get("pmid") or "").strip()
                if p.isdigit():
                    pmids.add(p)
    for g in EXTRA_VERIFIED_GUIDELINES:
        p = str(g["pmid"]).strip()
        if p.isdigit():
            pmids.add(p)
    return pmids


def load_existing_catalog() -> tuple[set[str], set[str], dict[str, list[tuple[str, str, set[str]]]]]:
    rows = [json.loads(ln) for ln in gzip.open(DB_PATH, "rt", encoding="utf-8") if ln.strip()]
    valid_specs = {r["specialty"] for r in rows if r.get("specialty")}
    existing_ids = {r["exercise_id"].strip().upper() for r in rows}
    existing_by_spec: dict[str, list[tuple[str, str, set[str]]]] = defaultdict(list)

    for r in rows:
        sp = (r.get("specialty") or "").lower()
        cn = r.get("canonical_name") or ""
        existing_by_spec[sp].append((r["exercise_id"], norm_name(cn), content_words(cn)))

    for fn in ("new_ex_input_part1.json", "new_ex_input_part2.json"):
        fp = REL / fn
        if fp.exists():
            for item in json.loads(fp.read_text(encoding="utf-8")):
                eid = str(item.get("exercise_id") or item.get("proposed_id") or "").strip().upper()
                if eid:
                    existing_ids.add(eid)
                sp = (item.get("specialty") or "").lower()
                cn = item.get("canonical_name") or ""
                existing_by_spec[sp].append((eid, norm_name(cn), content_words(cn)))

    return valid_specs, existing_ids, existing_by_spec


def main() -> None:
    valid_specs, existing_ids, existing_by_spec = load_existing_catalog()
    verified_pmids = load_verified_pmids()

    exercises: list[dict[str, Any]] = []
    exercises.extend(build_geriatric_exercises())
    exercises.extend(build_pediatric_exercises())
    exercises.extend(build_neonatal_exercises())
    exercises.extend(build_rheumatology_exercises())
    exercises.extend(build_chronic_pain_exercises())
    exercises.extend(build_metabolic_exercises())

    errors: list[str] = []
    warnings: list[str] = []

    # 1. Count checks
    by_spec = Counter(e["specialty"] for e in exercises)
    if len(exercises) != sum(TARGET_COUNTS.values()):
        errors.append(f"Total count mismatch: got {len(exercises)}, expected {sum(TARGET_COUNTS.values())}")
    for sp, tgt in TARGET_COUNTS.items():
        if by_spec[sp] != tgt:
            errors.append(f"Specialty {sp} count mismatch: got {by_spec[sp]}, expected {tgt}")
        if sp not in valid_specs:
            errors.append(f"Invalid specialty code: {sp}")

    # 2. ID, canonical_name, and Jaccard deduplication checks
    seen_ids: set[str] = set()
    seen_in_wave: dict[str, list[tuple[str, str, set[str]]]] = defaultdict(list)
    db_exact_dups = 0
    db_jacc_hits: list[str] = []
    intra_jacc_hits: list[str] = []

    for e in exercises:
        eid = e["exercise_id"]
        sp = e["specialty"]
        cn = e["canonical_name"]
        nn = norm_name(cn)
        cw = content_words(cn)

        if eid in seen_ids or eid in existing_ids:
            errors.append(f"Duplicate exercise_id: {eid}")
        seen_ids.add(eid)

        # Check against DB + part1/part2
        for orig_id, orig_nn, orig_cw in existing_by_spec.get(sp, []):
            if nn == orig_nn:
                db_exact_dups += 1
                errors.append(f"Exact canonical_name duplicate vs DB/parts: {eid} == {orig_id} ({cn})")
            else:
                j = jaccard(cw, orig_cw)
                if j >= 0.65:
                    db_jacc_hits.append(f"{eid} ({cn}) vs {orig_id} ({orig_nn}) [J={j:.2f}]")

        # Check intra-wave within same specialty
        for prev_id, prev_nn, prev_cw in seen_in_wave[sp]:
            if nn == prev_nn:
                errors.append(f"Intra-wave exact duplicate: {eid} == {prev_id} ({cn})")
            else:
                j = jaccard(cw, prev_cw)
                if j >= 0.65:
                    intra_jacc_hits.append(f"{eid} ({cn}) vs {prev_id} ({prev_nn}) [J={j:.2f}]")

        seen_in_wave[sp].append((eid, nn, cw))

    if db_jacc_hits:
        errors.append(f"DB/parts Jaccard >= 0.65 collisions ({len(db_jacc_hits)}): " + " | ".join(db_jacc_hits[:10]))
    if intra_jacc_hits:
        errors.append(f"Intra-wave Jaccard >= 0.65 collisions ({len(intra_jacc_hits)}): " + " | ".join(intra_jacc_hits[:10]))

    # 3. 4-language completeness, script purity, apostrophe purity, English-leak check
    missing_4l = 0
    uz_apos_bad: list[str] = []
    uz_cyr_leak: list[str] = []
    latin_leaks_uzc: list[str] = []
    latin_leaks_ru: list[str] = []

    for e in exercises:
        eid = e["exercise_id"]
        dn = e["display_name"]
        ins = e["instructions"]

        for k in ("en", "ru", "uz", "uz-Latn", "uz-Cyrl"):
            if not (dn.get(k) or "").strip():
                missing_4l += 1
        for k in ("en", "ru", "uz-Latn", "uz-Cyrl"):
            if not (ins.get(k) or "").strip():
                missing_4l += 1

        for field_label, txt in [("dn.uz-Latn", dn.get("uz-Latn", "")), ("dn.uz", dn.get("uz", "")), ("ins.uz-Latn", ins.get("uz-Latn", ""))]:
            if _UZ_BAD_APOS.search(txt):
                uz_apos_bad.append(f"{eid}:{field_label}:{txt[:60]}")
            if _CYR.search(txt):
                uz_cyr_leak.append(f"{eid}:{field_label}:{txt[:60]}")

        for field_label, txt in [("dn.uz-Cyrl", dn.get("uz-Cyrl", "")), ("ins.uz-Cyrl", ins.get("uz-Cyrl", ""))]:
            for tok in _LATIN_WORD.findall(txt):
                if not _is_allowed_latin_token(tok):
                    latin_leaks_uzc.append(f"{eid}:{field_label}:{tok}")

        for field_label, txt in [("dn.ru", dn.get("ru", "")), ("ins.ru", ins.get("ru", ""))]:
            for tok in _LATIN_WORD.findall(txt):
                if not _is_allowed_latin_token(tok):
                    latin_leaks_ru.append(f"{eid}:{field_label}:{tok}")

    if missing_4l:
        errors.append(f"Missing 4-language fields: {missing_4l}")
    if uz_apos_bad:
        errors.append(f"Uzbek Latin apostrophe errors ({len(uz_apos_bad)}): {uz_apos_bad[:8]}")
    if uz_cyr_leak:
        errors.append(f"Cyrillic characters inside uz-Latn ({len(uz_cyr_leak)}): {uz_cyr_leak[:8]}")
    if latin_leaks_uzc:
        errors.append(f"Non-acronym Latin prose leaks in uz-Cyrl ({len(latin_leaks_uzc)}): {latin_leaks_uzc[:15]}")
    if latin_leaks_ru:
        errors.append(f"Non-acronym Latin prose leaks in ru ({len(latin_leaks_ru)}): {latin_leaks_ru[:15]}")

    # 4. Evidence PMIDs, Governance, and Dosage checks
    unverified_pmids: set[str] = set()
    high_risk_count = 0
    auto_approved_count = 0
    bounds_err = 0
    dose_sig_cnt = Counter()
    dose_sig_specs = defaultdict(set)

    for e in exercises:
        eid = e["exercise_id"]
        pmids = e.get("evidence_pmids") or []
        if not pmids:
            errors.append(f"Missing evidence_pmids on {eid}")
        for pm in pmids:
            pms = str(pm).strip()
            if not pms.isdigit() or pms not in verified_pmids:
                unverified_pmids.add(pms)

        sl = e.get("safety_level")
        gt = e.get("governance_tier")
        ap = e.get("approval_status")
        if sl == "high":
            high_risk_count += 1
            if gt != "REVIEW_REQUIRED" or ap != "pending_review":
                errors.append(f"Governance violation on high-risk {eid}: {gt}/{ap}")
        else:
            auto_approved_count += 1
            if gt != "AUTO_APPROVED" or ap != "approved":
                errors.append(f"Governance violation on low/mod {eid}: {gt}/{ap}")

        dr = e.get("dosage_ranges") or {}
        for lo_k, hi_k in (
            ("sets_min", "sets_max"),
            ("reps_min", "reps_max"),
            ("duration_min", "duration_max"),
            ("hold_seconds_min", "hold_seconds_max"),
            ("rpe_min", "rpe_max"),
            ("frequency_per_week_min", "frequency_per_week_max"),
        ):
            lo, hi = dr.get(lo_k), dr.get(hi_k)
            if isinstance(lo, (int, float)) and isinstance(hi, (int, float)) and lo > hi:
                bounds_err += 1
                errors.append(f"Invalid dosage bounds {lo_k}>{hi_k} on {eid}")

        dk = json.dumps(dr, sort_keys=True)
        dose_sig_cnt[dk] += 1
        dose_sig_specs[dk].add(e["specialty"])

    if unverified_pmids:
        errors.append(f"Unverified PMIDs ({len(unverified_pmids)}): {sorted(unverified_pmids)}")
    template_suspects = sum(c for k, c in dose_sig_cnt.items() if c >= 20 and len(dose_sig_specs[k]) >= 5)
    if template_suspects:
        errors.append(f"template_suspect dosage collisions: {template_suspects}")

    summary = {
        "ok": len(errors) == 0,
        "total_exercises": len(exercises),
        "by_specialty": dict(by_spec),
        "auto_approved": auto_approved_count,
        "review_required_high_risk": high_risk_count,
        "extra_verified_guidelines": len(EXTRA_VERIFIED_GUIDELINES),
        "total_verified_pmid_pool": len(verified_pmids),
        "unique_pmids_cited_in_wave4": len({p for e in exercises for p in e["evidence_pmids"]}),
        "db_exact_dups": db_exact_dups,
        "db_jaccard_collisions": len(db_jacc_hits),
        "intra_jaccard_collisions": len(intra_jacc_hits),
        "missing_4lang": missing_4l,
        "uz_apostrophe_errors": len(uz_apos_bad),
        "uz_cyrillic_leaks": len(uz_cyr_leak),
        "uzc_latin_leaks": len(latin_leaks_uzc),
        "ru_latin_leaks": len(latin_leaks_ru),
        "dosage_bounds_errors": bounds_err,
        "template_suspects": template_suspects,
        "errors": errors,
        "warnings": warnings,
    }

    print(json.dumps(summary, indent=2, ensure_ascii=False))
    if not summary["ok"]:
        sys.exit(1)

    payload = {
        "wave": "wave4",
        "extra_verified_guidelines": EXTRA_VERIFIED_GUIDELINES,
        "exercises": exercises,
    }
    OUT_PATH.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"\nSUCCESS: Wrote {OUT_PATH} ({OUT_PATH.stat().st_size / 1_000_000:.2f} MB)")


if __name__ == "__main__":
    main()
