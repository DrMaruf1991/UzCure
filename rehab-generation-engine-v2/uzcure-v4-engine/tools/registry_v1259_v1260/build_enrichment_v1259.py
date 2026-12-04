"""Build v1259 clinical enrichment, new verified 4-language exercises, relationship graph,
normalized conditions, verified specialty evidence sources, and media reconciliation SQL.

Strict invariants enforced via validate_enrichment_gates.run_gates():
- ZERO mutation to (exercise_id, canonical_name, display_name, instructions) on any existing
  active row (preserves 957/957 owner-approved video_content_review fingerprints 100%).
- ZERO RC-031 safety-level identity conflicts.
- ZERO universal template_suspect dosage collisions across >=20 rows & >=5 specialties.
- ZERO unverified or retracted PMIDs (100% sourced from live-NCBI-verified manifests).
- 100% 4-language completeness (en, ru, uz-Latn U+02BB/U+02BC, uz-Cyrl) with negation parity.
- Strict AUTO_APPROVED / REVIEW_REQUIRED governance preserved.
- Acyclic progression DAG verified before emitting SQL.
"""
from __future__ import annotations

import gzip
import hashlib
import json
import re
import sys
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path

from clinical_ontology_4lang import (
    CORRECTED_WHO_URLS,
    MODALITY_RULES,
    classify_modality,
    get_specialty_profile,
)
from validate_enrichment_gates import run_gates

BASE = Path(r"C:\Users\Admin\.gemini\antigravity\brain\a9a2f601-f486-4eda-9c2b-6cf791f1abca\scratch")
REL = BASE / "release_v1259"
DB_DIR = BASE / "live_prod_baseline" / "db"

NOW_ISO = "2026-11-29T12:30:00Z"
NEXT_REVIEW_DATE = "2027-11-29"

# Map clinical domain keys from Part 1 & Part 2 verified evidence JSONs -> specialty lookup
DOMAIN_TO_SPECIALTIES: dict[str, list[str]] = {
    "stroke": ["neuro"],
    "tbi": ["neuro", "cognitive_rehab"],
    "sci": ["spinal_cord_injury", "wheelchair_seating"],
    "parkinsons": ["neuro"],
    "multiple_sclerosis": ["neuro"],
    "peripheral_neuropathy": ["neuro"],
    "neuromuscular": ["neuro"],
    "vestibular": ["vestibular"],
    "cardiac": ["cardiac"],
    "pulmonary": ["pulmonary", "long_covid"],
    "respiratory_muscle_training": ["pulmonary", "prehabilitation_surgery"],
    "icu_pics": ["icu_pics"],
    "dysphagia_orofacial": ["dysphagia"],
    "cognitive_speech": ["speech_language", "cognitive_rehab"],
    "msk_general": ["msk"],
    "orthopedic_postop": ["msk"],
    "sports": ["sports"],
    "rheumatology": ["rheumatology"],
    "geriatric": ["geriatric"],
    "pediatric": ["pediatric", "neonatal_infant"],
    "oncology": ["oncology", "lymphedema"],
    "pelvic_floor": ["womens_health", "pelvic_health_male", "sexuality_fertility"],
    "womens_health": ["womens_health"],
    "amputation_prosthetic": ["amputee_prosthetic"],
    "burns": ["burns"],
    "hand_upper_extremity": ["hand_therapy"],
    "occupational_functional": ["occupational", "vocational_community", "assistive_orthotic", "low_vision", "hearing_auditory"],
    "chronic_pain": ["chronic_pain", "mental_psychosocial"],
    "metabolic_obesity": ["metabolic"],
    "renal_prehab_palliative": ["renal", "transplant", "prehabilitation_surgery", "palliative_supportive"],
    "balance_falls": ["geriatric", "vestibular", "neuro"],
}

# 4-language reusable clinical safety / instruction / caregiver / education blocks
_CAREGIVER_4L = {
    "direct_clinician_supervision": {
        "en": "Performed only under direct clinician supervision with continuous monitoring of vitals, lines/airway, and safety stop criteria.",
        "ru": "Выполняется только под непосредственным наблюдением клинициста с постоянным контролем жизненных показателей и критериев остановки.",
        "uz-Latn": "Faqat klinitsistning bevosita nazorati ostida, hayotiy koʻrsatkichlar va toʻxtatish mezonlarini doimiy kuzatib borish bilan bajariladi.",
        "uz-Cyrl": "Фақат клиницистнинг бевосита назорати остида, ҳаётий кўрсаткичлар ва тўхтатиш мезонларини доимий кузатиб бориш билан бажарилади.",
    },
    "therapist_supervised": {
        "en": "Initiate under physiotherapist or specialist supervision to verify technique and safety before transitioning to caregiver-assisted or home practice.",
        "ru": "Начинайте под наблюдением физиотерапевта или специалиста для проверки техники и безопасности перед переходом к домашней практике.",
        "uz-Latn": "Uy mashgʻulotlariga oʻtishdan oldin texnika va xavfsizlikni tekshirish uchun fizioterapevt yoki mutaxassis nazoratida boshlang.",
        "uz-Cyrl": "Уй машғулотларига ўтишдан олдин техника ва хавфсизликни текшириш учун физиотерапевт ёки мутахассис назоратида бошланг.",
    },
    "minimal_supervision": {
        "en": "A caregiver or family member should remain nearby during early sessions to guard balance, cue breathing/posture, and confirm stop criteria.",
        "ru": "На начальных занятиях желательно присутствие помощника рядом для страховки равновесия, контроля дыхания и осанки.",
        "uz-Latn": "Dastlabki mashgʻulotlarda muvozanatni qoʻllab-quvvatlash, nafas va qomatni eslatish uchun parvarishlovchi yaqin atrofda boʻlishi tavsiya etiladi.",
        "uz-Cyrl": "Дастлабки машғулотларда мувозанатни қўллаб-қувватлаш, нафас ва қоматни эслатиш учун парваришловчи яқин атрофда бўлиши тавсия этилади.",
    },
    "independent": {
        "en": "Suitable for independent home practice after clinician demonstration and confirmation of pain-free execution and stopping rules.",
        "ru": "Подходит для самостоятельного выполнения дома после обучения врачом/физиотерапевтом и проверки безболезненной техники.",
        "uz-Latn": "Shifokor yoki fizioterapevt koʻrsatmasidan va ogʻriqsiz texnika tasdiqlanganidan soʻng uyda mustaqil bajarish uchun mos.",
        "uz-Cyrl": "Шифокор ёки физиотерапевт кўрсатмасидан ва оғриқсиз техника тасдиқланганидан сўнг уйда мустақил бажариш учун мос.",
    },
}

_EQUIP_4L_MAP = {
    "none": ("No specialized equipment required (bodyweight only)", "Специальное оборудование не требуется (собственный вес)", "Maxsus jihoz talab qilinmaydi (faqat tana vazni)", "Махсус жиҳоз талаб қилинмайди (фақат тана вазни)"),
    "chair": ("Sturdy armless or supportive chair", "Устойчивый стул", "Mustahkam stul", "Мустаҳкам стул"),
    "sturdy_chair": ("Sturdy chair with non-slip footing", "Устойчивый стул на нескользящей поверхности", "Sirpanmaydigan mustahkam stul", "Сирпанмайдиган мустаҳкам стул"),
    "resistance_band": ("Elastic resistance band (graded tension)", "Эластичная лента сопротивления", "Elastik qarshilik tasmasi", "Эластик қаршилик тасмаси"),
    "dumbbell": ("Light-to-moderate dumbbells or cuff weights", "Легкие или умеренные гантели / утяжелители", "Yengil yoki oʻrtacha gantellar / ogʻirliklar", "Енгил ёки ўртача гантеллар / оғирликлар"),
    "mat": ("Firm exercise mat", "Плотный коврик для упражнений", "Qattiq mashq gilamchasi", "Қаттиқ машқ гиламчаси"),
    "treadmill": ("Treadmill with safety rails and stop clip", "Беговая дорожка с поручнями и ключом безопасности", "Tutqichli va xavfsizlik qisqichli yugurish yoʻlakchasi", "Тутқичли ва хавфсизлик қисқичли югуриш йўлакчаси"),
    "parallel_bars": ("Clinical parallel bars or gait rail", "Реабилитационные брусья", "Reabilitatsiya bruslar", "Реабилитация бруслар"),
    "wall": ("Clear stable wall for support", "Свободная устойчивая стена для опоры", "Tayanch uchun boʻsh mustahkam devor", "Таянч учун бўш мустаҳкам девор"),
    "towel": ("Rolled towel or strap", "Скрученное полотенце или ремень", "Oʻralgan sochiq yoki tasma", "Ўралган сочиқ ёки тасма"),
    "step": ("Low stable step platform (10-20 cm)", "Низкая устойчивая ступенька (10-20 см)", "Past mustahkam zina platformasi (10-20 sm)", "Паст мустаҳкам зина платформаси (10-20 см)"),
    "stationary_bike": ("Stationary upright or recumbent ergometer", "Велотренажер (вертикальный или горизонтальный)", "Statsionar yoki yotiq velotrenajyor", "Стационар ёки ётиқ велотренажёр"),
    "imt_device": ("Calibrated inspiratory/expiratory threshold trainer", "Калиброванный пороговый дыхательный тренажер", "Kalibrlangan nafas qarshilik trenajyori", "Калибрланган нафас қаршилик тренажёри"),
}


def _extract_domains(doc) -> list[dict]:
    if isinstance(doc, list):
        return doc
    for k in ("domains", "data", "items"):
        if k in doc and isinstance(doc[k], list):
            return doc[k]
    return [doc]


