"""Build and strictly validate Wave 14 (590 clinically distinct exercises across 13 specialties)."""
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
OUT_PATH = REL / "wave14_pelvic_amp_burns_sci_ot_sensory_deep.json"

sys.path.insert(0, str(REL / "wave14_parts"))

from w14_common import EXTRA_VERIFIED_GUIDELINES, _PRESERVE_TOKENS  # noqa: E402
from w14_womens_health import build_womens_health  # noqa: E402
from w14_male_sexuality import build_male_sexuality  # noqa: E402
from w14_amputee import build_amputee  # noqa: E402
from w14_burns import build_burns  # noqa: E402
from w14_sci_wheelchair import build_sci_wheelchair  # noqa: E402
from w14_ot_voc import build_ot_voc  # noqa: E402
from w14_assist_sensory_psy import build_assist_sensory_psy  # noqa: E402

STOPWORDS = {
    "a", "an", "the", "and", "or", "of", "for", "in", "on", "to", "with", "without",
    "at", "by", "from", "into", "over", "under", "via", "after", "before", "during",
    "exercise", "training", "program", "drill", "protocol", "practice", "routine",
    "technique", "strategy", "progression", "rehabilitation", "conditioning",
}

ALLOWED_W14_SPECS = {
    "womens_health", "pelvic_health_male", "sexuality_fertility",
    "amputee_prosthetic", "burns", "spinal_cord_injury", "wheelchair_seating",
    "occupational", "vocational_community", "assistive_orthotic",
    "low_vision", "hearing_auditory", "mental_psychosocial",
}

_UZ_BAD_APOS = re.compile(r"[oOgG]['`’ʼ]|(?<=[A-Za-z\u02bb])['`’](?=[A-Za-z])")
_CYR_RE = re.compile(r"[А-Яа-яЁёЎўҚқҒғҲҳ]")
_LATIN_WORD_RE = re.compile(r"[A-Za-z][A-Za-z0-9]{2,}")
_ALLOWED_LATIN_UPPER = {t.lower() for t in _PRESERVE_TOKENS} | {
    "upf", "spf", "cdrs", "psi", "ada", "wc19", "iso", "act", "vo2", "vo2peak",
    "map", "hr", "hrr", "1rm", "spm", "cpg", "mpa", "pra", "pra", "prafo", "grafo",
    "sco", "rgo", "gmi", "ocr", "aps", "cbt", "ivc", "dvt", "cmc", "pem", "colles",
    "motomed", "airex", "coban", "miami", "aspen", "genium", "rheo", "peli", "fresnel",
    "talkback", "voiceover", "fl", "uhthoff", "hoyer", "fowler", "valgus", "vancouver",
    "kegel", "knack", "dycem", "mcgill", "thomas", "lofstrand", "jewett", "jacobson",
    "pomodoro", "valsalva", "borg", "roho", "pm", "am", "c-leg", "fresnel", "pin",
    "led", "leds", "sos", "hr", "sec", "min", "deg",
}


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
    pmids: set[str] = {str(g["pmid"]).strip() for g in EXTRA_VERIFIED_GUIDELINES}
    for fn in ["verified_evidence_part1_neuro_cardiopulm.json", "verified_evidence_part2_msk_specialties.json"]:
        ev = json.load(open(BASE / fn, encoding="utf-8"))
        doms = ev.get("domains", {})
        vals = doms.values() if isinstance(doms, dict) else doms
        for d in vals:
            if isinstance(d, dict):
                for g in d.get("guidelines", []):
                    if g.get("pmid"):
                        pmids.add(str(g["pmid"]).strip())
                for sp in d.get("supporting_pmids", []):
                    pmids.add(str(sp).strip())
    return pmids


def load_existing_exercises() -> tuple[list[dict], set[str]]:
    existing: list[dict] = []
    prod_specs: set[str] = set()
    prod_path = BASE / "live_prod_baseline" / "db" / "prod_exercise_library.jsonl.gz"
    with gzip.open(prod_path, "rt", encoding="utf-8") as fh:
        for line in fh:
            if line.strip():
                r = json.loads(line)
                existing.append({"source": "PROD_DB", "exercise_id": r.get("exercise_id", ""), "specialty": r.get("specialty", ""), "canonical_name": r.get("canonical_name", "")})
                if r.get("specialty"):
                    prod_specs.add(r["specialty"])

    # Load all other wave*.json and authored_new_exercises_*.json in release_v1259
    for pat in ["wave*.json", "authored_new_exercises_*.json"]:
        for fp in sorted(glob.glob(str(REL / pat))):
            p = Path(fp)
            if p.resolve() == OUT_PATH.resolve():
                continue
            try:
                d = json.load(open(p, encoding="utf-8"))
                exs = d["exercises"] if isinstance(d, dict) and "exercises" in d else (d if isinstance(d, list) else [])
                for r in exs:
                    if isinstance(r, dict) and r.get("canonical_name") and r.get("specialty"):
                        existing.append({"source": p.name, "exercise_id": r.get("exercise_id", ""), "specialty": r.get("specialty", ""), "canonical_name": r.get("canonical_name", "")})
            except Exception:
                pass
    return existing, prod_specs


