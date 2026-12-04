"""Build and strictly validate WAVE 9: Complete Lower-Quarter MSK, Hip, Knee,
Ankle/Foot, Post-Op Ortho & Multi-Planar Sports Atlas (610 exercises).

Output:
  C:\\Users\\Admin\\.gemini\\antigravity\\brain\\a9a2f601-f486-4eda-9c2b-6cf791f1abca\\scratch\\release_v1259\\wave9_msk_lower_ortho_trauma_deep.json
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

BASE = Path(r"C:\Users\Admin\.gemini\antigravity\brain\a9a2f601-f486-4eda-9c2b-6cf791f1abca\scratch")
REL = BASE / "release_v1259"
sys.path.insert(0, str(REL))

from wave9_modules.common import EXTRA_VERIFIED_GUIDELINES, KEEP_ACRONYMS  # noqa: E402
from wave9_modules.data_hip_p1 import build_hip_p1  # noqa: E402
from wave9_modules.data_hip_p2 import build_hip_p2  # noqa: E402
from wave9_modules.data_knee_p1 import build_knee_p1  # noqa: E402
from wave9_modules.data_knee_p2 import build_knee_p2  # noqa: E402
from wave9_modules.data_foot_p1 import build_foot_p1  # noqa: E402
from wave9_modules.data_foot_p2 import build_foot_p2  # noqa: E402
from wave9_modules.data_sports_p1 import build_sports_p1  # noqa: E402
from wave9_modules.data_sports_p2 import build_sports_p2  # noqa: E402

STOP_WORDS = {
    "a", "an", "the", "and", "or", "of", "for", "in", "on", "to", "with", "at", "by",
    "from", "into", "over", "under", "without", "vs", "via", "per", "up", "down",
    "off", "out", "no", "non", "pre", "post", "stage", "phase", "week", "weeks",
    "set", "sets", "drill", "protocol", "exercise", "progression", "training",
    "rehab", "control", "hold", "program", "circuit", "prep", "level",
}

_UZ_BAD_APOS = re.compile(r"['`’]")
_UZ_OG_BAD = re.compile(r"[oOgG]['`’\u02bc]")
_CYR = re.compile(r"[А-Яа-яЁёЎўҚқҒғҲҳ]")
_LATIN_WORD = re.compile(r"\b[A-Za-z]{2,}\b")
_RU_NEG = re.compile(r"\b(не\w*|нет|ни\w*|без\w*|нельзя|избега\w*|запре[щт]\w*|исключ\w*|прекрат\w*|останов\w*|противопоказ\w*|нестабил\w*|остр\w*)", re.I)
_UZL_NEG = re.compile(r"\b(yoʻq|emas|mumkin\s+emas|taqiqlan\w*|toʻxtat\w*|saqlan\w*|qoch\w*|chekla\w*|beqaror|oʻtkir|qarshi\s+koʻrsatma|qilmang|bajarma\w*|oshmang|buzmang|yoʻl\s+qoʻymang)\b", re.I)
_UZC_NEG = re.compile(r"\b(йўқ|эмас|мумкин\s+эмас|тақиқлан\w*|тўхтат\w*|сақлан\w*|қоч\w*|чекла\w*|беқарор|ўткир|қарши\s+кўрсатма|қилманг|бажарма\w*|ошманг|бузманг|йўл\s+қўйманг)\b", re.I)

ALLOWED_LATIN_IN_CYRL = KEEP_ACRONYMS | {
    "ACLR", "ITB", "KOPS", "LSI", "RFD", "RNT", "WBLT", "ATFL", "FADIR", "FHB",
    "VO2max", "Concept2", "BOSU", "TRX", "SSB", "CAM", "EvenUp", "BPTB", "TFL",
    "CCW", "CW", "alt", "fwd", "dir", "dirs", "deg", "sec", "min", "bpm", "spm",
    "rpm", "yd", "bal", "pos", "ant", "ext", "MTP", "PFJ", "UKA", "TKA", "THA",
    "PAO", "TTO", "MPFL", "PCL", "PLC", "ACL", "MCL", "LCL", "ORIF", "NWB",
    "TDWB", "PWB", "FWB", "WBAT", "DVT", "GTPS", "FAI", "PFP", "PFPS", "PTTD",
    "MTSS", "CAI", "SEBT", "HSR", "BFR", "NMES", "TKE", "SAQ", "SLR", "VMO",
    "FHL", "FDL", "RDL", "CMJ", "COD", "RTS", "OKC", "CKC", "MVC", "RSI", "LOP",
    "APTA", "JOSPT", "ESSKA", "ASIS", "PSIS", "SIJ", "RM", "1RM", "6RM", "8RM",
    "10RM", "12RM", "15RM", "RPE", "NRS", "ROM", "AROM", "PROM", "AFO", "ADLs",
    "ADL", "BW", "ms", "cm", "mm", "kg", "km", "DF", "PF", "INV", "EV", "IR",
    "ER", "OA", "ICD", "A-Z", "A-skip", "B-skip", "A-march", "L-drill", "T-test",
    "Y-balance", "Y-test", "J-sign", "B-stance", "C-2", "I-II", "I-III", "II-III",
    "III-IV", "ms", "Hz", "sm",
}


def norm_name(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", (s or "").lower()).strip()


def content_tokens(s: str) -> set[str]:
    toks = [t for t in norm_name(s).split() if t and t not in STOP_WORDS and not t.isdigit()]
    return set(toks)


def jaccard(a: set[str], b: set[str]) -> float:
    if not a or not b:
        return 0.0
    return len(a & b) / len(a | b)


def load_verified_pmids() -> set[str]:
    pmids: set[str] = set()
    for fn in ("verified_evidence_part1_neuro_cardiopulm.json", "verified_evidence_part2_msk_specialties.json"):
        with open(BASE / fn, encoding="utf-8") as fh:
            data = json.load(fh)
        for d in data.get("domains", []):
            for g in d.get("guidelines", []):
                if g.get("pmid"):
                    pmids.add(str(g["pmid"]).strip())
    for g in EXTRA_VERIFIED_GUIDELINES:
        pmids.add(str(g["pmid"]).strip())
    return pmids


def load_existing_corpus() -> tuple[list[tuple[str, str, str]], set[str]]:
    """Returns list of (source, specialty, canonical_name) and set of canonical production specialties."""
    corpus: list[tuple[str, str, str]] = []
    valid_specialties: set[str] = set()

    # 1. Production DB baseline (all 2,461 rows)
    db_path = BASE / "live_prod_baseline" / "db" / "prod_exercise_library.jsonl.gz"
    with gzip.open(db_path, "rt", encoding="utf-8") as fh:
        for line in fh:
            r = json.loads(line)
            sp = r.get("specialty") or ""
            if sp:
                valid_specialties.add(sp)
            corpus.append(("prod_db", sp, r.get("canonical_name") or ""))

    # 2. Authored new exercises part1 & part2
    for fn in ("authored_new_exercises_part1.json", "authored_new_exercises_part2.json"):
        p = REL / fn
        if p.exists():
            with open(p, encoding="utf-8") as fh:
                arr = json.load(fh)
            for r in arr:
                corpus.append((fn, r.get("specialty") or "", r.get("canonical_name") or ""))

    # 3. Any other wave*.json files in release_v1259 (excluding wave9 itself and extra pmid manifests)
    for p in sorted(glob.glob(str(REL / "wave*.json"))):
        bn = os.path.basename(p)
        if bn == "wave9_msk_lower_ortho_trauma_deep.json" or "extra" in bn or "pmid" in bn:
            continue
        try:
            with open(p, encoding="utf-8") as fh:
                d = json.load(fh)
            exs = d.get("exercises", d) if isinstance(d, dict) else d
            if isinstance(exs, list):
                for r in exs:
                    if isinstance(r, dict) and r.get("canonical_name"):
                        corpus.append((bn, r.get("specialty") or "", r.get("canonical_name") or ""))
        except Exception:
            pass

    return corpus, valid_specialties


def main() -> int:
    exercises = (
        build_hip_p1()
        + build_hip_p2()
        + build_knee_p1()
        + build_knee_p2()
        + build_foot_p1()
        + build_foot_p2()
        + build_sports_p1()
        + build_sports_p2()
    )

    verified_pmids = load_verified_pmids()
    existing_corpus, valid_specialties = load_existing_corpus()

    errors: list[str] = []
    warnings: list[str] = []

    # 1. Count & specialty distribution check
    if len(exercises) != 610:
        errors.append(f"Expected 610 exercises, got {len(exercises)}")

    spec_counts = Counter(e["specialty"] for e in exercises)
    if spec_counts.get("msk") != 480 or spec_counts.get("sports") != 130 or set(spec_counts.keys()) != {"msk", "sports"}:
        errors.append(f"Unexpected specialty counts: {dict(spec_counts)} (expected msk=480, sports=130)")

    for e in exercises:
        if e["specialty"] not in valid_specialties:
            errors.append(f"Invalid specialty {e['specialty']} on {e['exercise_id']}")

    # 2. Unique IDs & prefixes
    ids = [e["exercise_id"] for e in exercises]
    if len(ids) != len(set(ids)):
        dups = [k for k, v in Counter(ids).items() if v > 1]
        errors.append(f"Duplicate exercise_ids: {dups}")

    valid_prefixes = ("V1259_W9_HIP_", "V1259_W9_KNEE_", "V1259_W9_FOOT_", "V1259_W9_SPORT_")
    bad_pref = [i for i in ids if not i.startswith(valid_prefixes)]
    if bad_pref:
        errors.append(f"Invalid ID prefixes: {bad_pref[:5]}")

    # 3. Deduplication against prod DB + authored + other waves (exact & Jaccard >= 0.65)
    existing_by_spec: dict[str, list[tuple[str, str, str, set[str]]]] = defaultdict(list)
    for src, sp, cname in existing_corpus:
        nn = norm_name(cname)
        existing_by_spec[sp].append((src, cname, nn, content_tokens(cname)))

    ext_exact_hits = []
    ext_jacc_hits = []
    for e in exercises:
        sp = e["specialty"]
        nn = norm_name(e["canonical_name"])
        toks = content_tokens(e["canonical_name"])
        for src, ocname, onn, otoks in existing_by_spec.get(sp, []):
            if nn == onn:
                ext_exact_hits.append((e["exercise_id"], e["canonical_name"], src, ocname))
            else:
                j = jaccard(toks, otoks)
                if j >= 0.65:
                    ext_jacc_hits.append((round(j, 3), e["exercise_id"], e["canonical_name"], src, ocname))

    if ext_exact_hits:
        errors.append(f"External exact canonical_name duplicates ({len(ext_exact_hits)}): {ext_exact_hits[:5]}")
    if ext_jacc_hits:
        errors.append(f"External same-specialty Jaccard >=0.65 collisions ({len(ext_jacc_hits)}):")
        for h in ext_jacc_hits[:15]:
            errors.append(f"   J={h[0]} | {h[1]} '{h[2]}'  <-->  [{h[3]}] '{h[4]}'")

    # 4. Intra-batch exact & Jaccard >= 0.65 check
    intra_exact = []
    intra_jacc = []
    by_sp_batch: dict[str, list[tuple[str, str, str, set[str]]]] = defaultdict(list)
    for e in exercises:
        by_sp_batch[e["specialty"]].append((
            e["exercise_id"], e["canonical_name"], norm_name(e["canonical_name"]), content_tokens(e["canonical_name"])
        ))
    for sp, items in by_sp_batch.items():
        n = len(items)
        for i in range(n):
            id1, n1, nn1, t1 = items[i]
            for j_idx in range(i + 1, n):
                id2, n2, nn2, t2 = items[j_idx]
                if nn1 == nn2:
                    intra_exact.append((id1, id2, n1))
                else:
                    sc = jaccard(t1, t2)
                    if sc >= 0.65:
                        intra_jacc.append((round(sc, 3), id1, n1, id2, n2))

    if intra_exact:
        errors.append(f"Intra-batch exact duplicates ({len(intra_exact)}): {intra_exact[:5]}")
    if intra_jacc:
        errors.append(f"Intra-batch same-specialty Jaccard >=0.65 collisions ({len(intra_jacc)}):")
        for h in intra_jacc[:20]:
            errors.append(f"   J={h[0]} | {h[1]} '{h[2]}'  <-->  {h[3]} '{h[4]}'")

    # 5. Evidence PMIDs, 4-language completeness, Uzbek orthography, Cyrillic purity, governance, dosage
    unverified_pmids = set()
    missing_4l = 0
    uz_apos_err = []
    uz_cyr_leak = []
    cyrl_latin_leak = []
    gov_err = []
    dosage_err = []
    neg_err = 0

    for e in exercises:
        eid = e["exercise_id"]
        # PMIDs
        pmids = e.get("evidence_pmids") or []
        if not pmids:
            errors.append(f"Missing evidence_pmids on {eid}")
        for pm in pmids:
            pms = str(pm).strip()
            if not pms.isdigit() or pms not in verified_pmids:
                unverified_pmids.add(pms)

        # Governance
        sl = e.get("safety_level")
        if sl == "high":
            if e.get("governance_tier") != "REVIEW_REQUIRED" or e.get("approval_status") != "pending_review":
                gov_err.append(eid)
        else:
            if e.get("governance_tier") != "AUTO_APPROVED" or e.get("approval_status") != "approved":
                gov_err.append(eid)

        # Dosage bounds
        dr = e.get("dosage_ranges") or {}
        for lo_k, hi_k in (("sets_min", "sets_max"), ("reps_min", "reps_max")):
            lo, hi = dr.get(lo_k), dr.get(hi_k)
            if isinstance(lo, (int, float)) and isinstance(hi, (int, float)) and lo > hi:
                dosage_err.append((eid, lo_k, lo, hi))

        # 4-language checks
        dn = e.get("display_name") or {}
        ins = e.get("instructions") or {}
        pr = e.get("progression_4l") or {}
        sc4 = e.get("stop_criteria_4l") or {}

        for blk_name, blk, req_keys in [
            ("display_name", dn, ("en", "ru", "uz", "uz-Latn", "uz-Cyrl")),
            ("instructions", ins, ("en", "ru", "uz", "uz-Latn", "uz-Cyrl")),
            ("progression_4l", pr, ("en", "ru", "uz-Latn", "uz-Cyrl")),
            ("stop_criteria_4l", sc4, ("en", "ru", "uz-Latn", "uz-Cyrl")),
        ]:
            for k in req_keys:
                v = blk.get(k)
                txt = " ".join(v) if isinstance(v, list) else str(v or "")
                if not txt.strip():
                    missing_4l += 1
                if k in ("uz", "uz-Latn"):
                    if _UZ_BAD_APOS.search(txt) or _UZ_OG_BAD.search(txt):
                        uz_apos_err.append((eid, blk_name, k, txt[:90]))
                    if _CYR.search(txt):
                        uz_cyr_leak.append((eid, blk_name, k, txt[:90]))
                if k == "uz-Cyrl":
                    for m in _LATIN_WORD.findall(txt):
                        if m not in ALLOWED_LATIN_IN_CYRL and not re.fullmatch(r"[A-Z]{2,6}\d?", m):
                            cyrl_latin_leak.append((eid, blk_name, m))

        # Negation polarity parity in stop_criteria_4l
        ru_s = " ".join(sc4.get("ru") or [])
        ul_s = " ".join(sc4.get("uz-Latn") or [])
        uc_s = " ".join(sc4.get("uz-Cyrl") or [])
        if not (_RU_NEG.search(ru_s) and _UZL_NEG.search(ul_s) and _UZC_NEG.search(uc_s)):
            neg_err += 1

    if unverified_pmids:
        errors.append(f"Unverified PMIDs ({len(unverified_pmids)}): {sorted(unverified_pmids)}")
    if missing_4l:
        errors.append(f"Missing 4-language fields: {missing_4l}")
    if uz_apos_err:
        errors.append(f"Uzbek Latin apostrophe errors ({len(uz_apos_err)}): {uz_apos_err[:5]}")
    if uz_cyr_leak:
        errors.append(f"Cyrillic leaks in uz-Latn ({len(uz_cyr_leak)}): {uz_cyr_leak[:5]}")
    if cyrl_latin_leak:
        errors.append(f"Non-acronym Latin/English leaks in uz-Cyrl ({len(cyrl_latin_leak)}): {cyrl_latin_leak[:15]}")
    if gov_err:
        errors.append(f"Governance violations ({len(gov_err)}): {gov_err[:10]}")
    if dosage_err:
        errors.append(f"Dosage min>max errors ({len(dosage_err)}): {dosage_err[:5]}")
    if neg_err:
        errors.append(f"Negation polarity errors in stop_criteria_4l: {neg_err}")

    # Report summary
    print("=== WAVE 9 VALIDATION REPORT ===")
    print(f"Total exercises built      : {len(exercises)}")
    print(f"Specialty counts           : {dict(spec_counts)}")
    print(f"Safety levels              : {dict(Counter(e['safety_level'] for e in exercises))}")
    print(f"Governance tiers           : {dict(Counter(e['governance_tier'] for e in exercises))}")
    print(f"Approval statuses          : {dict(Counter(e['approval_status'] for e in exercises))}")
    print(f"Distinct subcategories     : {len({e['subcategory'] for e in exercises})}")
    print(f"Extra verified guidelines  : {len(EXTRA_VERIFIED_GUIDELINES)}")
    print(f"Distinct PMIDs cited       : {len({p for e in exercises for p in e['evidence_pmids']})}")
    print(f"Existing corpus checked    : {len(existing_corpus)} rows")
    print(f"External exact collisions  : {len(ext_exact_hits)}")
    print(f"External Jaccard>=0.65     : {len(ext_jacc_hits)}")
    print(f"Intra-batch exact dups     : {len(intra_exact)}")
    print(f"Intra-batch Jaccard>=0.65  : {len(intra_jacc)}")
    print(f"Missing 4L fields          : {missing_4l}")
    print(f"Uzbek apostrophe errors    : {len(uz_apos_err)}")
    print(f"Cyrillic in uz-Latn        : {len(uz_cyr_leak)}")
    print(f"English leaks in uz-Cyrl   : {len(cyrl_latin_leak)}")
    print(f"Unverified PMIDs           : {len(unverified_pmids)}")
    print(f"Governance errors          : {len(gov_err)}")

    if errors:
        print("\n!!! VALIDATION FAILED !!!")
        for er in errors:
            print("  ERROR:", er)
        return 1

    out_path = REL / "wave9_msk_lower_ortho_trauma_deep.json"
    payload = {
        "wave": "wave9",
        "extra_verified_guidelines": EXTRA_VERIFIED_GUIDELINES,
        "exercises": exercises,
    }
    with open(out_path, "w", encoding="utf-8") as fh:
        json.dump(payload, fh, ensure_ascii=False, indent=2)

    print(f"\nSUCCESS: Wrote {len(exercises)} validated exercises to {out_path} ({out_path.stat().st_size:,} bytes)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
