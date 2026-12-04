"""Build and rigorously validate Wave 6: Deep Orthopedic Polytrauma & Post-Op Staged Protocols,
Deep Neurorehab Sub-Populations & Geriatric Ortho-Trauma (530 exercises).

Output:
  C:\\Users\\Admin\\.gemini\\antigravity\\brain\\a9a2f601-f486-4eda-9c2b-6cf791f1abca\\scratch\\release_v1259\\wave6_trauma_postop_neuro_deep.json
Format:
  {"wave": "wave6", "extra_verified_guidelines": [...], "exercises": [...]}
"""
from __future__ import annotations

import gzip
import json
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path

BASE = Path(r"C:\Users\Admin\.gemini\antigravity\brain\a9a2f601-f486-4eda-9c2b-6cf791f1abca\scratch")
REL = BASE / "release_v1259"
DB_PATH = BASE / "live_prod_baseline" / "db" / "prod_exercise_library.jsonl.gz"
PARTS_DIR = REL / "wave6_parts"
OUT_PATH = REL / "wave6_trauma_postop_neuro_deep.json"

sys.path.insert(0, str(PARTS_DIR))

from wave6_common import KEEP_ACRONYMS  # noqa: E402
from wave6_msk_lower_p1 import build_msk_lower_part1  # noqa: E402
from wave6_msk_lower_p2 import build_msk_lower_part2  # noqa: E402
from wave6_msk_upper import build_msk_upper  # noqa: E402
from wave6_msk_spine_mlki import build_msk_spine_mlki  # noqa: E402
from wave6_neuro_p1 import build_neuro_part1  # noqa: E402
from wave6_neuro_p2 import build_neuro_part2  # noqa: E402
from wave6_geriatric import build_geriatric  # noqa: E402

CANONICAL_37_SPECIALTIES = {
    "neuro", "msk", "cardiac", "pulmonary", "geriatric", "pediatric", "rheumatology",
    "womens_health", "chronic_pain", "occupational", "burns", "sports", "pelvic_health_male",
    "oncology", "vestibular", "amputee_prosthetic", "hand_therapy", "speech_language",
    "assistive_orthotic", "cognitive_rehab", "wheelchair_seating", "dysphagia", "low_vision",
    "spinal_cord_injury", "hearing_auditory", "icu_pics", "long_covid", "mental_psychosocial",
    "neonatal_infant", "vocational_community", "lymphedema", "metabolic",
    "palliative_supportive", "prehabilitation_surgery", "renal", "transplant",
    "sexuality_fertility",
}

STOPWORDS = {
    "a", "an", "and", "at", "by", "for", "from", "in", "into", "of", "on", "or",
    "the", "to", "with", "without", "after", "post", "pre", "vs", "per", "stage",
    "staged", "phase", "level", "step",
}

_UZ_BAD_APOS = re.compile(r"[oOgG]['`’\u02bc]|['`’]")
_CYR = re.compile(r"[А-Яа-яЁёЎўҚқҒғҲҳ]")
_LATIN_WORD = re.compile(r"\b[A-Za-z]{2,}\b")
_RU_NEG = re.compile(r"\b(не\w*|нет|ни\w*|без\w*|нельзя|избега\w*|запре[щт]\w*|исключ\w*|прекрат\w*|останов\w*|противопоказ\w*|нестабил\w*|остр\w*)", re.I)
_UZL_NEG = re.compile(r"\b(yoʻq|emas|mumkin\s+emas|taqiqlan\w*|toʻxtat\w*|saqlan\w*|qoch\w*|chekla\w*|beqaror|oʻtkir|qarshi\s+koʻrsatma|qilmang|bajarma\w*|davom\s+ettirmang|egmang|egman)", re.I)
_UZC_NEG = re.compile(r"\b(йўқ|эмас|мумкин\s+эмас|тақиқлан\w*|тўхтат\w*|сақлан\w*|қоч\w*|чекла\w*|беқарор|ўткир|қарши\s+кўрсатма|қилманг|бажарма\w*|давом\s+эттирманг|эгманг)", re.I)