def main() -> int:
    exercises = (
        build_womens_health()
        + build_male_sexuality()
        + build_amputee()
        + build_burns()
        + build_sci_wheelchair()
        + build_ot_voc()
        + build_assist_sensory_psy()
    )

    existing, canonical_37_specs = load_existing_exercises()
    verified_pmids = load_verified_pmids()

    errors: list[str] = []
    jaccard_hits: list[str] = []

    print(f"Assembled Wave 14 exercises: {len(exercises)}")
    if len(exercises) != 590:
        errors.append(f"Expected 590 exercises, got {len(exercises)}")

    # Specialty counts
    spec_counts = Counter(e["specialty"] for e in exercises)
    print("Specialty breakdown:")
    for sp, cnt in sorted(spec_counts.items()):
        print(f"  {sp:24s}: {cnt}")

    # 1. Check IDs & exact names vs existing DB & other waves & within Wave 14
    existing_ids = {r["exercise_id"].upper() for r in existing if r["exercise_id"]}
    existing_exact_global = {norm_name(r["canonical_name"]): r for r in existing}
    existing_by_spec: dict[str, list[tuple[str, set[str], str]]] = defaultdict(list)
    for r in existing:
        existing_by_spec[r["specialty"]].append((r["canonical_name"], content_words(r["canonical_name"]), r["source"]))

    seen_ids: set[str] = set()
    seen_exact: dict[str, str] = {}
    seen_spec_words: dict[str, list[tuple[str, str, set[str]]]] = defaultdict(list)

    uz_apos_err = 0
    uz_cyr_leak = 0
    uzc_latin_leak = 0
    missing_4l = 0
    unverified_pmid_err = 0
    gov_err = 0
    high_risk_count = 0

    for ex in exercises:
        eid = ex["exercise_id"]
        sp = ex["specialty"]
        cn = ex["canonical_name"]
        nn = norm_name(cn)
        cw = content_words(cn)

        # Specialty validity
        if sp not in canonical_37_specs or sp not in ALLOWED_W14_SPECS:
            errors.append(f"Invalid specialty {sp} on {eid}")

        # Duplicate ID check
        if eid in seen_ids:
            errors.append(f"Duplicate Wave 14 exercise_id: {eid}")
        if eid in existing_ids:
            errors.append(f"exercise_id collides with existing DB/wave: {eid}")
        seen_ids.add(eid)

        # Exact name check
        if nn in seen_exact:
            errors.append(f"Duplicate Wave 14 canonical_name: {eid} vs {seen_exact[nn]} ({cn})")
        if nn in existing_exact_global:
            hit = existing_exact_global[nn]
            errors.append(f"Exact canonical_name collision vs {hit['source']} ({hit['specialty']}): {eid} ({cn})")
        seen_exact[nn] = eid

        # Same-specialty Jaccard >= 0.65 vs existing DB/other waves
        for o_name, o_words, o_src in existing_by_spec[sp]:
            j = jaccard(cw, o_words)
            if j >= 0.65:
                jaccard_hits.append(f"EXISTING J={j:.2f} [{sp}] {eid} '{cn}' <-> {o_src} '{o_name}'")

        # Same-specialty Jaccard >= 0.65 within Wave 14
        for prev_id, prev_name, prev_words in seen_spec_words[sp]:
            j = jaccard(cw, prev_words)
            if j >= 0.65:
                jaccard_hits.append(f"INTRA-W14 J={j:.2f} [{sp}] {eid} '{cn}' <-> {prev_id} '{prev_name}'")
        seen_spec_words[sp].append((eid, cn, cw))

        # 4-language completeness & orthography
        dn = ex.get("display_name") or {}
        ins = ex.get("instructions") or {}
        for k in ("en", "ru", "uz", "uz-Latn", "uz-Cyrl"):
            if not (dn.get(k) or "").strip():
                missing_4l += 1
                errors.append(f"Missing display_name[{k}] on {eid}")
        for k in ("en", "ru", "uz-Latn", "uz-Cyrl"):
            if not (ins.get(k) or "").strip():
                missing_4l += 1
                errors.append(f"Missing instructions[{k}] on {eid}")
        for k in ("ru", "uz-Latn", "uz-Cyrl"):
            if (ins.get(k) or "").strip() == (ins.get("en") or "").strip():
                missing_4l += 1
                errors.append(f"Untranslated instructions[{k}] equals EN on {eid}")
            if (dn.get(k) or "").strip() == (dn.get("en") or "").strip():
                missing_4l += 1
                errors.append(f"Untranslated display_name[{k}] equals EN on {eid}")

        for field_name, val in [("dn.uz", dn.get("uz", "")), ("dn.uz-Latn", dn.get("uz-Latn", "")), ("ins.uz-Latn", ins.get("uz-Latn", ""))]:
            if _UZ_BAD_APOS.search(val):
                uz_apos_err += 1
                errors.append(f"Uzbek apostrophe error in {eid} {field_name}: {val[:90]}")
            if _CYR_RE.search(val):
                uz_cyr_leak += 1
                errors.append(f"Cyrillic leak in {eid} {field_name}: {val[:90]}")

        for field_name, val in [("dn.uz-Cyrl", dn.get("uz-Cyrl", "")), ("ins.uz-Cyrl", ins.get("uz-Cyrl", ""))]:
            for m in _LATIN_WORD_RE.finditer(val):
                tok = m.group(0)
                if tok.lower() not in _ALLOWED_LATIN_UPPER:
                    uzc_latin_leak += 1
                    errors.append(f"Latin prose leak '{tok}' in {eid} {field_name}")

        # PMIDs verified
        pmids = ex.get("evidence_pmids") or []
        if not pmids:
            unverified_pmid_err += 1
            errors.append(f"Empty evidence_pmids on {eid}")
        for p in pmids:
            if str(p).strip() not in verified_pmids:
                unverified_pmid_err += 1
                errors.append(f"Unverified PMID '{p}' on {eid}")

        # Governance strict check
        sl = ex.get("safety_level")
        gt = ex.get("governance_tier")
        ast = ex.get("approval_status")
        if sl == "high":
            high_risk_count += 1
            if gt != "REVIEW_REQUIRED" or ast != "pending_review":
                gov_err += 1
                errors.append(f"High-risk governance mismatch on {eid}: {sl}/{gt}/{ast}")
        else:
            if gt != "AUTO_APPROVED" or ast != "approved":
                gov_err += 1
                errors.append(f"Standard governance mismatch on {eid}: {sl}/{gt}/{ast}")

        # Required clinical fields
        for req in ("dosage_ranges", "contraindications", "precautions", "icf_codes", "progression_criteria", "allowed_phases", "applicable_conditions"):
            if not ex.get(req):
                errors.append(f"Missing required field {req} on {eid}")

    print(f"\n=== VALIDATION SUMMARY ===")
    print(f"  Total exercises           : {len(exercises)}")
    print(f"  Existing reference rows   : {len(existing)} (PROD_DB + other waves)")
    print(f"  Verified PMID pool        : {len(verified_pmids)} (incl. {len(EXTRA_VERIFIED_GUIDELINES)} extra live-NCBI W14)")
    print(f"  High-risk REVIEW_REQUIRED : {high_risk_count}")
    print(f"  AUTO_APPROVED             : {len(exercises) - high_risk_count}")
    print(f"  Missing 4-lang fields     : {missing_4l}")
    print(f"  Uzbek apostrophe errors   : {uz_apos_err}")
    print(f"  Cyrillic in uz-Latn       : {uz_cyr_leak}")
    print(f"  Latin leaks in uz-Cyrl    : {uzc_latin_leak}")
    print(f"  Unverified PMIDs          : {unverified_pmid_err}")
    print(f"  Governance errors         : {gov_err}")
    print(f"  Jaccard >= 0.65 hits      : {len(jaccard_hits)}")
    print(f"  Other errors              : {len(errors)}")

    if jaccard_hits:
        print("\n--- JACCARD COLLISIONS ---")
        for h in jaccard_hits[:30]:
            print(" ", h)
    if errors:
        print("\n--- ERRORS ---")
        for e in errors[:40]:
            print(" ", e)

    if errors or jaccard_hits:
        print("\nVALIDATION FAILED — FIX ISSUES BEFORE WRITING FINAL OUTPUT.")
        return 1

    payload = {
        "wave": "wave14",
        "extra_verified_guidelines": EXTRA_VERIFIED_GUIDELINES,
        "exercises": exercises,
    }
    with open(OUT_PATH, "w", encoding="utf-8") as fh:
        json.dump(payload, fh, ensure_ascii=False, indent=2)
    print(f"\nSUCCESS! Wrote {OUT_PATH} ({OUT_PATH.stat().st_size:,} bytes)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