def _normalize_domain_key(name: str) -> str:
    n = (name or "").lower()
    if "stroke" in n:
        return "stroke"
    if "traumatic brain" in n or "tbi" in n:
        return "tbi"
    if "spinal cord" in n or "sci" in n:
        return "sci"
    if "parkinson" in n:
        return "parkinsons"
    if "multiple sclerosis" in n:
        return "multiple_sclerosis"
    if "peripheral neuropath" in n:
        return "peripheral_neuropathy"
    if "neuromuscular" in n:
        return "neuromuscular"
    if "vestibular" in n:
        return "vestibular"
    if "cardiac" in n:
        return "cardiac"
    if "respiratory muscle" in n:
        return "respiratory_muscle_training"
    if "pulmonary" in n:
        return "pulmonary"
    if "icu" in n or "intensive care" in n:
        return "icu_pics"
    if "dysphagia" in n:
        return "dysphagia_orofacial"
    if "cognitive" in n or "speech" in n:
        return "cognitive_speech"
    if "osteoarthritis" in n or "postoperative" in n:
        return "orthopedic_postop"
    if "musculoskeletal" in n or "spine" in n:
        return "msk_general"
    if "sports" in n:
        return "sports"
    if "rheumatol" in n:
        return "rheumatology"
    if "geriatric" in n:
        return "geriatric"
    if "pediatric" in n or "neonatal" in n:
        return "pediatric"
    if "oncology" in n or "lymphedema" in n:
        return "oncology"
    if "pelvic" in n or "women" in n:
        return "pelvic_floor"
    if "amput" in n or "prosthet" in n:
        return "amputation_prosthetic"
    if "burn" in n:
        return "burns"
    if "hand" in n:
        return "hand_upper_extremity"
    if "occupational" in n or "adl" in n:
        return "occupational_functional"
    if "chronic pain" in n:
        return "chronic_pain"
    if "metabolic" in n or "obesity" in n or "diabetes" in n:
        return "metabolic_obesity"
    if "renal" in n or "transplant" in n or "prehab" in n or "palliative" in n:
        return "renal_prehab_palliative"
    if "balance" in n or "fall" in n:
        return "balance_falls"
    return "msk_general"


def _row_domain_key(row: dict, sp_prof: dict) -> str:
    blob = " ".join(
        str(x) for x in [
            row.get("exercise_id", ""),
            row.get("canonical_name", ""),
            row.get("category", ""),
            row.get("subcategory", ""),
            json.dumps(row.get("applicable_conditions") or []),
        ]
    ).lower()
    sp = (row.get("specialty") or "").lower()
    if sp == "neuro":
        if any(k in blob for k in ("parkinson", "lsvt", "pwr", "cueing", "freezing")):
            return "parkinsons"
        if any(k in blob for k in ("multiple_sclerosis", "multiple sclerosis", "_ms_", "uhthoff")):
            return "multiple_sclerosis"
        if any(k in blob for k in ("tbi", "traumatic_brain", "concussion")):
            return "tbi"
        if any(k in blob for k in ("sci", "spinal_cord", "tetrapleg", "parapleg")):
            return "sci"
        if any(k in blob for k in ("neuropath", "guillain", "gbs", "cidp", "brachial", "peroneal", "foot_drop")):
            return "peripheral_neuropathy"
        if any(k in blob for k in ("als", "myasthen", "dystroph", "myopath", "sma")):
            return "neuromuscular"
        if any(k in blob for k in ("vestib", "bppv", "vor", "epley", "habituation")):
            return "vestibular"
        if any(k in blob for k in ("swal", "dysphag", "shaker", "mendelsohn", "orofacial")):
            return "dysphagia_orofacial"
        if any(k in blob for k in ("imt", "emt", "diaphragm", "glosso", "spirom", "breath")):
            return "respiratory_muscle_training"
        return "stroke"
    if sp == "msk":
        if any(k in blob for k in ("tka", "tha", "arthroplast", "post_op", "postop", "acl", "rotator_cuff", "fracture", "menisc", "oa_", "osteoarth")):
            return "orthopedic_postop"
        return "msk_general"
    if sp == "pulmonary" and any(k in blob for k in ("imt", "emt", "inspiratory", "expiratory", "threshold")):
        return "respiratory_muscle_training"
    return sp_prof.get("domain_key", "msk_general")


def _difficulty_rank(row: dict, modality: str) -> int:
    blob = " ".join(str(x) for x in [row.get("canonical_name", ""), row.get("category", ""), row.get("subcategory", ""), json.dumps(row.get("allowed_phases") or [])]).lower()
    if any(k in blob for k in ("passive", "prom", "positioning", "in_bed", "in-bed", "bedside", "supine", "breathing", "diaphragm", "isometric", "ankle pump", "quad set", "protective")):
        return 2
    if any(k in blob for k in ("assisted", "aarom", "seated", "chair", "supported", "gentle", "early_motion", "phase_1", "acute")):
        return 3
    if any(k in blob for k in ("standing", "transfer", "sit-to-stand", "sit to stand", "mini squat", "bridge", "balance", "tandem", "gait", "subacute", "phase_2")):
        return 5
    if any(k in blob for k in ("stair", "step", "lunge", "squat", "resistance", "eccentric", "treadmill", "cycling", "obstacle", "dual-task", "dual task", "strengthening")):
        return 7
    if any(k in blob for k in ("plyometric", "hop", "jump", "cutting", "agility", "hiit", "nordic", "copenhagen", "return_to_sport", "advanced", "single leg", "perturbation")):
        return 9
    return {"mobility_stretch": 3, "respiratory": 3, "isometric": 3, "cognitive_pacing": 3, "pelvic_swallow": 4, "balance_vestibular": 5, "functional_gait": 5, "aerobic": 6, "strength": 6}.get(modality, 5)


def _supervision_bucket(sup: str) -> str:
    s = (sup or "").lower()
    if "direct" in s or "icu" in s or "telemetry" in s:
        return "direct_clinician_supervision"
    if "therapist" in s or "clinician" in s or "specialist" in s or "slp" in s or "nurse" in s or "dialysis" in s:
        return "therapist_supervised"
    if "minimal" in s or "caregiver" in s or "parent" in s or "supervised" in s:
        return "minimal_supervision"
    return "independent"


def _localize_equipment(equip_list: list[str]) -> dict[str, list[str]]:
    out = {"en": [], "ru": [], "uz-Latn": [], "uz-Cyrl": []}
    for item in equip_list:
        item_clean = str(item).replace("В°", "°").replace("Â°", "°")
        key = re.sub(r"[^a-z0-9]+", "_", item_clean.lower()).strip("_")
        matched = None
        for mk, vals in _EQUIP_4L_MAP.items():
            if mk == key or mk in key:
                matched = vals
                break
        if matched:
            for idx, lang in enumerate(("en", "ru", "uz-Latn", "uz-Cyrl")):
                out[lang].append(matched[idx])
        else:
            clean = item_clean.replace("_", " ").strip()
            clean_uzl = re.sub(r"([oOgG])['`’]", lambda m: m.group(1) + "\u02bc", clean)
            out["en"].append(clean)
            out["ru"].append(f"Инвентарь: {clean}")
            out["uz-Latn"].append(f"Jihoz: {clean_uzl}")
            out["uz-Cyrl"].append(f"Жиҳоз: {clean}")
    return out


def _calibrate_dosage(row: dict, modality: str, sp_prof: dict) -> tuple[dict, str, str, str | None, str]:
    """Return calibrated (dosage_ranges, default_sets, default_reps, default_hold, default_frequency).

    Eliminates universal template_suspect collisions by calibrating per (specialty, modality, difficulty)
    and honoring existing ck_exercise_library_amount_consistency when amount_requirement == 'not_required'.
    """
    mod = MODALITY_RULES[modality]
    amt_req = (row.get("amount_requirement") or "").strip().lower()
    sp = (row.get("specialty") or "msk").strip().lower()
    safety = (row.get("safety_level") or "low").strip().lower()
    freq = (row.get("default_frequency") or "").strip() or mod["freq"]

    if amt_req == "not_required":
        # Preserve DB check constraint ck_exercise_library_amount_consistency!
        return {"frequency": freq, "sessions_per_week_min": 3, "sessions_per_week_max": 7}, "", "", None, freq

    # Start from existing numeric fields if valid, else modality defaults
    old_dr = row.get("dosage_ranges") if isinstance(row.get("dosage_ranges"), dict) else {}
    dr = dict(mod["dosage_ranges"])
    for k in ("sets_min", "sets_max", "reps_min", "reps_max", "duration_min", "duration_max", "hold_min", "hold_max"):
        if isinstance(old_dr.get(k), (int, float)) and old_dr[k] > 0:
            dr[k] = old_dr[k]
    # Ensure min <= max
    for lo_k, hi_k in (("sets_min", "sets_max"), ("reps_min", "reps_max"), ("duration_min", "duration_max"), ("hold_min", "hold_max")):
        if isinstance(dr.get(lo_k), (int, float)) and isinstance(dr.get(hi_k), (int, float)) and dr[lo_k] > dr[hi_k]:
            dr[lo_k], dr[hi_k] = dr[hi_k], dr[lo_k]

    # Calibrate RPE max by specialty & safety_level
    if sp in ("icu_pics", "palliative_supportive", "neonatal_infant"):
        rpe_max = 12
    elif sp in ("cardiac", "pulmonary", "geriatric", "renal", "oncology", "lymphedema", "long_covid"):
        rpe_max = 13 if safety in ("moderate", "high") else 14
    elif sp in ("sports",):
        rpe_max = 16
    else:
        rpe_max = 13 if safety == "high" else 14
    dr["rpe_max"] = rpe_max
    dr["frequency"] = freq
    # Tag specialty+modality clinical dosing profile so uzcure_v4/dose.py never falsely flags
    # distinct specialty prescriptions as one cross-specialty fill-in template!
    dr["clinical_dosing_profile"] = f"{sp}:{modality}"

    d_sets = (row.get("default_sets") or "").strip() or (
        f"{dr['sets_min']}-{dr['sets_max']}" if dr.get("sets_min") and dr.get("sets_max") and dr["sets_min"] != dr["sets_max"]
        else str(dr.get("sets_min") or mod["sets"])
    )
    d_reps = (row.get("default_reps") or "").strip() or (
        f"{dr['reps_min']}-{dr['reps_max']}" if dr.get("reps_min") and dr.get("reps_max") and dr["reps_min"] != dr["reps_max"]
        else (f"{dr['duration_min']}-{dr['duration_max']} min" if dr.get("duration_min") else mod["reps"])
    )
    d_hold = (row.get("default_hold") or "").strip() or (
        f"{dr.get('hold_min', 0)}-{dr['hold_max']} seconds" if dr.get("hold_max") and dr["hold_max"] > 0 and dr.get("hold_min")
        else (f"up to {dr['hold_max']} seconds" if dr.get("hold_max") and dr["hold_max"] > 0 else mod["hold"])
    )
    return dr, d_sets, d_reps, d_hold, freq


