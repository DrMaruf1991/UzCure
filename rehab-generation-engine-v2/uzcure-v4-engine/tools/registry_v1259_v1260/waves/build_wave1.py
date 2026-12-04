"""Build & deterministically validate Wave 1 (560 genuinely clinically distinct Neuro/TBI/SCI/Vestibular/Cognitive/SLP exercises)."""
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
OUT_PATH = REL / "wave1_neuro_trauma_sci.json"

if str(REL) not in sys.path:
    sys.path.insert(0, str(REL))

from wave1_data.common import EXTRA_VERIFIED_GUIDELINES
from wave1_data import (
    neuro_stroke_part1,
    neuro_stroke_ll_tbi,
    neuro_pd_ms_pns_nmd,
    sci_catalog,
    vestibular_catalog,
    cog_slp,
)

ALLOWED_SPECIALTIES = {
    "neuro",
    "spinal_cord_injury",
    "vestibular",
    "cognitive_rehab",
    "speech_language",
}

_STOPWORDS = {
    "a", "an", "and", "or", "the", "of", "in", "on", "to", "for", "with", "at", "by",
    "from", "into", "over", "under", "via", "through", "training", "exercise", "drill",
    "practice", "protocol", "program", "rehabilitation", "therapy", "method", "task",
}

_UZ_BAD_APOS = re.compile(r"['`’]")
_UZ_OG_BAD = re.compile(r"[oOgG]['`’ʼ]")
_CYR_RE = re.compile(r"[А-Яа-яЁёЎўҚқҒғҲҳ]")
_LAT_WORD_RE = re.compile(r"\b[A-Za-z]{4,}\b")

_ALLOWED_LATIN_IN_CYRL_OR_RU = {
    "SpO2", "HRmax", "mmHg", "cmH2O", "BPPV", "PPPD", "EDSS", "GBS", "CIDP", "CIPN",
    "FSHD", "KAFO", "mCIMT", "CIMT", "LSVT", "LOUD", "VNeST", "CART", "ORLA", "ARCS",
    "PACE", "DTTC", "SOVT", "PQRST", "CTSIB", "Borg", "PASAT", "HIIT", "ISCoS", "INCOG",
    "APTA", "ASHA", "NMSS", "EMST", "NMES", "Trendelenburg", "Airex", "SkiErg", "Concept2",
    "Parkinson", "Parkinsons", "Uhthoff", "Valsalva", "Frenkel", "Stroop", "Corsi",
    "Romberg", "Buffalo", "Epley", "Semont", "Gufoni", "Casani", "Zuma", "Vannucchi",
    "Yacovino", "Dix", "Hallpike", "Brock", "Pilates", "Nordic", "Swiss", "Rosenbek",
    "Kagan", "Ramig", "Kohs", "back", "step", "STOP", "GO", "TURN", "BIG", "PWR",
}


