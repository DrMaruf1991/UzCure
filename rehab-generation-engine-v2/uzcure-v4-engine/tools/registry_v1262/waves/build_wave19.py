"""Wave 19 Builder: Spine, Tendinopathy, Upper/Lower MSK & Hand Therapy (~550 net-new unique clinical exercises)."""
from __future__ import annotations

import json
import re
import sys
from collections import Counter
from pathlib import Path

BASE_DIR = Path(r"C:\Users\Admin\.gemini\antigravity\brain\a9a2f601-f486-4eda-9c2b-6cf791f1abca\scratch\release_v1262")
sys.path.insert(0, str(BASE_DIR))

from v1262_common import (  # noqa: E402
    EQUIP_LOCALIZED,
    FREQ_MAP,
    VALID_SPECIALTIES,
    build_record,
    dedupe_wave_records,
)
from wave19_modules.profiles import DOSAGE_PRESETS, PROFILES  # noqa: E402
from wave19_modules.d1_cervical_thoracic import EXERCISES as D1  # noqa: E402
from wave19_modules.d2_lumbar_sij import EXERCISES as D2  # noqa: E402
from wave19_modules.d3_shoulder_elbow import EXERCISES as D3  # noqa: E402
from wave19_modules.d4_hip_knee_foot import EXERCISES as D4  # noqa: E402
from wave19_modules.d5_hand_wrist import EXERCISES as D5  # noqa: E402

OUT_PATH = BASE_DIR / "wave19_ortho_spine_tendon_hand.json"

CYRILLIC_RE = re.compile(r"[\u0400-\u04FF]")
UZ_CYRL_DEFECT_RE = re.compile(r"(?:[ЁёГгОо][ʻʼ'’‘`´]|°\s*Ц|[\u0400-\u04FF][\u02bb\u02bc][\u0400-\u04FF])")
ICF_RE = re.compile(r"^[bsde]\d{3,5}$")


def collect_uz_strings(obj, target_key: str, acc: list[str]) -> None:
    if isinstance(obj, dict):
        for k, v in obj.items():
            if k == target_key:
                if isinstance(v, str):
                    acc.append(v)
                elif isinstance(v, list):
                    for item in v:
                        if isinstance(item, str):
                            acc.append(item)
                elif isinstance(v, dict):
                    collect_all_strings(v, acc)
            else:
                collect_uz_strings(v, target_key, acc)
    elif isinstance(obj, list):
        for item in obj:
            collect_uz_strings(item, target_key, acc)


def collect_all_strings(obj, acc: list[str]) -> None:
    if isinstance(obj, str):
        acc.append(obj)
    elif isinstance(obj, dict):
        for v in obj.values():
            collect_all_strings(v, acc)
    elif isinstance(obj, list):
        for item in obj:
            collect_all_strings(item, acc)


