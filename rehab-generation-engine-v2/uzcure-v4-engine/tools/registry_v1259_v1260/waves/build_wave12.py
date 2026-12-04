"""Master builder and deterministic clinical/multilingual/dedup validator for Wave 12 (580 exercises)."""
from __future__ import annotations

import gzip
import json
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path

BASE = Path(r"C:\Users\Admin\.gemini\antigravity\brain\a9a2f601-f486-4eda-9c2b-6cf791f1abca\scratch")
REL = BASE / "release_v1259"
PROD_DB = BASE / "live_prod_baseline" / "db" / "prod_exercise_library.jsonl.gz"
OUT_JSON = REL / "wave12_geriatric_vestibular_peds_deep.json"

if str(REL) not in sys.path:
    sys.path.insert(0, str(REL))

from wave12_parts.common import EXTRA_VERIFIED_GUIDELINES, _PRESERVE_TOKENS
from wave12_parts import geri_p1, geri_p2, vest_all, peds_p1, peds_p2, neo_all

ALLOWED_SPECIALTIES = {"geriatric", "vestibular", "pediatric", "neonatal_infant"}
TARGET_COUNTS = {"geriatric": 220, "vestibular": 130, "pediatric": 170, "neonatal_infant": 60}
TARGET_TOTAL = 580

_STOPWORDS = {
    "a", "an", "and", "at", "by", "for", "from", "in", "into", "of", "on", "or",
    "the", "to", "with", "without", "using", "via", "level", "stage", "drill",
    "exercise", "training", "practice", "protocol", "program", "progression",
}
_UZ_BAD_APOS = re.compile(r"[oOgG]['`’]|(?<=[A-Za-z\u02bb])['`’](?=[A-Za-z])")
_CYR_RE = re.compile(r"[А-Яа-яЁёЎўҚқҒғҲҳ]")
_LAT_WORD_RE = re.compile(r"\b[A-Za-z][A-Za-z0-9\-]*\b")