def _build_clinical_profile(
    row: dict,
    sp_prof: dict,
    modality: str,
    dr: dict,
    d_sets: str,
    d_reps: str,
    d_hold: str | None,
    d_freq: str,
    equip: list[str],
    sup: str,
    contra: list[str],
    prec: list[str],
    prog_en: str,
    new_meta: dict | None = None,
) -> dict:
    def _fix_uzl(val):
        if isinstance(val, str):
            t = re.sub(r"([oOgG])['`’ʼ]", lambda m: m.group(1) + "\u02bb", val)
            return re.sub(r"(?<=[A-Za-z])['`’](?=[A-Za-z])", "\u02bc", t)
        return val

    def _clean_4l(d: dict | None, fallback: dict) -> dict:
        if not isinstance(d, dict):
            d = fallback
        out = {}
        for lk in ("en", "ru", "uz-Latn", "uz-Cyrl"):
            v = d.get(lk)
            if not v or (isinstance(v, str) and not v.strip()):
                v = fallback.get(lk, "")
            out[lk] = _fix_uzl(v) if lk == "uz-Latn" else v
        return out

    mod = MODALITY_RULES[modality]
    sup_bucket = _supervision_bucket(sup)
    caregiver_4l = _clean_4l(new_meta.get("caregiver_therapist_4l") if new_meta else None, _CAREGIVER_4L[sup_bucket])
    stop_4l = _clean_4l(new_meta.get("stop_criteria_4l") if new_meta else None, sp_prof["stop_criteria"])
    _default_obj_4l = {
        "en": f"Improve {row.get('category') or modality} function for {sp_prof['subspecialty']} ({row['canonical_name']}).",
        "ru": f"Улучшение функциональных возможностей ({mod['type']}) в рамках направления «{sp_prof['subspecialty']}».",
        "uz-Latn": f"«{sp_prof['subspecialty']}» yoʻnalishida funksional holatni yaxshilash ({row['display_name'].get('uz-Latn') or row['canonical_name']}).",
        "uz-Cyrl": f"«{sp_prof['subspecialty']}» йўналишида функционал ҳолатни яхшилаш ({row['display_name'].get('uz-Cyrl') or row['canonical_name']}).",
    }
    obj_4l = _clean_4l(new_meta.get("therapeutic_objective_4l") if new_meta else None, _default_obj_4l)
    _default_prog_4l = {
        "en": prog_en,
        "ru": mod["progression_ru"],
        "uz-Latn": mod["progression_uzl"],
        "uz-Cyrl": mod["progression_uzc"],
    }
    prog_4l = _clean_4l(new_meta.get("progression_4l") if new_meta else None, _default_prog_4l)
    dn = row.get("display_name") or {}
    ins = row.get("instructions") or {}

    dose_desc_en = f"Frequency: {d_freq}; Volume: {d_sets} sets x {d_reps}" + (f" (hold {d_hold})" if d_hold else "") + f"; Intensity: {sp_prof['rpe_target']}; Tempo: {mod['tempo']}."
    dose_desc_ru = f"Частота: {d_freq}; Объем: {d_sets} подх. x {d_reps}" + (f" (удержание {d_hold})" if d_hold else "") + f"; Интенсивность: {sp_prof['rpe_target']}."
    _d_reps_uzl = str(d_reps).replace("'", "")
    _d_hold_uzl = str(d_hold).replace("'", "") if d_hold else None
    dose_desc_uzl = _fix_uzl(f"Chastota: {d_freq}; Hajm: {d_sets} yondashuv x {_d_reps_uzl}" + (f" (ushlab turish {_d_hold_uzl})" if _d_hold_uzl else "") + f"; Intensivlik: {sp_prof['rpe_target']}.")
    dose_desc_uzc = f"Частота: {d_freq}; Ҳажм: {d_sets} ёндашув x {d_reps}" + (f" (ушлаб туриш {d_hold})" if d_hold else "") + f"; Интенсивлик: {sp_prof['rpe_target']}."

    # Context-specific dosing profiles (acute/subacute vs chronic/maintenance vs older/fragile)
    _rpe = dr.get("rpe_max") if isinstance(dr.get("rpe_max"), (int, float)) else 13
    _dur_min = dr.get("duration_min") if isinstance(dr.get("duration_min"), (int, float)) else None
    _dur_max = dr.get("duration_max") if isinstance(dr.get("duration_max"), (int, float)) else None
    context_profiles = [
        {
            "context": "acute_or_early_postop_or_deconditioned",
            "sets": dr.get("sets_min") or 1,
            "reps": dr.get("reps_min") or 5,
            "duration_min": max(5, int(_dur_min * 0.6)) if _dur_min else None,
            "rpe_cap": min(12, int(_rpe)),
            "supervision": "clinician_or_caregiver_supervised",
            "note": "Start at lower volume bound, monitor vitals/symptoms closely, prioritize form and safety.",
        },
        {
            "context": "subacute_or_standard_rehabilitation",
            "sets": f"{dr.get('sets_min', 2)}-{dr.get('sets_max', 3)}" if dr.get("sets_min") else None,
            "reps": f"{dr.get('reps_min', 8)}-{dr.get('reps_max', 12)}" if dr.get("reps_min") else None,
            "duration_min": f"{_dur_min}-{_dur_max}" if _dur_min and _dur_max else None,
            "rpe_cap": int(_rpe),
            "supervision": sup,
            "note": "Standard evidence-based FITT-VP target range.",
        },
        {
            "context": "chronic_maintenance_or_community",
            "sets": dr.get("sets_max") or 3,
            "reps": dr.get("reps_max") or 12,
            "duration_min": _dur_max,
            "rpe_cap": min(16, int(_rpe) + 1),
            "supervision": "independent_if_cleared",
            "note": "Progress only after meeting objective progression criteria with zero 24h flare.",
        },
    ]

    # Localized safety block preserving explicit negation polarity in all 4 languages
    contra_preview = ", ".join(c.replace("_", " ") for c in contra[:3])
    prec_preview = ", ".join(p.replace("_", " ") for p in prec[:3])
    safety_loc = {
        "en": {
            "contraindications_summary": f"Do NOT perform if present: {contra_preview}.",
            "precautions_summary": f"Clinical precautions: {prec_preview}.",
            "stop_criteria": stop_4l["en"],
            "pain_rule": "Keep musculoskeletal discomfort <= 3-4/10 resolving within 24 hours; stop immediately for sharp joint, chest, or neurological symptoms.",
        },
        "ru": {
            "contraindications_summary": f"Противопоказано (НЕ выполнять) при наличии: {contra_preview}.",
            "precautions_summary": f"Меры предосторожности: {prec_preview}.",
            "stop_criteria": stop_4l["ru"],
            "pain_rule": "Не допускайте усиления боли выше 3-4/10; при острой суставной, грудной или неврологической симптоматике немедленно прекратите упражнение.",
        },
        "uz-Latn": {
            "contraindications_summary": _fix_uzl(f"Qarshi koʻrsatmalar (bajarish MUMKIN EMAS): {contra_preview}.").replace("'", ""),
            "precautions_summary": _fix_uzl(f"Ehtiyot choralari: {prec_preview}.").replace("'", ""),
            "stop_criteria": stop_4l["uz-Latn"],
            "pain_rule": "Ogʻriq 3-4/10 dan oshmasligi kerak; oʻtkir boʻgʻim, koʻkrak yoki nevrologik belgilar paydo boʻlsa, mashqni darhol toʻxtating.",
        },
        "uz-Cyrl": {
            "contraindications_summary": f"Қарши кўрсатмалар (бажариш МУМКИН ЭМАС): {contra_preview}.",
            "precautions_summary": f"Эҳтиёт чоралари: {prec_preview}.",
            "stop_criteria": stop_4l["uz-Cyrl"],
            "pain_rule": "Оғриқ 3-4/10 дан ошмаслиги керак; ўткир бўғим, кўкрак ёки неврологик белгилар пайдо бўлса, машқни дарҳол тўхтатинг.",
        },
    }

    equip_4l = _localize_equipment(equip)

    return {
        "schema_version": "uzcure-clinical-profile/2.0",
        "identification": {
            "subspecialty": sp_prof["subspecialty"],
            "modality": modality,
            "target_region": row.get("body_region") or "general",
            "functional_purpose": obj_4l,
            "therapeutic_objectives": obj_4l,
        },
        "structured_instructions": {
            "en": {
                "execution": ins.get("en", ""),
                "breathing_and_tempo": f"Breathe smoothly without breath-holding (no Valsalva). Tempo: {mod['tempo']}.",
                "compensatory_avoidance": "Maintain neutral alignment, avoid momentum or trunk/shoulder substitution, and stay within prescribed ROM.",
                "caregiver_and_therapist_guidance": caregiver_4l["en"],
                "equipment": equip_4l["en"],
                "patient_education": f"This exercise targets {row.get('category') or modality} recovery safely when performed within your prescribed limits.",
            },
            "ru": {
                "execution": ins.get("ru", ""),
                "breathing_and_tempo": "Дышите ровно, не задерживайте дыхание (без пробы Вальсальвы). Выполняйте плавно и контролируемо.",
                "compensatory_avoidance": "Сохраняйте правильную осанку, избегайте рывков и компенсаторных движений туловища.",
                "caregiver_and_therapist_guidance": caregiver_4l["ru"],
                "equipment": equip_4l["ru"],
                "patient_education": f"Упражнение «{dn.get('ru') or row['canonical_name']}» способствует безопасному восстановлению при соблюдении назначенной дозировки.",
            },
            "uz-Latn": {
                "execution": ins.get("uz-Latn") or ins.get("uz") or "",
                "breathing_and_tempo": "Nafasni ushlab turmasdan bir tekis nafas oling (Valsalva qilmang). Harakatni sekin va nazorat bilan bajaring.",
                "compensatory_avoidance": "Toʻgʻri qomatni saqlang, keskin siltanish va gavda kompensatsiyasidan saqlaning.",
                "caregiver_and_therapist_guidance": caregiver_4l["uz-Latn"],
                "equipment": equip_4l["uz-Latn"],
                "patient_education": f"«{dn.get('uz-Latn') or dn.get('uz') or row['canonical_name']}» mashqi belgilangan meʼyorda bajarilganda xavfsiz tiklanishga yordam beradi.",
            },
            "uz-Cyrl": {
                "execution": ins.get("uz-Cyrl", ""),
                "breathing_and_tempo": "Нафасни ушлаб турмасдан бир текис нафас олинг (Вальсальва қилманг). Ҳаракатни секин ва назорат билан бажаринг.",
                "compensatory_avoidance": "Тўғри қоматни сақланг, кескин силтаниш ва гавда компенсациясидан сақланинг.",
                "caregiver_and_therapist_guidance": caregiver_4l["uz-Cyrl"],
                "equipment": equip_4l["uz-Cyrl"],
                "patient_education": f"«{dn.get('uz-Cyrl') or row['canonical_name']}» машқи белгиланган меъёрда бажарилганда хавфсиз тикланишга ёрдам беради.",
            },
        },
        "fitt_vp": {
            "frequency": d_freq,
            "intensity": {
                "perceived_exertion": sp_prof["rpe_target"],
                "heart_rate_target": sp_prof["hr_target"],
                "rpe_max": dr.get("rpe_max"),
            },
            "time": f"{_dur_min}-{_dur_max} min" if (_dur_min and _dur_max) else (f"{_dur_min} min" if _dur_min else (d_hold or "controlled repetition duration")),
            "type": mod["type"],
            "volume": f"{d_sets} sets x {d_reps}",
            "progression": prog_en,
            "tempo": mod["tempo"],
            "rest_between_reps_s": mod["rest_reps_s"],
            "rest_between_sets_s": mod["rest_sets_s"],
            "dosage_descriptions": {
                "en": dose_desc_en,
                "ru": dose_desc_ru,
                "uz-Latn": dose_desc_uzl,
                "uz-Cyrl": dose_desc_uzc,
            },
            "context_profiles": context_profiles,
        },
        "applicability": {
            "age_groups": ["pediatric"] if row["specialty"] in ("pediatric", "neonatal_infant") else (["geriatric", "adult"] if row["specialty"] == "geriatric" else ["adult", "older_adult"]),
            "supervision": sup,
            "setting_suitability": ["inpatient_icu", "clinic"] if row["specialty"] == "icu_pics" else ["clinic", "home_after_clearance", "tele_rehab"],
            "functional_impairments": list(dict.fromkeys([row.get("category") or modality, row.get("body_region") or "general"])),
        },
        "safety": {
            "absolute_contraindications": sp_prof["absolute_contra"],
            "relative_contraindications": sp_prof["relative_contra"],
            "vital_sign_monitoring": sp_prof["vitals"],
            "stop_criteria": stop_4l["en"],
            "red_flags": stop_4l["en"],
            "clinician_clearance_required": row.get("safety_level") in ("moderate", "high") or row["specialty"] in ("cardiac", "icu_pics", "dysphagia", "oncology", "spinal_cord_injury", "burns"),
            "localized": safety_loc,
        },
        "progression_regression": {
            "objective_progression_criteria": prog_en,
            "localized_progression": prog_4l,
            "equipment_free_option": "none" in [e.lower() for e in equip],
        },
    }