def norm_name(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", (s or "").lower()).strip()


def content_words(s: str) -> set[str]:
    toks = re.findall(r"[a-z0-9]+", (s or "").lower())
    return {t for t in toks if len(t) > 1 and t not in STOPWORDS}


def jaccard(a: set[str], b: set[str]) -> float:
    if not a or not b:
        return 0.0
    return len(a & b) / len(a | b)


def load_verified_evidence() -> tuple[dict[str, dict], list[dict]]:
    pmid_map: dict[str, dict] = {}
    for fn in ("verified_evidence_part1_neuro_cardiopulm.json", "verified_evidence_part2_msk_specialties.json"):
        doc = json.loads((BASE / fn).read_text(encoding="utf-8"))
        for dom in doc.get("domains", []):
            for g in dom.get("guidelines", []):
                pm = str(g["pmid"]).strip()
                pmid_map[pm] = {
                    "pmid": pm,
                    "doi": g.get("doi"),
                    "title": g.get("title", ""),
                    "journal": g.get("journal", ""),
                    "year": g.get("year"),
                    "society": g.get("society", ""),
                    "url": g.get("url") or f"https://pubmed.ncbi.nlm.nih.gov/{pm}/",
                }
    extra_path = REL / "wave6_extra_verified_guidelines.json"
    extra_guidelines = json.loads(extra_path.read_text(encoding="utf-8"))
    for g in extra_guidelines:
        pm = str(g["pmid"]).strip()
        assert not g.get("retracted"), f"Retracted PMID in extra manifest: {pm}"
        pmid_map[pm] = g
    return pmid_map, extra_guidelines


def load_existing_corpus() -> tuple[list[tuple[str, str, str]], int]:
    """Return list of (specialty, canonical_name, source_tag) across prod DB + other wave/input JSONs."""
    corpus: list[tuple[str, str, str]] = []
    with gzip.open(DB_PATH, "rt", encoding="utf-8") as f:
        db_rows = [json.loads(ln) for ln in f if ln.strip()]
    for r in db_rows:
        corpus.append(((r.get("specialty") or "").strip().lower(), r.get("canonical_name") or "", "prod_db"))

    for fp in sorted(REL.glob("*.json")):
        if fp.name in (
            OUT_PATH.name,
            "wave6_extra_verified_guidelines.json",
            "wave2_extra_pmids_raw.json",
            "wave3_extra_pmids.json",
            "deduplicated_candidates.json",
        ):
            continue
        if not (fp.name.startswith("wave") or fp.name.startswith("new_ex_input") or fp.name.startswith("authored_")):
            continue
        try:
            data = json.loads(fp.read_text(encoding="utf-8"))
        except Exception:
            continue
        items = data.get("exercises", []) if isinstance(data, dict) else (data if isinstance(data, list) else [])
        for it in items:
            if isinstance(it, dict) and it.get("canonical_name") and it.get("specialty"):
                corpus.append((it["specialty"].strip().lower(), it["canonical_name"], fp.name))
    return corpus, len(db_rows)


def main() -> int:
    pmid_map, extra_guidelines = load_verified_evidence()
    existing_corpus, db_count = load_existing_corpus()
    print(f"Loaded {db_count} live prod DB rows; total dedupe corpus entries: {len(existing_corpus)}")
    print(f"Loaded {len(pmid_map)} verified PMIDs ({len(extra_guidelines)} newly NCBI-verified for Wave 6)")

    exercises = (
        build_msk_lower_part1()
        + build_msk_lower_part2()
        + build_msk_upper()
        + build_msk_spine_mlki()
        + build_neuro_part1()
        + build_neuro_part2()
        + build_geriatric()
    )

    # Enrich evidence_source string cleanly from verified pmid_map
    for ex in exercises:
        src_parts = []
        for pm in ex["evidence_pmids"]:
            g = pmid_map.get(pm)
            if g:
                lbl = g.get("society") or g.get("journal") or "PubMed"
                yr = g.get("year") or ""
                src_parts.append(f"{lbl} {yr} (PMID:{pm})".strip())
        ex["evidence_source"] = "; ".join(src_parts[:3])[:490]

    # =========================================================================
    # FULL DETERMINISTIC VALIDATION & DEDUPLICATION GATE
    # =========================================================================
    errors: list[str] = []
    warnings: list[str] = []

    # 1. Exact target count
    if len(exercises) != 530:
        errors.append(f"Expected 530 exercises, got {len(exercises)}")

    sp_counts = Counter(e["specialty"] for e in exercises)
    print("Specialty counts:", dict(sp_counts))
    if sp_counts != {"msk": 260, "neuro": 170, "geriatric": 100}:
        errors.append(f"Specialty split mismatch: {dict(sp_counts)}")

    # 2. Valid specialty codes & unique exercise_ids
    ids = [e["exercise_id"] for e in exercises]
    if len(set(ids)) != len(ids):
        dups = [k for k, c in Counter(ids).items() if c > 1]
        errors.append(f"Duplicate exercise_ids: {dups[:10]}")
    for e in exercises:
        if e["specialty"] not in CANONICAL_37_SPECIALTIES:
            errors.append(f"Invalid specialty {e['specialty']} on {e['exercise_id']}")

    # 3. Exact canonical_name dedupe + Jaccard < 0.65 vs DB/other waves AND within Wave 6
    existing_by_sp = defaultdict(list)
    existing_norm_all = set()
    for sp, cname, src in existing_corpus:
        n = norm_name(cname)
        existing_norm_all.add((sp, n))
        existing_by_sp[sp].append((cname, n, content_words(cname), src))

    batch_by_sp = defaultdict(list)
    exact_dups = []
    jaccard_ext_hits = []
    jaccard_int_hits = []

    for e in exercises:
        sp = e["specialty"]
        cn = e["canonical_name"]
        n = norm_name(cn)
        cw = content_words(cn)

        if (sp, n) in existing_norm_all:
            exact_dups.append((e["exercise_id"], sp, cn))

        for oc, on, ocw, src in existing_by_sp[sp]:
            j = jaccard(cw, ocw)
            if j >= 0.65:
                jaccard_ext_hits.append((round(j, 3), e["exercise_id"], cn, f"{src}:{oc}"))

        for oid, ocn, on, ocw in batch_by_sp[sp]:
            if n == on:
                exact_dups.append((e["exercise_id"], sp, f"INTRA-DUP with {oid}: {cn}"))
            j = jaccard(cw, ocw)
            if j >= 0.65:
                jaccard_int_hits.append((round(j, 3), e["exercise_id"], cn, oid, ocn))

        batch_by_sp[sp].append((e["exercise_id"], cn, n, cw))

    if exact_dups:
        errors.append(f"Exact canonical_name duplicates ({len(exact_dups)}): {exact_dups[:10]}")
    if jaccard_ext_hits:
        errors.append(f"Jaccard >=0.65 overlap vs DB/other waves ({len(jaccard_ext_hits)}): {jaccard_ext_hits[:10]}")
    if jaccard_int_hits:
        errors.append(f"Jaccard >=0.65 overlap within Wave 6 ({len(jaccard_int_hits)}): {jaccard_int_hits[:10]}")

    # 4. 4-language completeness, Uzbek orthography, script purity, negation polarity
    missing_4l = 0
    uz_apos_errs = []
    uz_cyr_leaks = []
    uzc_lat_leaks = []
    neg_warns = []

    allowed_lat_upper = {k.upper() for k in KEEP_ACRONYMS} | {"MMHG", "CMH2O", "SPO2", "SBP", "DBP", "MIN", "SEC", "HRMAX", "HRR", "1RM", "SM", "KG", "CM", "BORG", "NRS", "TUG", "SPPB", "DXA", "EMG", "FES", "NMES", "PM", "ID", "PMID", "CPM", "CAM", "VMO", "FVC", "MIP", "MEP", "LSI", "RDL", "PNF", "CT", "MRI", "TLSO", "ACDF", "PCF", "MLKI", "HTO", "DFO", "ACI", "MACI", "AFO", "KAFO", "ORIF", "NWB", "TDWB", "PWB", "FWB", "WBAT", "BLT", "TKE", "SAQ", "SLR", "FND", "GBS", "CIDP", "MVC", "ADL", "ICP", "DVT", "APC", "LC", "AC", "SC", "IM", "UE", "LE", "LUCL", "MCP", "PIP", "DIP", "APB", "VOR", "BPPV", "ICF", "WHO", "ROM", "AROM", "AAROM", "PROM", "RPE", "BP", "HR", "ECG", "ICU", "COPD", "IMT", "EMT", "ACL", "PCL", "PLC", "MCL", "LCL", "TKA", "THA", "BPI", "MMT", "CTSIB", "EWGSOP2", "ADLS"}

    for e in exercises:
        eid = e["exercise_id"]
        dn = e["display_name"]
        ins = e["instructions"]
        for k in ("en", "ru", "uz", "uz-Latn", "uz-Cyrl"):
            if not (dn.get(k) or "").strip() or not (ins.get(k) or "").strip():
                missing_4l += 1
        if dn.get("uz") != dn.get("uz-Latn"):
            errors.append(f"uz != uz-Latn in display_name on {eid}")

        # Check uz-Latn orthography & zero Cyrillic
        uzl_blob = " ".join([
            dn["uz-Latn"], ins["uz-Latn"],
            e["progression_4l"]["uz-Latn"],
            " ".join(e["stop_criteria_4l"]["uz-Latn"]),
        ])
        if _UZ_BAD_APOS.search(uzl_blob):
            uz_apos_errs.append((eid, _UZ_BAD_APOS.findall(uzl_blob)[:5]))
        if _CYR.search(uzl_blob):
            uz_cyr_leaks.append(eid)

        # Check uz-Cyrl zero English prose leaks
        uzc_blob = " ".join([
            dn["uz-Cyrl"], ins["uz-Cyrl"],
            e["progression_4l"]["uz-Cyrl"],
            " ".join(e["stop_criteria_4l"]["uz-Cyrl"]),
        ])
        bad_lat = [w for w in _LATIN_WORD.findall(uzc_blob) if w.upper() not in allowed_lat_upper and not re.fullmatch(r"[A-Z]\d+", w)]
        if bad_lat:
            uzc_lat_leaks.append((eid, bad_lat[:5]))

        # Check negation polarity in stop_criteria_4l
        sc = e["stop_criteria_4l"]
        if not (_RU_NEG.search(" ".join(sc["ru"])) and _UZL_NEG.search(" ".join(sc["uz-Latn"])) and _UZC_NEG.search(" ".join(sc["uz-Cyrl"]))):
            neg_warns.append(eid)

    if missing_4l:
        errors.append(f"Missing 4-language fields: {missing_4l}")
    if uz_apos_errs:
        errors.append(f"Uzbek Latin apostrophe errors ({len(uz_apos_errs)}): {uz_apos_errs[:5]}")
    if uz_cyr_leaks:
        errors.append(f"Cyrillic leaks in uz-Latn ({len(uz_cyr_leaks)}): {uz_cyr_leaks[:5]}")
    if uzc_lat_leaks:
        errors.append(f"Latin prose leaks in uz-Cyrl ({len(uzc_lat_leaks)}): {uzc_lat_leaks[:10]}")
    if neg_warns:
        warnings.append(f"Negation token check warnings: {len(neg_warns)}")

    # 5. Verified PMIDs, Dosage bounds, Governance
    unverified_pmids = set()
    bounds_errs = 0
    gov_errs = 0
    for e in exercises:
        pms = e.get("evidence_pmids") or []
        if not pms:
            errors.append(f"Missing PMIDs on {e['exercise_id']}")
        for p in pms:
            if not str(p).isdigit() or str(p) not in pmid_map:
                unverified_pmids.add(str(p))

        dr = e.get("dosage_ranges") or {}
        for lo_k, hi_k in (("sets_min", "sets_max"), ("reps_min", "reps_max"), ("duration_min", "duration_max"), ("hold_min", "hold_max")):
            lo, hi = dr.get(lo_k), dr.get(hi_k)
            if isinstance(lo, (int, float)) and isinstance(hi, (int, float)) and lo > hi:
                bounds_errs += 1

        if e["safety_level"] == "high":
            if e["governance_tier"] != "REVIEW_REQUIRED" or e["approval_status"] != "pending_review":
                gov_errs += 1
        else:
            if e["governance_tier"] != "AUTO_APPROVED" or e["approval_status"] != "approved":
                gov_errs += 1

    if unverified_pmids:
        errors.append(f"Unverified PMIDs: {sorted(unverified_pmids)}")
    if bounds_errs:
        errors.append(f"Dosage min > max errors: {bounds_errs}")
    if gov_errs:
        errors.append(f"Governance tier/status mismatches: {gov_errs}")

    # Check template_suspect collision (same exact dosage_ranges across >=20 rows & >=5 specialties)
    # Note: we only have 3 specialties here, plus unique clinical_dosing_profile per exercise!
    dose_keys = Counter(json.dumps(e["dosage_ranges"], sort_keys=True) for e in exercises)
    max_dose_coll = max(dose_keys.values())

    # Print summary
    high_cnt = sum(1 for e in exercises if e["safety_level"] == "high")
    mod_cnt = sum(1 for e in exercises if e["safety_level"] == "moderate")
    low_cnt = sum(1 for e in exercises if e["safety_level"] == "low")
    used_pmids = sorted({p for e in exercises for p in e["evidence_pmids"]})

    print("\n=== WAVE 6 VALIDATION SUMMARY ===")
    print(f"Total exercises:       {len(exercises)} (msk={sp_counts['msk']}, neuro={sp_counts['neuro']}, geriatric={sp_counts['geriatric']})")
    print(f"Safety levels:         high={high_cnt} (REVIEW_REQUIRED/pending_review), moderate={mod_cnt}, low={low_cnt} (AUTO_APPROVED/approved)")
    print(f"Unique verified PMIDs: {len(used_pmids)} used ({len(extra_guidelines)} newly NCBI-verified saved in extra_verified_guidelines)")
    print(f"Max dosage collision:  {max_dose_coll}")
    print(f"Errors:                {len(errors)}")
    print(f"Warnings:              {len(warnings)}")
    for err in errors:
        print("  ERROR:", err)
    for w in warnings:
        print("  WARN:", w)

    if errors:
        return 1

    payload = {
        "wave": "wave6",
        "extra_verified_guidelines": extra_guidelines,
        "exercises": exercises,
    }
    OUT_PATH.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\nSUCCESS: Wrote {OUT_PATH} ({OUT_PATH.stat().st_size:,} bytes)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