def norm_name(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", (s or "").lower()).strip()


def content_words(s: str) -> set[str]:
    toks = re.findall(r"[a-z0-9]+", (s or "").lower())
    return {t for t in toks if len(t) > 1 and t not in _STOPWORDS}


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


def load_existing_catalogs() -> tuple[list[dict], list[dict]]:
    with gzip.open(DB_PATH, "rt", encoding="utf-8") as f:
        db_rows = [json.loads(ln) for ln in f if ln.strip()]
    v1259_inputs = []
    for fn in ("new_ex_input_part1.json", "new_ex_input_part2.json"):
        fp = REL / fn
        if fp.exists():
            v1259_inputs.extend(json.loads(fp.read_text(encoding="utf-8")))
    return db_rows, v1259_inputs


def main() -> int:
    exercises: list[dict] = []
    exercises.extend(neuro_stroke_part1.build_exercises())
    exercises.extend(neuro_stroke_ll_tbi.build_exercises())
    exercises.extend(neuro_pd_ms_pns_nmd.build_exercises())
    exercises.extend(sci_catalog.build_exercises())
    exercises.extend(vestibular_catalog.build_exercises())
    exercises.extend(cog_slp.build_exercises())

    db_rows, v1259_inputs = load_existing_catalogs()
    verified_pmids = load_verified_pmids()

    errors: list[str] = []
    warnings: list[str] = []

    # 1. Count & specialty checks
    sp_counts = Counter(e["specialty"] for e in exercises)
    expected = {
        "neuro": 320,
        "spinal_cord_injury": 90,
        "vestibular": 65,
        "cognitive_rehab": 45,
        "speech_language": 40,
    }
    if len(exercises) != 560:
        errors.append(f"Total count mismatch: got {len(exercises)}, expected 560")
    for sp, exp_n in expected.items():
        if sp_counts[sp] != exp_n:
            errors.append(f"Specialty {sp} count mismatch: got {sp_counts[sp]}, expected {exp_n}")
    bad_sp = set(sp_counts.keys()) - ALLOWED_SPECIALTIES
    if bad_sp:
        errors.append(f"Invalid specialties detected: {bad_sp}")

    # 2. Unique IDs against DB + intra-batch
    db_ids = {r.get("exercise_id", "").upper() for r in db_rows}
    seen_ids: set[str] = set()
    for e in exercises:
        eid = e["exercise_id"]
        if eid in seen_ids:
            errors.append(f"Duplicate exercise_id in Wave 1: {eid}")
        if eid in db_ids:
            errors.append(f"exercise_id collides with live DB: {eid}")
        seen_ids.add(eid)

    # 3. Exact canonical_name & Jaccard >= 0.65 deduplication against DB, v1259 inputs, and intra-batch
    existing_by_sp: dict[str, list[tuple[str, str, set[str]]]] = defaultdict(list)
    existing_all_norm: set[str] = set()
    for r in db_rows:
        sp = (r.get("specialty") or "").lower()
        nm = r.get("canonical_name") or ""
        nn = norm_name(nm)
        existing_all_norm.add(nn)
        existing_by_sp[sp].append((f"DB:{r.get('exercise_id')}", nm, content_words(nm)))
    for r in v1259_inputs:
        sp = (r.get("specialty") or "").lower()
        nm = r.get("canonical_name") or ""
        nn = norm_name(nm)
        existing_all_norm.add(nn)
        existing_by_sp[sp].append((f"V1259:{r.get('proposed_id')}", nm, content_words(nm)))

    batch_by_sp: dict[str, list[tuple[str, str, set[str]]]] = defaultdict(list)
    batch_norm: set[str] = set()
    jaccard_hits: list[str] = []

    for e in exercises:
        eid = e["exercise_id"]
        sp = e["specialty"]
        nm = e["canonical_name"]
        nn = norm_name(nm)
        cw = content_words(nm)

        if nn in existing_all_norm:
            errors.append(f"Exact canonical_name collision with existing DB/v1259: {eid} -> '{nm}'")
        if nn in batch_norm:
            errors.append(f"Exact canonical_name duplicate within Wave 1: {eid} -> '{nm}'")
        batch_norm.add(nn)

        for ref_id, ref_nm, ref_cw in existing_by_sp.get(sp, []):
            j = jaccard(cw, ref_cw)
            if j >= 0.65:
                jaccard_hits.append(f"DB/V1259 Jaccard={j:.2f}: {eid} '{nm}' vs {ref_id} '{ref_nm}'")

        for ref_id, ref_nm, ref_cw in batch_by_sp[sp]:
            j = jaccard(cw, ref_cw)
            if j >= 0.65:
                jaccard_hits.append(f"INTRA Jaccard={j:.2f}: {eid} '{nm}' vs {ref_id} '{ref_nm}'")

        batch_by_sp[sp].append((eid, nm, cw))

    if jaccard_hits:
        errors.append(f"Jaccard >= 0.65 collisions detected ({len(jaccard_hits)}):\n  " + "\n  ".join(jaccard_hits[:25]))

    # 4. 4-language completeness, Uzbek orthography, Cyrillic/Russian purity, instruction richness
    min_len = defaultdict(lambda: 9999)
    max_len = defaultdict(int)
    uz_apos_errs = []
    uz_cyr_leaks = []
    cyr_lat_leaks = []
    ru_lat_leaks = []
    short_instr = []

    for e in exercises:
        eid = e["exercise_id"]
        dn = e.get("display_name") or {}
        ins = e.get("instructions") or {}

        for k in ("en", "ru", "uz", "uz-Latn", "uz-Cyrl"):
            if not (dn.get(k) or "").strip():
                errors.append(f"Missing display_name[{k}] on {eid}")
        if dn.get("uz") != dn.get("uz-Latn"):
            errors.append(f"display_name uz != uz-Latn on {eid}")

        for k in ("en", "ru", "uz-Latn", "uz-Cyrl"):
            txt = (ins.get(k) or "").strip()
            if not txt:
                errors.append(f"Missing instructions[{k}] on {eid}")
                continue
            min_len[k] = min(min_len[k], len(txt))
            max_len[k] = max(max_len[k], len(txt))
            if len(txt) < 160:
                short_instr.append(f"{eid}[{k}] len={len(txt)}")

        # Strict Uzbek Latin checks (display_name + instructions)
        for fld_name, txt in [("dn.uz", dn.get("uz", "")), ("dn.uz-Latn", dn.get("uz-Latn", "")), ("ins.uz-Latn", ins.get("uz-Latn", ""))]:
            if _UZ_BAD_APOS.search(txt) or _UZ_OG_BAD.search(txt):
                uz_apos_errs.append(f"{eid}.{fld_name}: {txt[:80]}")
            if _CYR_RE.search(txt):
                uz_cyr_leaks.append(f"{eid}.{fld_name}: {txt[:80]}")

        # Uzbek Cyrillic English prose leak check
        for fld_name, txt in [("dn.uz-Cyrl", dn.get("uz-Cyrl", "")), ("ins.uz-Cyrl", ins.get("uz-Cyrl", ""))]:
            for w in _LAT_WORD_RE.findall(txt):
                if w not in _ALLOWED_LATIN_IN_CYRL_OR_RU:
                    cyr_lat_leaks.append(f"{eid}.{fld_name} word='{w}'")

        # Russian English prose leak check
        for fld_name, txt in [("dn.ru", dn.get("ru", "")), ("ins.ru", ins.get("ru", ""))]:
            for w in _LAT_WORD_RE.findall(txt):
                if w not in _ALLOWED_LATIN_IN_CYRL_OR_RU:
                    ru_lat_leaks.append(f"{eid}.{fld_name} word='{w}'")

    if uz_apos_errs:
        errors.append(f"Uzbek Latin apostrophe errors ({len(uz_apos_errs)}): {uz_apos_errs[:10]}")
    if uz_cyr_leaks:
        errors.append(f"Cyrillic leaks in uz-Latn ({len(uz_cyr_leaks)}): {uz_cyr_leaks[:10]}")
    if cyr_lat_leaks:
        errors.append(f"Latin prose leaks in uz-Cyrl ({len(cyr_lat_leaks)}): {cyr_lat_leaks[:15]}")
    if ru_lat_leaks:
        errors.append(f"Latin prose leaks in ru ({len(ru_lat_leaks)}): {ru_lat_leaks[:15]}")
    if short_instr:
        warnings.append(f"Instructions < 160 chars ({len(short_instr)}): {short_instr[:10]}")

    # 5. Evidence PMIDs, Governance & Dosage bounds
    unverified_pmids = set()
    dose_counter = Counter()
    dose_sps = defaultdict(set)
    high_risk_count = 0
    auto_approved_count = 0

    for e in exercises:
        eid = e["exercise_id"]
        pmids = e.get("evidence_pmids") or []
        if not pmids:
            errors.append(f"Missing evidence_pmids on {eid}")
        for pm in pmids:
            pms = str(pm).strip()
            if not pms.isdigit() or pms not in verified_pmids:
                unverified_pmids.add(pms)

        if e["safety_level"] == "high":
            high_risk_count += 1
            if e["governance_tier"] != "REVIEW_REQUIRED" or e["approval_status"] != "pending_review":
                errors.append(f"High-risk governance violation on {eid}")
        else:
            auto_approved_count += 1
            if e["governance_tier"] != "AUTO_APPROVED" or e["approval_status"] != "approved":
                errors.append(f"Standard governance violation on {eid}")

        dr = e.get("dosage_ranges") or {}
        for lo_k, hi_k in (("sets_min", "sets_max"), ("reps_min", "reps_max"), ("duration_min", "duration_max"), ("hold_min", "hold_max"), ("rpe_min", "rpe_max")):
            lo, hi = dr.get(lo_k), dr.get(hi_k)
            if isinstance(lo, (int, float)) and isinstance(hi, (int, float)) and lo > hi:
                errors.append(f"Dosage min > max on {eid} ({lo_k}={lo} > {hi_k}={hi})")
        dk = json.dumps(dr, sort_keys=True)
        dose_counter[dk] += 1
        dose_sps[dk].add(e["specialty"])

    if unverified_pmids:
        errors.append(f"Unverified PMIDs detected: {sorted(unverified_pmids)}")
    template_suspects = sum(cnt for k, cnt in dose_counter.items() if cnt >= 20 and len(dose_sps[k]) >= 5)
    if template_suspects:
        errors.append(f"template_suspect dosage collisions: {template_suspects}")

    # Write output JSON
    payload = {
        "wave": "wave1",
        "extra_verified_guidelines": EXTRA_VERIFIED_GUIDELINES,
        "exercises": exercises,
    }
    OUT_PATH.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")

    summary = {
        "ok": len(errors) == 0,
        "total_exercises": len(exercises),
        "specialty_counts": dict(sp_counts),
        "auto_approved": auto_approved_count,
        "review_required_high_risk": high_risk_count,
        "extra_verified_guidelines": len(EXTRA_VERIFIED_GUIDELINES),
        "unique_pmids_used": len({p for e in exercises for p in e["evidence_pmids"]}),
        "instruction_len_min": dict(min_len),
        "instruction_len_max": dict(max_len),
        "template_suspects": template_suspects,
        "errors_count": len(errors),
        "warnings_count": len(warnings),
    }
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    if warnings:
        print("\nWARNINGS:")
        for w in warnings:
            print(" -", w)
    if errors:
        print("\nERRORS:")
        for err in errors:
            print(" -", err)
        return 1
    print(f"\nSUCCESS: Wrote {len(exercises)} validated exercises to {OUT_PATH}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