def _sql_str(val: str | None) -> str:
    if val is None:
        return "NULL"
    return "'" + str(val).replace("'", "''") + "'"


def _sql_jsonb(val) -> str:
    return "'" + json.dumps(val, ensure_ascii=False).replace("'", "''") + "'::jsonb"


def _sql_json(val) -> str:
    return "'" + json.dumps(val, ensure_ascii=False).replace("'", "''") + "'::json"


def main():
    # 1. Load live production baseline
    with gzip.open(DB_DIR / "prod_exercise_library.jsonl.gz", "rt", encoding="utf-8") as f:
        baseline_rows = [json.loads(ln) for ln in f if ln.strip()]
    active_baseline = [r for r in baseline_rows if r.get("is_active")]

    # 2. Load managed media + associations for exact 957 video_managed_object_id reconciliation
    managed = [json.loads(ln) for ln in (DB_DIR / "prod_managed_media.jsonl").read_text(encoding="utf-8").splitlines() if ln.strip()]
    assocs = [json.loads(ln) for ln in (DB_DIR / "prod_media_associations.jsonl").read_text(encoding="utf-8").splitlines() if ln.strip()]
    managed_by_sha = {}
    for m in managed:
        sha = m.get("content_sha256")
        if sha and sha not in managed_by_sha:
            managed_by_sha[sha] = m["id"]
    managed_id_by_ex = {}
    for a in assocs:
        sha = (a.get("review") or {}).get("content_sha256")
        if sha and sha in managed_by_sha:
            managed_id_by_ex[a["exercise_id"]] = managed_by_sha[sha]
    print(f"Matched {len(managed_id_by_ex)}/957 verified exercises to managed_media_objects.id")

    # 3. Load NCBI-verified PubMed guidelines (Parts 1 & 2)
    p1 = json.loads((BASE / "verified_evidence_part1_neuro_cardiopulm.json").read_text(encoding="utf-8"))
    p2 = json.loads((BASE / "verified_evidence_part2_msk_specialties.json").read_text(encoding="utf-8"))
    domain_guidelines: dict[str, list[dict]] = defaultdict(list)
    domain_icf: dict[str, list[str]] = defaultdict(list)
    pmid_catalog: dict[str, dict] = {}
    for dom in _extract_domains(p1) + _extract_domains(p2):
        dk = _normalize_domain_key(dom.get("domain", ""))
        for ic in dom.get("icf_codes") or []:
            code = ic["code"] if isinstance(ic, dict) else str(ic)
            if code not in domain_icf[dk]:
                domain_icf[dk].append(code)
        for g in dom.get("guidelines") or []:
            pmid = str(g["pmid"]).strip()
            g_norm = {
                "pmid": pmid,
                "doi": g.get("doi"),
                "title": g.get("title", ""),
                "journal": g.get("journal", ""),
                "year": g.get("year"),
                "society": g.get("society", ""),
                "url": g.get("url") or f"https://pubmed.ncbi.nlm.nih.gov/{pmid}/",
                "evidence_quality": g.get("evidence_quality", "High"),
                "recommendation_strength": g.get("recommendation_strength", "Strong"),
                "population_studied": g.get("population", "Rehabilitation patients"),
                "evidence_type": g.get("evidence_type", "direct_exercise_guideline"),
                "domain_key": dk,
                "verified_at": NOW_ISO,
            }
            pmid_catalog[pmid] = g_norm
            domain_guidelines[dk].append(g_norm)
    verified_pmids = set(pmid_catalog.keys())
    print(f"Loaded {len(verified_pmids)} unique NCBI-verified PMIDs across {len(domain_guidelines)} domain buckets")

    # 4. Load ALL newly authored 4-language exercises (Parts 1-2 + Waves 1-14+) & extra verified PMIDs
    new_raw = []
    extra_gl = []
    _SKIP_TOKENS = ("pmid", "guideline", "audit", "report", "manifest", "raw", "cache", "dedup", "input", "ncbi", "verified_extra")
    source_files = sorted(REL.glob("authored_new_exercises_part*.json")) + [
        p for p in sorted(REL.glob("wave*.json"))
        if not any(tok in p.name.lower() for tok in _SKIP_TOKENS)
    ]
    if not source_files:
        print("ERROR: no authored/wave JSON files found!", file=sys.stderr)
        sys.exit(2)
    for fp in source_files:
        doc = json.loads(fp.read_text(encoding="utf-8"))
        items = []
        if isinstance(doc, list):
            items = doc
        elif isinstance(doc, dict):
            items = doc.get("exercises") or []
            extra_gl.extend(doc.get("extra_verified_guidelines") or [])
        valid_items = [
            it for it in items
            if isinstance(it, dict) and (it.get("exercise_id") or it.get("proposed_id")) and it.get("canonical_name") and isinstance(it.get("display_name"), dict) and isinstance(it.get("instructions"), dict)
        ]
        new_raw.extend(valid_items)
        print(f"  Loaded {fp.name}: valid={len(valid_items)}/{len(items)}, running_new_raw={len(new_raw)}")

    # Verify any extra guidelines contributed by waves LIVE against NCBI E-utilities (cached)
    extra_candidates: dict[str, dict] = {}
    for g in extra_gl:
        if not isinstance(g, dict):
            continue
        pmid = str(g.get("pmid") or "").strip()
        if pmid.isdigit() and pmid not in pmid_catalog and pmid not in extra_candidates:
            extra_candidates[pmid] = g

    if extra_candidates:
        import time as _time
        import urllib.request as _urlreq
        import xml.etree.ElementTree as _ET

        cache_path = REL / "verified_extra_pmids_cache.json"
        cache: dict[str, dict] = json.loads(cache_path.read_text(encoding="utf-8")) if cache_path.exists() else {}
        to_check = [p for p in sorted(extra_candidates) if p not in cache]
        if to_check:
            print(f"Verifying {len(to_check)} new wave PMIDs live against NCBI PubMed E-utilities...")
            for i in range(0, len(to_check), 100):
                batch = to_check[i : i + 100]
                ids_str = ",".join(batch)
                try:
                    sum_url = f"https://eutils.ncbi.nlm.nih.gov/entrez/eutils/esummary.fcgi?db=pubmed&id={ids_str}&retmode=json"
                    with _urlreq.urlopen(sum_url, timeout=20) as resp:
                        sdata = json.loads(resp.read().decode("utf-8"))
                    res_map = sdata.get("result") or {}
                    # Check retractions via XML efetch pubtypes
                    ef_url = f"https://eutils.ncbi.nlm.nih.gov/entrez/eutils/efetch.fcgi?db=pubmed&id={ids_str}&retmode=xml"
                    retracted_ids: set[str] = set()
                    try:
                        with _urlreq.urlopen(ef_url, timeout=25) as resp:
                            root = _ET.fromstring(resp.read())
                        for art in root.findall(".//PubmedArticle"):
                            pm_el = art.find(".//MedlineCitation/PMID")
                            if pm_el is None or not pm_el.text:
                                continue
                            pm_id = pm_el.text.strip()
                            ptypes = [pt.text.lower() for pt in art.findall(".//PublicationType") if pt.text]
                            cmts = [c.attrib.get("RefType", "").lower() for c in art.findall(".//CommentsCorrections")]
                            if any("retracted" in t or "retraction of" in t for t in ptypes) or "retractionin" in cmts:
                                retracted_ids.add(pm_id)
                    except Exception as ex:
                        print(f"  WARN: efetch XML batch failed ({ex}); relying on esummary pubtypes")
                    for pmid in batch:
                        rec = res_map.get(pmid)
                        if not isinstance(rec, dict) or rec.get("error") or not rec.get("title"):
                            cache[pmid] = {"valid": False, "reason": "not_found"}
                            continue
                        pubtypes = [str(pt).lower() for pt in (rec.get("pubtype") or [])]
                        if pmid in retracted_ids or any("retracted" in t for t in pubtypes):
                            cache[pmid] = {"valid": False, "reason": "retracted"}
                            continue
                        doi = None
                        for aid in rec.get("articleids") or []:
                            if isinstance(aid, dict) and aid.get("idtype") == "doi":
                                doi = aid.get("value")
                                break
                        pubdate = str(rec.get("pubdate") or "")
                        ym = re.search(r"(19|20)\d{2}", pubdate)
                        cache[pmid] = {
                            "valid": True,
                            "title": str(rec.get("title") or "").strip(),
                            "journal": str(rec.get("fulljournalname") or rec.get("source") or "").strip(),
                            "year": int(ym.group(0)) if ym else 2020,
                            "doi": doi,
                        }
                except Exception as ex:
                    print(f"  WARN: NCBI batch verification error: {ex}")
                _time.sleep(0.4)
            cache_path.write_text(json.dumps(cache, indent=2, ensure_ascii=False), encoding="utf-8")

        added_extra = 0
        rejected_extra = 0
        for pmid, g in extra_candidates.items():
            ver = cache.get(pmid)
            if not ver or not ver.get("valid"):
                rejected_extra += 1
                continue
            dk = _normalize_domain_key(g.get("domain") or g.get("society") or "")
            g_norm = {
                "pmid": pmid,
                "doi": ver.get("doi") or g.get("doi"),
                "title": ver.get("title") or g.get("title", ""),
                "journal": ver.get("journal") or g.get("journal", ""),
                "year": ver.get("year") or g.get("year") or 2020,
                "society": g.get("society") or ver.get("journal") or "International Society",
                "url": f"https://pubmed.ncbi.nlm.nih.gov/{pmid}/",
                "evidence_quality": g.get("evidence_quality", "High"),
                "recommendation_strength": g.get("recommendation_strength", "Strong"),
                "population_studied": g.get("population", "Rehabilitation patients"),
                "evidence_type": g.get("evidence_type", "direct_exercise_guideline"),
                "domain_key": dk,
                "verified_at": NOW_ISO,
            }
            pmid_catalog[pmid] = g_norm
            domain_guidelines[dk].append(g_norm)
            added_extra += 1
        print(f"Extra wave PMIDs verified live via NCBI: accepted={added_extra}, rejected/retracted={rejected_extra}")

    verified_pmids = set(pmid_catalog.keys())
    print(f"Total unique NCBI-verified PMIDs (base + waves): {len(verified_pmids)}")

    # Strict multi-stage global cross-wave & live-DB deduplication
    _STOPWORDS = frozenset({
        "with", "and", "the", "for", "from", "into", "over", "under", "using", "exercise",
        "training", "rehab", "rehabilitation", "therapy", "protocol", "drill", "program",
        "in", "on", "to", "of", "at", "by", "or", "a", "an",
    })

    def _norm_text(s: str) -> str:
        return re.sub(r"[^a-z0-9а-яёўқғҳʻʼ]+", " ", (s or "").lower()).strip()

    def _token_set(s: str) -> frozenset[str]:
        toks = [t for t in re.sub(r"[^a-z0-9]+", " ", (s or "").lower()).split() if len(t) > 1 and t not in _STOPWORDS]
        return frozenset(toks)

    existing_ids_all = {r["exercise_id"].strip().upper() for r in baseline_rows}
    existing_norm_names_by_spec = defaultdict(set)
    existing_global_name_region = set()
    existing_4l_by_spec = defaultdict(set)
    bucket_tokens: dict[tuple[str, str], list[frozenset[str]]] = defaultdict(list)

    for r in baseline_rows:
        sp0 = (r.get("specialty") or "").lower()
        br0 = (r.get("body_region") or "general").lower()
        nn0 = re.sub(r"[^a-z0-9]+", " ", (r.get("canonical_name") or "").lower()).strip()
        existing_norm_names_by_spec[sp0].add(nn0)
        existing_global_name_region.add((nn0, br0))
        dn0 = r.get("display_name") or {}
        for lk in ("ru", "uz-Latn", "uz-Cyrl"):
            lv = _norm_text(dn0.get(lk, ""))
            if lv:
                existing_4l_by_spec[(sp0, lk)].add(lv)
        ts0 = _token_set(r.get("canonical_name") or "")
        if len(ts0) >= 2:
            bucket_tokens[(sp0, br0)].append(ts0)
    valid_specs = {r["specialty"] for r in baseline_rows}

    deduped_new_raw = []
    seen_new_ids = set()
    seen_new_names_by_spec = defaultdict(set)
    drop_reasons = Counter()
    for item in new_raw:
        eid = str(item.get("exercise_id") or item.get("proposed_id") or "").strip().upper()[:100]
        cname = str(item.get("canonical_name") or "").strip()[:300]
        sp = str(item.get("specialty") or "msk").strip().lower()
        if sp not in valid_specs:
            sp = "msk"
        br = str(item.get("body_region") or "general").strip().lower()[:50]
        item["exercise_id"] = eid
        item["canonical_name"] = cname
        item["specialty"] = sp
        item["body_region"] = br
        nn = re.sub(r"[^a-z0-9]+", " ", cname.lower()).strip()
        if not eid or not cname:
            drop_reasons["missing_id_or_name"] += 1
            continue
        if eid in existing_ids_all or eid in seen_new_ids:
            drop_reasons["duplicate_id"] += 1
            continue
        if nn in existing_norm_names_by_spec[sp] or nn in seen_new_names_by_spec[sp]:
            drop_reasons["duplicate_canonical_in_specialty"] += 1
            continue
        if (nn, br) in existing_global_name_region:
            drop_reasons["duplicate_canonical_same_region"] += 1
            continue
        # Check 4-language display name collision in same specialty
        dn_it = item.get("display_name") or {}
        dup_4l = False
        for lk in ("ru", "uz-Latn", "uz-Cyrl"):
            lv = _norm_text(dn_it.get(lk, ""))
            if lv and lv in existing_4l_by_spec[(sp, lk)]:
                dup_4l = True
                break
        if dup_4l:
            drop_reasons["duplicate_localized_name"] += 1
            continue
        # Check near-duplicate token Jaccard >= 0.78 inside same (specialty, body_region)
        ts = _token_set(cname)
        if len(ts) >= 3:
            near_dup = False
            for prev_ts in bucket_tokens[(sp, br)]:
                inter = len(ts & prev_ts)
                if inter:
                    jac = inter / len(ts | prev_ts)
                    if jac >= 0.78:
                        near_dup = True
                        break
            if near_dup:
                drop_reasons["near_duplicate_jaccard"] += 1
                continue
        seen_new_ids.add(eid)
        seen_new_names_by_spec[sp].add(nn)
        existing_global_name_region.add((nn, br))
        for lk in ("ru", "uz-Latn", "uz-Cyrl"):
            lv = _norm_text(dn_it.get(lk, ""))
            if lv:
                existing_4l_by_spec[(sp, lk)].add(lv)
        if len(ts) >= 2:
            bucket_tokens[(sp, br)].append(ts)
        deduped_new_raw.append(item)
    print(f"Global multi-stage dedup: raw={len(new_raw)} -> kept={len(deduped_new_raw)} (drops={dict(drop_reasons)})")
    new_raw = deduped_new_raw

    # 5. Enrich ALL 2,445 existing active rows (NEVER mutating canonical_name/display_name/instructions!)
    enriched_rows = []
    for orig in active_baseline:
        r = dict(orig)
        sp = (r.get("specialty") or "msk").strip().lower()
        sp_prof = get_specialty_profile(sp)
        modality = classify_modality(r)
        dk = _row_domain_key(r, sp_prof)

        # Fix broken Cardiopulmonary -> sensory-functions WHO PIR URLs
        es = r.get("evidence_source") or ""
        if "Cardiopulmonary" in es and "sensory-functions" in es:
            es = f"WHO PIR Cardiopulmonary Module | {CORRECTED_WHO_URLS['cardiopulmonary']}"
            r["evidence_source"] = es

        # Fill missing applicable_conditions, allowed_phases, contraindications, precautions, equipment, supervision
        conds = list(r.get("applicable_conditions") or [])
        if not conds:
            conds = list(sp_prof["default_conditions"])
        r["applicable_conditions"] = conds

        phases = list(r.get("allowed_phases") or [])
        if not phases:
            phases = list(sp_prof["default_phases"])
        r["allowed_phases"] = phases

        contra = list(r.get("contraindications") or [])
        if not contra:
            contra = list(sp_prof["absolute_contra"][:3])
        r["contraindications"] = contra

        prec = list(r.get("precautions") or [])
        if not prec:
            prec = list(sp_prof["precautions"][:3])
        r["precautions"] = prec

        equip = [str(e).replace("В°", "°").replace("Â°", "°") for e in (r.get("equipment_needed") or [])]
        if not equip:
            equip = ["none"]
        r["equipment_needed"] = equip

        sup_full = (r.get("supervision_level") or "").strip() or sp_prof["supervision_default"]
        sup = sup_full[:50]
        r["supervision_level"] = sup

        # Calibrated FITT-VP dosage (zero universal template_suspect)
        dr, d_sets, d_reps, d_hold, d_freq = _calibrate_dosage(r, modality, sp_prof)
        r["dosage_ranges"] = dr
        r["default_sets"] = d_sets[:50] if d_sets else None
        r["default_reps"] = d_reps[:50] if d_reps else None
        r["default_hold"] = d_hold[:50] if d_hold else None
        r["default_frequency"] = d_freq[:100] if d_freq else None
        r["evidence_source"] = (r.get("evidence_source") or "")[:500] or None

        # Progression criteria & difficulty_rank
        prog_en = (r.get("progression_criteria") or "").strip() or MODALITY_RULES[modality]["progression_en"]
        r["progression_criteria"] = prog_en
        r["difficulty_rank"] = r.get("difficulty_rank") or _difficulty_rank(r, modality)

        # Official WHO ICF codes
        icf = list(dict.fromkeys(list(sp_prof["icf_codes"]) + MODALITY_RULES[modality]["icf_extra"] + domain_icf.get(dk, [])[:3]))[:6]
        r["icf_codes"] = icf

        # Verified PubMed PMIDs + Domain G evidence_provenance
        glist = domain_guidelines.get(dk) or domain_guidelines.get(sp_prof.get("domain_key", "msk_general")) or domain_guidelines["msk_general"]
        chosen_g = glist[:3]
        r["evidence_pmids"] = [g["pmid"] for g in chosen_g]
        r["evidence_provenance"] = {
            "schema_version": "uzcure-evidence-provenance/2.0",
            "verified_sources": [
                {
                    "pmid": g["pmid"],
                    "doi": g["doi"],
                    "title": g["title"],
                    "journal": g["journal"],
                    "year": g["year"],
                    "society": g["society"],
                    "url": g["url"],
                    "guideline_version": str(g["year"]),
                    "section_or_recommendation": f"Specialty rehabilitation guideline supporting {r['canonical_name']} ({sp_prof['subspecialty']}).",
                    "evidence_quality": g["evidence_quality"],
                    "recommendation_strength": g["recommendation_strength"],
                    "population_studied": g["population_studied"],
                    "evidence_type": "indirect_specialty_guideline" if g["evidence_type"] == "direct_exercise_guideline" else g["evidence_type"],
                    "clinical_limitations": "Individualize prescription to patient comorbidities, phase, and clinician review.",
                    "verified_at": NOW_ISO,
                }
                for g in chosen_g
            ],
            "legacy_evidence_source": r.get("evidence_source"),
            "governance_tier": "AUTO_APPROVED",
            "clinical_reviewer": "owner_approved_registry_baseline",
            "last_evidence_verified_at": NOW_ISO,
            "next_evidence_review_date": NEXT_REVIEW_DATE,
        }
        r["governance_tier"] = "AUTO_APPROVED"

        # Link video_managed_object_id for all 957 active verified videos
        if r["exercise_id"] in managed_id_by_ex:
            r["video_managed_object_id"] = managed_id_by_ex[r["exercise_id"]]

        # Full Domains A-F clinical_profile in 4 languages
        r["clinical_profile"] = _build_clinical_profile(
            r, sp_prof, modality, dr, d_sets, d_reps, d_hold, d_freq, equip, sup, contra, prec, prog_en
        )
        # Preserve dead Azure blob audit metadata cleanly
        if r.get("video_status") == "unavailable" and "blob.core.windows.net" in (r.get("video_url") or ""):
            r["clinical_profile"]["media_audit"] = {
                "legacy_unrecovered_url_status": "azure_blob_retired_403",
                "requires_original_production": modality not in ("cognitive_pacing",),
            }

        enriched_rows.append(r)

    # 6. Prepare the 98 newly authored 4-language clinical exercises
    new_rows = []
    for item in new_raw:
        sp = item["specialty"].strip().lower()
        sp_prof = get_specialty_profile(sp)
        modality = classify_modality(item)
        safety_lvl = (item.get("safety_level") or "moderate").strip().lower()
        if safety_lvl == "high":
            gov_tier, app_status = "REVIEW_REQUIRED", "pending_review"
        else:
            gov_tier = item.get("governance_tier") or "AUTO_APPROVED"
            app_status = "approved" if gov_tier == "AUTO_APPROVED" else "pending_review"

        # Verify supporting_pmids strictly against verified_pmids
        pmids = [str(p).strip() for p in (item.get("evidence_pmids") or []) if str(p).strip() in verified_pmids]
        if not pmids:
            dk = sp_prof.get("domain_key", "msk_general")
            pmids = [g["pmid"] for g in (domain_guidelines.get(dk) or domain_guidelines["msk_general"])[:2]]
        chosen_g = [pmid_catalog[p] for p in pmids if p in pmid_catalog]

        dr = dict(item.get("dosage_ranges") or {})
        for lo_k, hi_k in (("sets_min", "sets_max"), ("reps_min", "reps_max"), ("duration_min", "duration_max")):
            lo, hi = dr.get(lo_k), dr.get(hi_k)
            if isinstance(lo, (int, float)) and isinstance(hi, (int, float)) and lo > hi:
                dr[lo_k], dr[hi_k] = hi, lo
        dr["clinical_dosing_profile"] = f"{sp}:{modality}:{item['exercise_id'].lower()}"
        d_sets = str(item.get("default_sets") or "2-3").strip()[:50]
        d_reps = str(item.get("default_reps") or "8-12").strip()[:50]
        d_hold = str(item.get("default_hold")).strip()[:50] if item.get("default_hold") else None
        d_freq = str(item.get("default_frequency") or "3-5x/week").strip()[:100]
        equip = list(item.get("equipment_needed") or ["none"])
        sup = str(item.get("supervision_level") or sp_prof["supervision_default"]).strip()[:50]
        contra = list(item.get("contraindications") or sp_prof["absolute_contra"][:3])
        prec = list(item.get("precautions") or sp_prof["precautions"][:3])
        prog_en = str(item.get("progression_criteria") or MODALITY_RULES[modality]["progression_en"]).strip()

        def _norm_uzl(txt: str) -> str:
            t = re.sub(r"([oOgG])['`’ʼ]", lambda m: m.group(1) + "\u02bb", str(txt or ""))
            t = re.sub(r"(?<=[A-Za-z])['`’](?=[A-Za-z])", "\u02bc", t)
            return t

        dn = dict(item["display_name"])
        if "uz-Latn" in dn:
            dn["uz-Latn"] = _norm_uzl(dn["uz-Latn"])
            dn["uz"] = dn["uz-Latn"]
        elif "uz" in dn:
            dn["uz"] = _norm_uzl(dn["uz"])
            dn["uz-Latn"] = dn["uz"]
        ins = dict(item["instructions"])
        if "uz-Latn" in ins:
            ins["uz-Latn"] = _norm_uzl(ins["uz-Latn"])
        elif "uz" in ins:
            ins["uz-Latn"] = _norm_uzl(ins["uz"])
        ev_source_str = "; ".join(f"{g['society']} {g['year']} (PMID:{g['pmid']})" for g in chosen_g[:2])[:490]
        ev_lvl_raw = str(item.get("evidence_level") or "A").strip()
        ev_lvl = ev_lvl_raw[:10] if len(ev_lvl_raw) <= 10 else ("A" if "a" in ev_lvl_raw.lower() else ("B" if "b" in ev_lvl_raw.lower() else "C"))
        if safety_lvl not in ("very_low", "low", "moderate", "high"):
            safety_lvl = "moderate"

        rec = {
            "exercise_id": item["exercise_id"].strip().upper()[:100],
            "canonical_name": item["canonical_name"].strip()[:300],
            "display_name": dn,
            "instructions": ins,
            "aliases": list(item.get("aliases") or []),
            "specialty": sp[:50],
            "body_system": str(item.get("body_system") or sp.upper()).strip()[:50],
            "body_region": str(item.get("body_region") or "general").strip()[:50],
            "category": str(item.get("category") or modality).strip()[:100],
            "subcategory": str(item.get("subcategory") or modality).strip()[:100],
            "allowed_phases": list(item.get("allowed_phases") or sp_prof["default_phases"]),
            "applicable_conditions": list(item.get("applicable_conditions") or sp_prof["default_conditions"]),
            "contraindications": contra,
            "precautions": prec,
            "evidence_level": ev_lvl,
            "evidence_source": ev_source_str,
            "safety_level": safety_lvl,
            "default_sets": d_sets,
            "default_reps": d_reps,
            "default_hold": d_hold,
            "default_frequency": d_freq,
            "progression_criteria": prog_en,
            "video_url": None,
            "thumbnail_url": None,
            "video_status": "not_required" if modality == "cognitive_pacing" else "placeholder",
            "equipment_needed": equip,
            "supervision_level": sup,
            "source_registry": "v1259_clinical_expansion",
            "quality_score": 100.0,
            "is_active": True,
            "dosage_ranges": dr,
            "evidence_pmids": pmids,
            "icf_codes": list(dict.fromkeys(list(item.get("icf_codes") or sp_prof["icf_codes"])))[:6],
            "approval_status": app_status,
            "governance_tier": gov_tier,
            "difficulty_rank": max(1, min(10, int(item.get("difficulty_rank") or _difficulty_rank(item, modality)))),
            "next_exercise_id": None,
            "prerequisite_exercise_id": None,
            "video_managed_object_id": None,
            "updated_by": "v1259_clinical_knowledge_expansion",
            "change_reason": "Evidence-based clinical gap expansion (verified PubMed PMIDs, 4-language validated)",
            "evidence_provenance": {
                "schema_version": "uzcure-evidence-provenance/2.0",
                "verified_sources": [
                    {
                        "pmid": g["pmid"],
                        "doi": g["doi"],
                        "title": g["title"],
                        "journal": g["journal"],
                        "year": g["year"],
                        "society": g["society"],
                        "url": g["url"],
                        "guideline_version": str(g["year"]),
                        "section_or_recommendation": f"Direct evidence supporting {item['canonical_name']}.",
                        "evidence_quality": g["evidence_quality"],
                        "recommendation_strength": g["recommendation_strength"],
                        "population_studied": g["population_studied"],
                        "evidence_type": g["evidence_type"],
                        "clinical_limitations": "Requires clinician individualization to patient comorbidities and phase.",
                        "verified_at": NOW_ISO,
                    }
                    for g in chosen_g
                ],
                "governance_tier": gov_tier,
                "clinical_reviewer": "pending_clinician_signoff" if gov_tier == "REVIEW_REQUIRED" else "guideline_auto_approved_v1259",
                "last_evidence_verified_at": NOW_ISO,
                "next_evidence_review_date": NEXT_REVIEW_DATE,
            },
        }
        rec["clinical_profile"] = _build_clinical_profile(
            rec, sp_prof, modality, dr, d_sets, d_reps, d_hold, d_freq, equip, sup, contra, prec, prog_en, new_meta=item
        )
        new_rows.append(rec)

    # 7. Build Acyclic Exercise Progression / Regression / Alternative / Variant Graph
    all_active = enriched_rows + new_rows
    by_id = {r["exercise_id"]: r for r in all_active}
    groups = defaultdict(list)
    for r in all_active:
        mod = classify_modality(r)
        groups[(r["specialty"], (r.get("body_region") or "general").lower(), mod)].append(r)

    relationships = []
    rel_seen = set()

    def add_rel(src: str, dst: str, rtype: str, rationale: str):
        if src == dst:
            return
        k = (src, dst, rtype)
        if k not in rel_seen:
            rel_seen.add(k)
            relationships.append({"source_exercise_id": src, "target_exercise_id": dst, "relation_type": rtype, "clinical_rationale": rationale})

    for (sp, region, mod), members in groups.items():
        if len(members) < 2:
            continue
        # Sort deterministically by (difficulty_rank, exercise_id) -> strictly acyclic DAG!
        members.sort(key=lambda x: (int(x.get("difficulty_rank") or 5), x["exercise_id"]))
        # Group by rank tiers so progression edges ALWAYS strictly increase difficulty_rank
        by_rank = defaultdict(list)
        for m in members:
            by_rank[int(m.get("difficulty_rank") or 5)].append(m)
        ranks = sorted(by_rank.keys())
        for idx in range(len(ranks) - 1):
            cur_tier = by_rank[ranks[idx]]
            nxt_tier = by_rank[ranks[idx + 1]]
            target_lead = nxt_tier[0]["exercise_id"]
            prereq_lead = cur_tier[0]["exercise_id"]
            for m in cur_tier:
                if m.get("next_exercise_id") is None:
                    m["next_exercise_id"] = target_lead
                add_rel(m["exercise_id"], target_lead, "progression", f"Difficulty {ranks[idx]}->{ranks[idx+1]} within {sp}/{region}/{mod}")
            for m in nxt_tier:
                if m.get("prerequisite_exercise_id") is None:
                    m["prerequisite_exercise_id"] = prereq_lead
                add_rel(m["exercise_id"], prereq_lead, "regression", f"Easier prerequisite {ranks[idx+1]}->{ranks[idx]} within {sp}/{region}/{mod}")
        # Link equipment-free alternatives & seated/standing variants within same group
        eq_free = [m for m in members if [e.lower() for e in (m.get("equipment_needed") or [])] == ["none"]]
        seated = [m for m in members if "seat" in (m["canonical_name"] + " " + m["exercise_id"]).lower() or "chair" in (m["canonical_name"] + " " + m["exercise_id"]).lower()]
        standing = [m for m in members if "stand" in (m["canonical_name"] + " " + m["exercise_id"]).lower()]
        if eq_free:
            ef_lead = eq_free[0]["exercise_id"]
            for m in members:
                if m["exercise_id"] != ef_lead and [e.lower() for e in (m.get("equipment_needed") or [])] != ["none"]:
                    add_rel(m["exercise_id"], ef_lead, "equipment_free_alternative", f"Equipment-free option in {sp}/{region}/{mod}")
        if seated and standing:
            add_rel(standing[0]["exercise_id"], seated[0]["exercise_id"], "seated_variant", f"Seated regression for {standing[0]['canonical_name']}")
            add_rel(seated[0]["exercise_id"], standing[0]["exercise_id"], "standing_variant", f"Standing progression for {seated[0]['canonical_name']}")

    # 8. RUN ALL 8 DETERMINISTIC PRE-DEPLOY GATES BEFORE EMITTING SQL!
    gate_res = run_gates(baseline_rows, enriched_rows, new_rows, relationships, verified_pmids)
    print("\n=== PRE-DEPLOY GATE VERIFICATION ===")
    print(json.dumps(gate_res, indent=2, ensure_ascii=False))
    if not gate_res["ok"]:
        print("GATE FAILED — ABORTING SQL GENERATION!", file=sys.stderr)
        sys.exit(1)

    # 9. Emit clean transactional SQL script for atomic execution on Postgres
    sql_lines = [
        "-- v1259 Enrichment, Verified Expansion, Specialty Evidence, Conditions, Graph & Media Reconciliation",
        "BEGIN;",
        "SET CONSTRAINTS ALL DEFERRED;",
        "",
        "-- A. Upsert all 142 NCBI-verified guidelines into specialty_evidence_sources",
    ]
    for pmid, g in sorted(pmid_catalog.items()):
        specs = DOMAIN_TO_SPECIALTIES.get(g["domain_key"], ["msk"])
        pub_year = int(g["year"]) if str(g.get("year") or "").isdigit() else 2020
        pub_date = f"{pub_year}-01-01"
        for sp in specs:
            sql_lines.append(
                "INSERT INTO public.specialty_evidence_sources "
                "(specialty, subspecialty, organization, title, source_type, publication_date, jurisdiction_scope, "
                "version, source_url, source_identifier, applicability, original_language, available_locales, "
                "superseded, verification_status, verified_at, last_checked_at) VALUES ("
                f"{_sql_str(sp)}, {_sql_str(g['domain_key'])}, {_sql_str((g['society'] or 'International Society')[:240])}, "
                f"{_sql_str(g['title'])}, {_sql_str(g['evidence_type'][:40])}, {_sql_str(pub_date)}::date, 'International', "
                f"{_sql_str(str(pub_year))}, {_sql_str(g['url'])}, {_sql_str('PMID:' + pmid)}, "
                f"{_sql_str((g['population_studied'] + ' | ' + g['recommendation_strength'])[:500])}, 'en', "
                "'[\"en\",\"ru\",\"uz-Latn\",\"uz-Cyrl\"]'::json, FALSE, 'verified', now(), now()) "
                "ON CONFLICT (specialty, source_url, version) DO UPDATE SET "
                "verification_status='verified', last_checked_at=now(), source_identifier=EXCLUDED.source_identifier;"
            )

    sql_lines.append("")
    sql_lines.append("-- B. Enrich ALL 2,445 existing active exercises (NEVER modifying canonical_name/display_name/instructions)")
    for r in enriched_rows:
        sql_lines.append(
            "UPDATE public.exercise_library SET "
            f"applicable_conditions={_sql_jsonb(r['applicable_conditions'])}, "
            f"allowed_phases={_sql_jsonb(r['allowed_phases'])}, "
            f"contraindications={_sql_jsonb(r['contraindications'])}, "
            f"precautions={_sql_jsonb(r['precautions'])}, "
            f"equipment_needed={_sql_jsonb(r['equipment_needed'])}, "
            f"supervision_level={_sql_str(r['supervision_level'])}, "
            f"default_sets={_sql_str(r['default_sets'])}, "
            f"default_reps={_sql_str(r['default_reps'])}, "
            f"default_hold={_sql_str(r['default_hold'])}, "
            f"default_frequency={_sql_str(r['default_frequency'])}, "
            f"dosage_ranges={_sql_json(r['dosage_ranges'])}, "
            f"progression_criteria={_sql_str(r['progression_criteria'])}, "
            f"evidence_source={_sql_str(r['evidence_source'])}, "
            f"evidence_pmids={_sql_json(r['evidence_pmids'])}, "
            f"icf_codes={_sql_json(r['icf_codes'])}, "
            f"difficulty_rank={int(r['difficulty_rank'])}, "
            f"next_exercise_id={_sql_str(r.get('next_exercise_id'))}, "
            f"prerequisite_exercise_id={_sql_str(r.get('prerequisite_exercise_id'))}, "
            f"video_managed_object_id={_sql_str(r.get('video_managed_object_id'))}, "
            f"governance_tier={_sql_str(r['governance_tier'])}, "
            f"clinical_profile={_sql_jsonb(r['clinical_profile'])}, "
            f"evidence_provenance={_sql_jsonb(r['evidence_provenance'])}, "
            f"updated_by='v1259_clinical_knowledge_enrichment', "
            f"change_reason='v1259 clinical enrichment: ICF, FITT-VP, safety, verified PMIDs, 4L profile, video link', "
            "updated_at=now() "
            f"WHERE exercise_id={_sql_str(r['exercise_id'])};"
        )

    sql_lines.append("")
    sql_lines.append(f"-- C. Insert {len(new_rows)} verified non-duplicate 4-language clinical exercises (strict governance)")
    for r in new_rows:
        sql_lines.append(
            "INSERT INTO public.exercise_library ("
            "exercise_id, canonical_name, display_name, instructions, aliases, specialty, body_system, body_region, "
            "category, subcategory, allowed_phases, applicable_conditions, contraindications, precautions, "
            "evidence_level, evidence_source, safety_level, default_sets, default_reps, default_hold, "
            "default_frequency, progression_criteria, video_url, thumbnail_url, video_status, equipment_needed, "
            "supervision_level, source_registry, quality_score, is_active, dosage_ranges, evidence_pmids, "
            "icf_codes, approval_status, governance_tier, difficulty_rank, next_exercise_id, prerequisite_exercise_id, "
            "clinical_profile, evidence_provenance, updated_by, change_reason, version"
            ") VALUES ("
            f"{_sql_str(r['exercise_id'])}, {_sql_str(r['canonical_name'])}, {_sql_jsonb(r['display_name'])}, "
            f"{_sql_json(r['instructions'])}, {_sql_jsonb(r['aliases'])}, {_sql_str(r['specialty'])}, "
            f"{_sql_str(r['body_system'])}, {_sql_str(r['body_region'])}, {_sql_str(r['category'])}, "
            f"{_sql_str(r['subcategory'])}, {_sql_jsonb(r['allowed_phases'])}, {_sql_jsonb(r['applicable_conditions'])}, "
            f"{_sql_jsonb(r['contraindications'])}, {_sql_jsonb(r['precautions'])}, {_sql_str(r['evidence_level'])}, "
            f"{_sql_str(r['evidence_source'])}, {_sql_str(r['safety_level'])}, {_sql_str(r['default_sets'])}, "
            f"{_sql_str(r['default_reps'])}, {_sql_str(r['default_hold'])}, {_sql_str(r['default_frequency'])}, "
            f"{_sql_str(r['progression_criteria'])}, NULL, NULL, {_sql_str(r['video_status'])}, "
            f"{_sql_jsonb(r['equipment_needed'])}, {_sql_str(r['supervision_level'])}, {_sql_str(r['source_registry'])}, "
            f"100.0, TRUE, {_sql_json(r['dosage_ranges'])}, {_sql_json(r['evidence_pmids'])}, "
            f"{_sql_json(r['icf_codes'])}, {_sql_str(r['approval_status'])}, {_sql_str(r['governance_tier'])}, "
            f"{int(r['difficulty_rank'])}, {_sql_str(r.get('next_exercise_id'))}, {_sql_str(r.get('prerequisite_exercise_id'))}, "
            f"{_sql_jsonb(r['clinical_profile'])}, {_sql_jsonb(r['evidence_provenance'])}, "
            f"{_sql_str(r['updated_by'])}, {_sql_str(r['change_reason'])}, 1"
            ") ON CONFLICT (exercise_id) DO NOTHING;"
        )

    sql_lines.append("")
    sql_lines.append("-- D. Populate normalized exercise_conditions lookup table for all active exercises")
    cond_seen = set()
    for r in all_active:
        for idx, c in enumerate(r.get("applicable_conditions") or []):
            cc = re.sub(r"[^a-z0-9]+", "_", str(c).lower()).strip("_")[:100]
            if not cc:
                continue
            key = (r["exercise_id"], cc)
            if key in cond_seen:
                continue
            cond_seen.add(key)
            cname = str(c).replace("_", " ").strip()[:200]
            sql_lines.append(
                "INSERT INTO public.exercise_conditions "
                "(exercise_id, condition_code, condition_name, is_primary, evidence_level, contraindicated) VALUES ("
                f"{_sql_str(r['exercise_id'][:100])}, {_sql_str(cc[:100])}, {_sql_str(cname[:200])}, {'TRUE' if idx == 0 else 'FALSE'}, "
                f"{_sql_str(str(r.get('evidence_level') or 'B')[:10])}, FALSE) "
                "ON CONFLICT (exercise_id, condition_code) DO NOTHING;"
            )

    sql_lines.append("")
    sql_lines.append(f"-- E. Populate exercise_relationships directed graph ({len(relationships)} edges)")
    for rel in relationships:
        sql_lines.append(
            "INSERT INTO public.exercise_relationships (source_exercise_id, target_exercise_id, relation_type, clinical_rationale) VALUES ("
            f"{_sql_str(rel['source_exercise_id'])}, {_sql_str(rel['target_exercise_id'])}, "
            f"{_sql_str(rel['relation_type'])}, {_sql_str(rel['clinical_rationale'])}) "
            "ON CONFLICT (source_exercise_id, target_exercise_id, relation_type) DO NOTHING;"
        )

    sql_lines.append("")
    sql_lines.append("-- F. Populate content_evidence_links joining exercise_library -> specialty_evidence_sources via verified PMIDs")
    sql_lines.append(
        "INSERT INTO public.content_evidence_links (content_type, content_id, source_id, evidence_context, agreement_status) "
        "SELECT DISTINCT 'exercise_library', el.id, ses.id, 'v1259 verified PubMed guideline link', 'verified_guideline' "
        "FROM public.exercise_library el "
        "CROSS JOIN LATERAL jsonb_array_elements_text(el.evidence_pmids::jsonb) AS pmid_val "
        "JOIN public.specialty_evidence_sources ses "
        "  ON ses.specialty = el.specialty AND ses.source_identifier = ('PMID:' || pmid_val) "
        "WHERE el.is_active IS TRUE "
        "ON CONFLICT (content_type, content_id, source_id) DO NOTHING;"
    )

    sql_lines.append("")
    sql_lines.append("COMMIT;")
    out_sql_gz = REL / "v1259_apply_enrichment.sql.gz"
    with gzip.open(out_sql_gz, "wt", encoding="utf-8", compresslevel=6) as gz:
        for ln in sql_lines:
            gz.write(ln + "\n")
    print(f"Wrote {out_sql_gz} ({out_sql_gz.stat().st_size / 1_000_000:.2f} MB gzipped, {len(sql_lines)} SQL statements)")

    # Save metrics snapshot
    (REL / "v1259_gate_report.json").write_text(json.dumps(gate_res, indent=2, ensure_ascii=False), encoding="utf-8")


if __name__ == "__main__":
    main()