def main() -> None:
    all_specs = [
        ("D1_cervical_thoracic", D1),
        ("D2_lumbar_sij", D2),
        ("D3_shoulder_elbow", D3),
        ("D4_hip_knee_foot", D4),
        ("D5_hand_wrist", D5),
    ]
    print("Raw domain spec counts:", {name: len(items) for name, items in all_specs})

    records: list[dict] = []
    idx = 0
    for domain_label, items in all_specs:
        for item in items:
            idx += 1
            profile_key, preset_key, diff, phases, eq_codes, names, starts, insts, avoids = item
            prof = PROFILES[profile_key]
            pres = DOSAGE_PRESETS[preset_key]

            name_en, name_ru, name_uzl = names
            start_en, start_ru, start_uzl = starts
            inst_en, inst_ru, inst_uzl = insts
            avoid_en, avoid_ru, avoid_uzl = avoids

            # Validate equipment & frequency before building
            for eq in eq_codes:
                assert eq in EQUIP_LOCALIZED, f"Invalid equipment {eq} in {name_en}"
            assert pres["frequency_key"] in FREQ_MAP, f"Invalid freq {pres['frequency_key']}"
            assert prof["specialty"] in VALID_SPECIALTIES, f"Invalid specialty {prof['specialty']}"
            for icf in prof["icf_codes"]:
                assert ICF_RE.match(icf), f"Invalid ICF code {icf}"

            # Enforce passive safety invariant
            if "passive" in name_en.lower() or preset_key == "passive_glide":
                assert pres["breathing_mode"] == "passive", f"Passive exercise must use passive breathing_mode: {name_en}"

            rec = build_record(
                exercise_id=f"V1262_W19_{idx:03d}",
                canonical_name=name_en,
                name_ru=name_ru,
                name_uz_latn=name_uzl,
                specialty=prof["specialty"],
                category=prof["category"],
                subcategory=prof["subcategory"],
                body_region=prof["body_region"],
                body_system=prof["body_system"],
                applicable_conditions=list(prof["applicable_conditions"]),
                allowed_phases=list(phases),
                icf_codes=list(prof["icf_codes"]),
                evidence_domain="ortho_spine_msk",
                evidence_level=prof["evidence_level"],
                safety_level=prof["safety_level"],
                supervision_level=prof["supervision_level"],
                difficulty_rank=diff,
                equipment_codes=list(eq_codes),
                sets_range=pres["sets_range"],
                reps_range=pres["reps_range"],
                duration_min_range=pres["duration_min_range"],
                hold_sec_range=pres["hold_sec_range"],
                rest_sec=pres["rest_sec"],
                frequency_key=pres["frequency_key"],
                rpe_range=pres["rpe_range"],
                tempo_en=pres["tempo_en"],
                tempo_ru=pres["tempo_ru"],
                tempo_uzl=pres["tempo_uzl"],
                breathing_mode=pres["breathing_mode"],
                inst_en=inst_en,
                inst_ru=inst_ru,
                inst_uzl=inst_uzl,
                start_pos_en=start_en,
                start_pos_ru=start_ru,
                start_pos_uzl=start_uzl,
                avoid_en=avoid_en,
                avoid_ru=avoid_ru,
                avoid_uzl=avoid_uzl,
                contraindications=list(prof["contraindications"]),
                precautions=list(prof["precautions"]),
                ci_ru=prof["ci_ru"],
                ci_uzl=prof["ci_uzl"],
                prec_ru=prof["prec_ru"],
                prec_uzl=prof["prec_uzl"],
                prog_en=prof["prog_en"],
                prog_ru=prof["prog_ru"],
                prog_uzl=prof["prog_uzl"],
                reg_en=prof["reg_en"],
                reg_ru=prof["reg_ru"],
                reg_uzl=prof["reg_uzl"],
                pmid_offset=idx,
            )
            records.append(rec)

    kept = dedupe_wave_records(records, "wave19")

    # Audit every kept record for orthography, Cyrillic bleed, dosage validity, and specialty balance
    uz_latn_cyrillic_hits = []
    uz_cyrl_defect_hits = []
    for r in kept:
        latn_strs: list[str] = []
        collect_uz_strings(r, "uz-Latn", latn_strs)
        collect_uz_strings(r, "uz", latn_strs)
        for s in latn_strs:
            if CYRILLIC_RE.search(s):
                uz_latn_cyrillic_hits.append((r["exercise_id"], s[:80]))

        cyrl_strs: list[str] = []
        collect_uz_strings(r, "uz-Cyrl", cyrl_strs)
        for s in cyrl_strs:
            if UZ_CYRL_DEFECT_RE.search(s):
                uz_cyrl_defect_hits.append((r["exercise_id"], s[:80]))

        dr = r["dosage_ranges"]
        assert dr["sets_min"] <= dr["sets_max"]
        if "rpe_min" in dr and "rpe_max" in dr:
            assert dr["rpe_min"] <= dr["rpe_max"]

    spec_counts = Counter(r["specialty"] for r in kept)
    region_counts = Counter(r["body_region"] for r in kept)
    print(f"Kept specialty counts: {dict(spec_counts)}")
    print(f"Kept body_region counts: {dict(region_counts)}")
    print(f"uz-Latn Cyrillic defects: {len(uz_latn_cyrillic_hits)}")
    print(f"uz-Cyrl orthography defects: {len(uz_cyrl_defect_hits)}")

    if uz_latn_cyrillic_hits:
        print("Sample uz-Latn Cyrillic:", uz_latn_cyrillic_hits[:5])
    if uz_cyrl_defect_hits:
        print("Sample uz-Cyrl defects:", uz_cyrl_defect_hits[:5])

    assert len(uz_latn_cyrillic_hits) == 0, f"Found {len(uz_latn_cyrillic_hits)} Cyrillic chars in uz-Latn!"
    assert len(uz_cyrl_defect_hits) == 0, f"Found {len(uz_cyrl_defect_hits)} uz-Cyrl orthography defects!"
    assert len(kept) >= 480, f"Expected >= 480 net-new unique records, got {len(kept)}"

    OUT_PATH.write_text(json.dumps(kept, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"SUCCESS: wrote {len(kept)} verified unique Wave 19 exercises to {OUT_PATH}")


if __name__ == "__main__":
    main()
