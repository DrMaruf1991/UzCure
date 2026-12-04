"""Build and rigorously validate Wave 3 clinical exercise catalog (540 exercises).

Output:
  C:\\Users\\Admin\\.gemini\\antigravity\\brain\\a9a2f601-f486-4eda-9c2b-6cf791f1abca\\scratch\\release_v1259\\wave3_cardiac_pulm_icu_resp.json
Format:
  {"wave": "wave3", "extra_verified_guidelines": [...], "exercises": [...]}
"""
from __future__ import annotations

import gzip
import json
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path

from wave3_common import BASE, EXTRA_VERIFIED_GUIDELINES, REL
from wave3_data_cardiac_p1 import build_cardiac_part1
from wave3_data_cardiac_p2 import build_cardiac_part2
from wave3_data_dysphagia import build_dysphagia
from wave3_data_icu import build_icu_pics
from wave3_data_lcvd import build_long_covid
from wave3_data_pulmonary_p1 import build_pulmonary_part1
from wave3_data_pulmonary_p2 import build_pulmonary_part2

STOP_WORDS = {
    "a", "an", "and", "at", "by", "for", "from", "in", "into", "of", "on",
    "or", "the", "to", "with", "without", "after", "before", "during", "per",
    "via", "using", "exercise", "exercises", "training", "program", "protocol",
    "practice", "drill", "session", "routine", "technique", "method", "therapy",
    "cardiac", "pulmonary", "icu", "copd", "ild", "pad", "hfref", "hfpef",
    "afib", "icd", "lvad", "tavr", "savr", "cabg", "mi", "pci", "pots",
    "long", "covid", "post", "phase", "stage", "dysphagia",
}

ALLOWED_WAVE3_SPECIALTIES = {"cardiac", "pulmonary", "long_covid", "icu_pics", "dysphagia"}

_UZ_BAD_APOS = re.compile(r"[oOgG]['`’]|(?<=[A-Za-z\u02bb])['`’](?=[A-Za-z])")
_CYR = re.compile(r"[А-Яа-яЁёЎўҚқҒғҲҳ]")

# Whitelisted Latin medical tokens/acronyms permitted inside ru and uz-Cyrl
_ALLOWED_LATIN_TOKENS = {
    "ROM", "PROM", "AAROM", "AROM", "RPE", "SpO2", "BP", "HR", "HRR", "HRmax",
    "ECG", "ICU", "COPD", "IMT", "EMT", "EMST", "PEP", "OPEP", "ACBT", "FET",
    "ELTGOL", "ILD", "IPF", "CF", "CABG", "PCI", "MI", "ACS", "HFrEF", "HFpEF",
    "PAD", "TAVR", "SAVR", "AFib", "ICD", "CRT", "LVAD", "MAP", "PESE", "POTS",
    "PEM", "PICS", "IMS", "NMES", "VAP", "NIV", "RASS", "SBT", "CTAR", "JOAR",
    "IOPI", "sEMG", "SOVT", "LVR", "MI-E", "MET", "METs", "MVC", "1RM", "PImax",
    "PEmax", "MIP", "MEP", "6MWT", "HIIT", "PNF", "VATS", "EIB", "LSVT", "ADL",
    "ADLs", "DVT", "IV", "O2", "CO2", "GPS", "AT", "Borg", "NuStep", "Airdyne",
    "POWERbreathe", "Acapella", "Flutter", "Aerobika", "CoughAssist", "Sara",
    "Plus", "TheraBite", "Shaker", "Masako", "Mendelsohn", "Levine", "Papworth",
    "Buteyko", "Bhramari", "Valsalva", "Fowler", "KYMITT", "mmHg", "cmH2O",
    "bpm", "kg", "cm", "mm", "ml", "min", "sec", "s", "m", "Zone", "C", "L",
    "I", "II", "III", "IV", "V", "VI", "GOLD", "ATS", "ERS", "ESC", "AHA",
    "ACC", "BJSM", "PMID", "NYHA", "DOAC", "DOACs", "ETCO2", "ETT", "FiO2",
    "PEEP", "CPOT", "MRC", "RASS", "CAM", "RT", "SLP", "PT", "VFSS", "FEES",
    "IDDSI", "TMJ", "UES", "PAS", "PCF", "FVC", "GERD", "ARDS", "BPD", "GBS",
    "SCI", "SABA", "ICS", "HME", "TFRL", "KH2", "KH", "Lax", "Vox", "Passy",
    "Muir", "SkiErg", "UULEX", "DOMS", "MCID", "VO2peak", "VO2", "ABCDEF",
    "BiPAP", "HFNC", "POC", "SEA", "Troche", "Neurology", "Supraglottic",
    "MPT", "Lite", "Quad", "Cough", "Stacking", "Breath", "Blow", "As", "You",
    "Go", "Dead", "Bug", "Bubble", "Clamshell", "Open", "Book", "K", "S",
    "A", "B", "D", "E", "G", "H", "J", "M", "N", "P", "R", "T", "U", "W", "X",
    "e", "g", "kPa", "Hz", "us", "rpm", "W", "cm", "sm", "mm", "ml", "km",
    "ah", "ee", "oo", "ta", "da", "ka", "ga", "ng", "h", "i", "a", "u", "o",
    "Q", "q2h", "PRN", "ON", "OFF", "C4", "T6", "V2", "V3", "S-index",
    "Card", "Pulm", "HRCT", "CVD", "JAMA", "Crit", "Care", "Med", "Ann",
    "ERJ", "BJA", "TEAM", "PADIS", "NICE", "Cochrane", "SCCM", "RCT", "EOB",
    "AD", "HF", "PH", "PAH", "CAD", "AV", "ST", "PICC", "PT", "GI", "DM",
    "PI", "H2O", "Threshold", "1RM", "6MWT", "SpO2", "cmH2O", "O2", "CO2",
    "FiO2", "ETCO2", "VO2peak", "VO2", "EMST150", "EMST75",
}
_LATIN_WORD_RE = re.compile(r"[A-Za-z][A-Za-z0-9]*|[0-9]+[A-Za-z][A-Za-z0-9]*")
_MULT_RE = re.compile(r"^\d+x\d+.*$", re.I)