def norm_name(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", (s or "").lower()).strip()


def content_words(s: str) -> set[str]:
    toks = [t for t in norm_name(s).split() if t and t not in _STOPWORDS]
    return set(toks)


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
                p = str(g.get("pmid") or "").strip()
                if p.isdigit():
                    pmids.add(p)
    for g in EXTRA_VERIFIED_GUIDELINES:
        p = str(g.get("pmid") or "").strip()
        if p.isdigit():
            pmids.add(p)
    return pmids


def load_existing_catalog() -> tuple[set[str], dict[str, list[tuple[str, str, set[str]]]], set[str]]:
    existing_ids: set[str] = set()
    by_spec: dict[str, list[tuple[str, str, set[str]]]] = defaultdict(list)
    valid_prod_specs: set[str] = set()

    with gzip.open(PROD_DB, "rt", encoding="utf-8") as f:
        for line in f:
            r = json.loads(line)
            eid = str(r.get("exercise_id") or "").strip().upper()
            sp = str(r.get("specialty") or "").strip().lower()
            cn = str(r.get("canonical_name") or "").strip()
            valid_prod_specs.add(sp)
            existing_ids.add(eid)
            by_spec[sp].append((f"PROD:{eid}", cn, content_words(cn)))

    # Also deduplicate against authored_new_exercises_part*.json and any other wave*.json files
    for pat in ("authored_new_exercises_part*.json", "wave*.json"):
        for fp in sorted(REL.glob(pat)):
            if fp.resolve() == OUT_JSON.resolve():
                continue
            try:
                doc = json.loads(fp.read_text(encoding="utf-8"))
            except Exception:
                continue
            items = doc if isinstance(doc, list) else (doc.get("exercises") if isinstance(doc, dict) else None)
            if not isinstance(items, list):
                continue
            for r in items:
                if not isinstance(r, dict) or not r.get("canonical_name"):
                    continue
                eid = str(r.get("exercise_id") or r.get("proposed_id") or "").strip().upper()
                sp = str(r.get("specialty") or "").strip().lower()
                cn = str(r.get("canonical_name") or "").strip()
                if eid:
                    existing_ids.add(eid)
                by_spec[sp].append((f"{fp.name}:{eid}", cn, content_words(cn)))

    return existing_ids, by_spec, valid_prod_specs


def main() -> int:
    exercises = (
        geri_p1.get_exercises()
        + geri_p2.get_exercises()
        + vest_all.get_exercises()
        + peds_p1.get_exercises()
        + peds_p2.get_exercises()
        + neo_all.get_exercises()
    )

    verified_pmids = load_verified_pmids()
    existing_ids, existing_by_spec, valid_prod_specs = load_existing_catalog()

    errors: list[str] = []
    warnings: list[str] = []

    # 1. Exact counts
    spec_counts = Counter(e["specialty"] for e in exercises)
    if len(exercises) != TARGET_TOTAL:
        errors.append(f"Total count mismatch: got {len(exercises)}, expected {TARGET_TOTAL}")
    for sp, tgt in TARGET_COUNTS.items():
        if spec_counts[sp] != tgt:
            errors.append(f"Specialty {sp} count mismatch: got {spec_counts[sp]}, expected {tgt}")
    for sp in spec_counts:
        if sp not in ALLOWED_SPECIALTIES or sp not in valid_prod_specs:
            errors.append(f"Invalid specialty code: {sp}")

    # 2. Duplicate IDs, exact names, Jaccard >= 0.65 (against DB/other waves AND within Wave 12)
    seen_ids: set[str] = set()
    seen_norm_by_spec: dict[str, dict[str, str]] = defaultdict(dict)
    batch_by_spec: dict[str, list[tuple[str, str, set[str]]]] = defaultdict(list)

    exact_ext_dups = []
    jaccard_ext_dups = []
    jaccard_intra_dups = []

    for e in exercises:
        eid = e["exercise_id"]
        sp = e["specialty"]
        cn = e["canonical_name"]
        nn = norm_name(cn)
        cw = content_words(cn)

        if eid in seen_ids:
            errors.append(f"Duplicate exercise_id inside Wave 12: {eid}")
        if eid in existing_ids:
            errors.append(f"exercise_id collides with existing DB/wave: {eid}")
        seen_ids.add(eid)

        if nn in seen_norm_by_spec[sp]:
            errors.append(f"Exact duplicate canonical_name inside Wave 12 [{sp}]: {eid} == {seen_norm_by_spec[sp][nn]} ({cn})")
        seen_norm_by_spec[sp][nn] = eid

        # Against prod DB + other waves
        for ref_id, ref_cn, ref_cw in existing_by_spec.get(sp, []):
            if nn == norm_name(ref_cn):
                exact_ext_dups.append((eid, cn, ref_id, ref_cn))
            else:
                j = jaccard(cw, ref_cw)
                if j >= 0.65:
                    jaccard_ext_dups.append((round(j, 3), eid, cn, ref_id, ref_cn))

        # Against earlier items in Wave 12 same specialty
        for ref_id, ref_cn, ref_cw in batch_by_spec[sp]:
            j = jaccard(cw, ref_cw)
            if j >= 0.65:
                jaccard_intra_dups.append((round(j, 3), eid, cn, ref_id, ref_cn))

        batch_by_spec[sp].append((eid, cn, cw))

    if exact_ext_dups:
        errors.append(f"Exact external canonical_name duplicates ({len(exact_ext_dups)}): {exact_ext_dups[:10]}")
    if jaccard_ext_dups:
        errors.append(f"External Jaccard >= 0.65 overlaps ({len(jaccard_ext_dups)}): {jaccard_ext_dups[:10]}")
    if jaccard_intra_dups:
        errors.append(f"Intra-batch Jaccard >= 0.65 overlaps ({len(jaccard_intra_dups)}): {jaccard_intra_dups[:10]}")

    # 3. 4-language completeness, Uzbek apostrophes, Cyrillic leaks, English leaks in uz-Cyrl
    missing_4l = 0
    uz_apos_err = []
    uz_cyr_leak = []
    uzc_lat_leak = []
    lang_copy_err = []
    unverified_pmids = set()
    missing_pmids = 0
    gov_errors = []
    bounds_errors = []

    allowed_lat_upper = {t.upper() for t in _PRESERVE_TOKENS} | {"OKN", "JPE", "RAB", "LVR", "BMD", "CMT", "IVH", "PMA", "FVC", "MIC", "MCP", "DIP", "PIP", "TFL", "ITB", "RGO", "AFO", "KAFO", "HKAFO", "SNAG", "LARP", "RALP", "PPPD", "MSQ", "BPPV", "VOR", "DMD", "JIA", "AIS", "DCD", "SEAS", "HABIT", "CIMT", "MCIMT", "GMFCS", "SPPB", "OTAGO", "VIVIFRAIL", "LIFTMOR", "OMNI", "BORG", "RPE", "HR", "BP", "SPO2", "ECG", "ROM", "PROM", "AROM", "ADL", "DVT", "EMS", "FOOSH", "DEXA", "GERD", "CMC", "NPO", "CPAP", "AAP", "APTA", "WHO", "CO", "OP", "ILE", "PBWSTT", "SEMLS", "BMI", "RM", "1RM", "HRMAX", "MMHG", "CMH2O", "BPM", "KG", "CM", "MM", "ML", "MIN", "SEC", "M", "H", "S", "L", "X", "O", "W", "T", "C", "3C", "4C", "3D", "3CH", "4CP", "L3", "L4", "L5", "S1", "S2", "T12", "L2", "C1", "C2", "X1", "X2", "II", "III", "IV", "V", "I", "A", "B", "D", "R", "U", "TRX", "BOSU", "HEDS", "EDS", "CTEV", "MCTSIB", "CTSIB", "SLP", "OT", "PT", "RN", "SBA", "ADA", "RIGO", "CHENEAU", "SPINOMED", "LOFSTRAND", "TEEPA", "SNOW", "PLAY", "DOH", "LEGO", "BACK", "SLEEP", "BUFFALO", "LEDDY", "PONSETI", "SCHROTH", "HALLIWICK", "MULLIGAN", "GUFONI", "EPLEY", "SEMONT", "PLUS", "LEMPERT", "BBQ", "YACOVINO", "FOSTER", "VANNUCCHI", "BRANDT", "DAROFF", "ZUMA", "E", "MAIA", "BROCK", "FUKUDA", "STROOP", "ROMBERG", "PALLOF", "KLIPPEL", "FEIL", "SANDIFER", "OBER", "BIRNKRANT", "BOPPY", "AMBU", "HZ", "KM", "DEG"}

    for e in exercises:
        eid = e["exercise_id"]
        dn = e.get("display_name") or {}
        ins = e.get("instructions") or {}

        for k in ("en", "ru", "uz", "uz-Latn", "uz-Cyrl"):
            if not (dn.get(k) or "").strip():
                missing_4l += 1
        for k in ("en", "ru", "uz-Latn", "uz-Cyrl"):
            if not (ins.get(k) or "").strip():
                missing_4l += 1

        if dn.get("en") == dn.get("ru") or dn.get("en") == dn.get("uz-Latn"):
            lang_copy_err.append((eid, "display_name"))
        if ins.get("en") == ins.get("ru") or ins.get("en") == ins.get("uz-Latn"):
            lang_copy_err.append((eid, "instructions"))

        for field_name, val in (("dn.uz", dn.get("uz", "")), ("dn.uz-Latn", dn.get("uz-Latn", "")), ("ins.uz-Latn", ins.get("uz-Latn", ""))):
            if _UZ_BAD_APOS.search(val):
                uz_apos_err.append((eid, field_name, _UZ_BAD_APOS.findall(val)[:3]))
            if _CYR_RE.search(val):
                uz_cyr_leak.append((eid, field_name))

        for field_name, val in (("dn.uz-Cyrl", dn.get("uz-Cyrl", "")), ("ins.uz-Cyrl", ins.get("uz-Cyrl", ""))):
            for tok in _LAT_WORD_RE.findall(val):
                # Strip digits/hyphens to inspect pure alphabetic word leaks
                parts = [p for p in re.split(r"[-/]", tok) if p]
                for p in parts:
                    if p.upper() not in allowed_lat_upper and not p.isdigit():
                        uzc_lat_leak.append((eid, field_name, tok))

        pmids = e.get("evidence_pmids") or []
        if not pmids:
            missing_pmids += 1
        for pm in pmids:
            pms = str(pm).strip()
            if not pms.isdigit() or pms not in verified_pmids:
                unverified_pmids.add(pms)

        # Governance strictness
        sl = e.get("safety_level")
        gt = e.get("governance_tier")
        ap = e.get("approval_status")
        if sl == "high":
            if gt != "REVIEW_REQUIRED" or ap != "pending_review":
                gov_errors.append((eid, sl, gt, ap))
        else:
            if gt != "AUTO_APPROVED" or ap != "approved":
                gov_errors.append((eid, sl, gt, ap))

        # Dosage bounds
        dr = e.get("dosage_ranges") or {}
        for lo_k, hi_k in (("sets_min", "sets_max"), ("reps_min", "reps_max"), ("hold_sec_min", "hold_sec_max"), ("duration_min", "duration_max"), ("freq_per_week_min", "freq_per_week_max")):
            lo, hi = dr.get(lo_k), dr.get(hi_k)
            if isinstance(lo, (int, float)) and isinstance(hi, (int, float)) and lo > hi:
                bounds_errors.append((eid, lo_k, lo, hi))

    if missing_4l:
        errors.append(f"Missing 4-language fields: {missing_4l}")
    if lang_copy_err:
        errors.append(f"English copied verbatim into ru/uz-Latn ({len(lang_copy_err)}): {lang_copy_err[:10]}")
    if uz_apos_err:
        errors.append(f"Uzbek Latin apostrophe errors ({len(uz_apos_err)}): {uz_apos_err[:10]}")
    if uz_cyr_leak:
        errors.append(f"Cyrillic characters inside uz-Latn ({len(uz_cyr_leak)}): {uz_cyr_leak[:10]}")
    if uzc_lat_leak:
        errors.append(f"Unexpected Latin/English tokens in uz-Cyrl ({len(uzc_lat_leak)}): {uzc_lat_leak[:15]}")
    if missing_pmids:
        errors.append(f"Exercises missing evidence_pmids: {missing_pmids}")
    if unverified_pmids:
        errors.append(f"Unverified PMIDs: {sorted(unverified_pmids)}")
    if gov_errors:
        errors.append(f"Governance tier/status violations ({len(gov_errors)}): {gov_errors[:10]}")
    if bounds_errors:
        errors.append(f"Dosage min > max violations ({len(bounds_errors)}): {bounds_errors[:10]}")

    print("=== WAVE 12 VALIDATION REPORT ===")
    print(f"Total exercises: {len(exercises)}")
    print(f"Counts by specialty: {dict(spec_counts)}")
    print(f"Safety levels: {dict(Counter(e['safety_level'] for e in exercises))}")
    print(f"Governance tiers: {dict(Counter((e['governance_tier'], e['approval_status']) for e in exercises))}")
    print(f"Extra verified guidelines: {len(EXTRA_VERIFIED_GUIDELINES)}")
    print(f"Unique verified PMIDs cited in Wave 12: {len({p for e in exercises for p in e['evidence_pmids']})}")

    if errors:
        print("\nFAILED GATES:")
        for err in errors:
            print("  ERROR:", err)
        return 1

    payload = {
        "wave": "wave12",
        "extra_verified_guidelines": EXTRA_VERIFIED_GUIDELINES,
        "exercises": exercises,
    }
    OUT_JSON.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"\nALL GATES PASSED! Wrote {OUT_JSON} ({OUT_JSON.stat().st_size:,} bytes)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