def norm_name(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", (s or "").lower()).strip()


def content_words(s: str) -> set[str]:
    toks = re.findall(r"[a-z0-9]+", (s or "").lower())
    return {t for t in toks if len(t) > 1 and t not in STOP_WORDS}


def jaccard(a: set[str], b: set[str]) -> float:
    if not a or not b:
        return 0.0
    return len(a & b) / len(a | b)


def load_verified_pmids() -> set[str]:
    pmids: set[str] = set()
    for fn in ("verified_evidence_part1_neuro_cardiopulm.json", "verified_evidence_part2_msk_specialties.json"):
        doc = json.loads((BASE / fn).read_text(encoding="utf-8"))
        doms = doc if isinstance(doc, list) else (doc.get("domains") or doc.get("data") or [doc])
        for d in doms:
            for g in d.get("guidelines") or []:
                pmids.add(str(g["pmid"]).strip())
    for g in EXTRA_VERIFIED_GUIDELINES:
        pmids.add(str(g["pmid"]).strip())
    return pmids


def load_existing_catalog() -> tuple[set[str], dict[str, list[tuple[str, str, set[str]]]]]:
    """Return (canonical_37_specialties, existing_by_specialty[(id, norm_name, content_words)])."""
    specs: set[str] = set()
    by_spec: dict[str, list[tuple[str, str, set[str]]]] = defaultdict(list)

    with gzip.open(BASE / "live_prod_baseline/db/prod_exercise_library.jsonl.gz", "rt", encoding="utf-8") as f:
        for line in f:
            if not line.strip():
                continue
            r = json.loads(line)
            sp = (r.get("specialty") or "").strip().lower()
            specs.add(sp)
            cn = r.get("canonical_name") or ""
            by_spec[sp].append((r["exercise_id"], norm_name(cn), content_words(cn)))

    for fn in ("new_ex_input_part1.json", "new_ex_input_part2.json"):
        fp = REL / fn
        if fp.exists():
            for r in json.loads(fp.read_text(encoding="utf-8")):
                sp = (r.get("specialty") or "").strip().lower()
                cn = r.get("canonical_name") or ""
                by_spec[sp].append((r.get("proposed_id", fn), norm_name(cn), content_words(cn)))

    return specs, by_spec


def main() -> int:
    exercises: list[dict] = []
    exercises.extend(build_cardiac_part1())
    exercises.extend(build_cardiac_part2())
    exercises.extend(build_pulmonary_part1())
    exercises.extend(build_pulmonary_part2())
    exercises.extend(build_long_covid())
    exercises.extend(build_icu_pics())
    exercises.extend(build_dysphagia())

    canonical_37_specs, existing_by_spec = load_existing_catalog()
    verified_pmids = load_verified_pmids()

    errors: list[str] = []
    jaccard_db_hits: list[str] = []
    jaccard_intra_hits: list[str] = []
    latin_leaks_uzc: list[str] = []
    latin_leaks_ru: list[str] = []

    # 1. Exact target count & per-specialty counts
    if len(exercises) != 540:
        errors.append(f"Expected 540 exercises, got {len(exercises)}")

    spec_counts = Counter(e["specialty"] for e in exercises)
    expected_counts = {"cardiac": 200, "pulmonary": 160, "long_covid": 40, "icu_pics": 80, "dysphagia": 60}
    if dict(spec_counts) != expected_counts:
        errors.append(f"Specialty count mismatch: got {dict(spec_counts)}, expected {expected_counts}")

    # 2. ID uniqueness & valid specialty check
    seen_ids: set[str] = set()
    seen_norm_by_spec: dict[str, dict[str, str]] = defaultdict(dict)
    batch_cw_by_spec: dict[str, list[tuple[str, str, set[str]]]] = defaultdict(list)
    seen_dosing_profiles: set[str] = set()

    for e in exercises:
        eid = e["exercise_id"]
        sp = e["specialty"]
        cn = e["canonical_name"]
        nn = norm_name(cn)
        cw = content_words(cn)

        if eid in seen_ids:
            errors.append(f"Duplicate exercise_id: {eid}")
        seen_ids.add(eid)

        if sp not in canonical_37_specs or sp not in ALLOWED_WAVE3_SPECIALTIES:
            errors.append(f"Invalid specialty {sp} on {eid}")

        # Exact normalized name collision vs DB + new_ex_input_part1/2
        for ex_id, ex_nn, ex_cw in existing_by_spec.get(sp, []):
            if nn == ex_nn:
                errors.append(f"Exact canonical_name duplicate vs existing DB ({ex_id}): {eid} '{cn}'")
            j = jaccard(cw, ex_cw)
            if j >= 0.65:
                jaccard_db_hits.append(f"DB Jaccard={j:.2f} [{sp}] {eid} '{cn}' vs {ex_id} ('{ex_nn}')")

        # Exact + Jaccard within Wave 3 batch
        if nn in seen_norm_by_spec[sp]:
            errors.append(f"Intra-batch duplicate name: {eid} vs {seen_norm_by_spec[sp][nn]} ('{cn}')")
        seen_norm_by_spec[sp][nn] = eid

        for prev_id, prev_cn, prev_cw in batch_cw_by_spec[sp]:
            j = jaccard(cw, prev_cw)
            if j >= 0.65:
                jaccard_intra_hits.append(f"INTRA Jaccard={j:.2f} [{sp}] {eid} '{cn}' vs {prev_id} '{prev_cn}'")
        batch_cw_by_spec[sp].append((eid, cn, cw))

        # 3. 4-language completeness & orthography & script purity
        dn = e.get("display_name") or {}
        ins = e.get("instructions") or {}
        for k in ("en", "ru", "uz", "uz-Latn", "uz-Cyrl"):
            if not (dn.get(k) or "").strip():
                errors.append(f"Missing display_name[{k}] on {eid}")
        if dn.get("uz") != dn.get("uz-Latn"):
            errors.append(f"display_name uz != uz-Latn on {eid}")
        for k in ("en", "ru", "uz-Latn", "uz-Cyrl"):
            if not (ins.get(k) or "").strip():
                errors.append(f"Missing instructions[{k}] on {eid}")

        # Ensure ru / uz-Latn / uz-Cyrl are NOT English copies
        if ins.get("en") == ins.get("ru") or ins.get("en") == ins.get("uz-Latn") or ins.get("en") == ins.get("uz-Cyrl"):
            errors.append(f"English copied verbatim into non-English instructions on {eid}")

        # Uzbek Latin orthography & zero Cyrillic leak
        for blk_name, txt in [("dn.uz-Latn", dn.get("uz-Latn", "")), ("ins.uz-Latn", ins.get("uz-Latn", ""))]:
            if _UZ_BAD_APOS.search(txt):
                errors.append(f"Bad Uzbek apostrophe in {eid} {blk_name}: {txt[:80]}")
            if _CYR.search(txt):
                errors.append(f"Cyrillic leak in {eid} {blk_name}: {txt[:80]}")

        # English prose leak check in uz-Cyrl and ru
        for blk_name, txt in [("dn.uz-Cyrl", dn.get("uz-Cyrl", "")), ("ins.uz-Cyrl", ins.get("uz-Cyrl", ""))]:
            bad = [w for w in _LATIN_WORD_RE.findall(txt) if not _MULT_RE.match(w) and w not in _ALLOWED_LATIN_TOKENS]
            if bad:
                latin_leaks_uzc.append(f"{eid} {blk_name}: {bad[:8]}")
        for blk_name, txt in [("dn.ru", dn.get("ru", "")), ("ins.ru", ins.get("ru", ""))]:
            bad = [w for w in _LATIN_WORD_RE.findall(txt) if not _MULT_RE.match(w) and w not in _ALLOWED_LATIN_TOKENS]
            if bad:
                latin_leaks_ru.append(f"{eid} {blk_name}: {bad[:8]}")

        # 4. Evidence PMIDs strictly verified
        pmids = e.get("evidence_pmids") or []
        if not pmids:
            errors.append(f"Missing evidence_pmids on {eid}")
        for pm in pmids:
            if not str(pm).isdigit() or str(pm) not in verified_pmids:
                errors.append(f"Unverified PMID '{pm}' on {eid}")

        # 5. Dosage ranges validity
        dr = e.get("dosage_ranges") or {}
        for lo_k, hi_k in (("sets_min", "sets_max"), ("reps_min", "reps_max"), ("duration_min", "duration_max"), ("hold_min", "hold_max")):
            lo, hi = dr.get(lo_k), dr.get(hi_k)
            if isinstance(lo, (int, float)) and isinstance(hi, (int, float)) and lo > hi:
                errors.append(f"Invalid dosage bounds {lo_k}>{hi_k} on {eid}")
        prof = dr.get("clinical_dosing_profile")
        if not prof or prof in seen_dosing_profiles:
            errors.append(f"Missing/duplicate clinical_dosing_profile on {eid}")
        seen_dosing_profiles.add(prof)

        # 6. Section 11 Governance
        sl = e.get("safety_level")
        if sl == "high":
            if e.get("governance_tier") != "REVIEW_REQUIRED" or e.get("approval_status") != "pending_review":
                errors.append(f"High-risk governance violation on {eid}")
        else:
            if e.get("governance_tier") != "AUTO_APPROVED" or e.get("approval_status") != "approved":
                errors.append(f"Standard governance violation on {eid}")

    if jaccard_db_hits:
        errors.append(f"DB Jaccard >= 0.65 hits: {len(jaccard_db_hits)}")
    if jaccard_intra_hits:
        errors.append(f"Intra-batch Jaccard >= 0.65 hits: {len(jaccard_intra_hits)}")
    if latin_leaks_uzc:
        errors.append(f"Unexpected Latin prose tokens in uz-Cyrl: {len(latin_leaks_uzc)}")
    if latin_leaks_ru:
        errors.append(f"Unexpected Latin prose tokens in ru: {len(latin_leaks_ru)}")

    print("=== WAVE 3 VALIDATION SUMMARY ===")
    print(f"Total exercises: {len(exercises)}")
    print(f"By specialty: {dict(spec_counts)}")
    print(f"By safety_level: {dict(Counter(e['safety_level'] for e in exercises))}")
    print(f"By governance_tier: {dict(Counter(e['governance_tier'] for e in exercises))}")
    print(f"By approval_status: {dict(Counter(e['approval_status'] for e in exercises))}")
    print(f"Extra verified guidelines: {len(EXTRA_VERIFIED_GUIDELINES)}")
    print(f"Unique verified PMIDs used in Wave 3: {len({p for e in exercises for p in e['evidence_pmids']})}")
    print(f"DB Jaccard >= 0.65 hits: {len(jaccard_db_hits)}")
    for h in jaccard_db_hits[:20]:
        print("  ", h)
    print(f"Intra-batch Jaccard >= 0.65 hits: {len(jaccard_intra_hits)}")
    for h in jaccard_intra_hits[:20]:
        print("  ", h)
    print(f"Latin leaks in uz-Cyrl: {len(latin_leaks_uzc)}")
    for h in latin_leaks_uzc[:20]:
        print("  ", h)
    print(f"Latin leaks in ru: {len(latin_leaks_ru)}")
    for h in latin_leaks_ru[:20]:
        print("  ", h)
    print(f"Total hard errors: {len(errors)}")
    for err in errors[:25]:
        print("  ERROR:", err)

    if errors:
        return 1

    out_path = REL / "wave3_cardiac_pulm_icu_resp.json"
    payload = {
        "wave": "wave3",
        "extra_verified_guidelines": EXTRA_VERIFIED_GUIDELINES,
        "exercises": exercises,
    }
    out_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\nSUCCESS: Wrote {len(exercises)} verified exercises to {out_path} ({out_path.stat().st_size:,} bytes)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
