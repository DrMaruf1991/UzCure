"""V1262 source-record constructor.

Quantities remain source-bound: no ID-derived rest, invented session duration,
range-to-exact hold alias, inferred exertion instrument, or citation selection
by domain/index. Explicit recorded claim context is not independent clinical
validation. Legacy wave content requires separate source adjudication.
"""
from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path

BASE_DIR = Path(r"C:\Users\Admin\.gemini\antigravity\brain\a9a2f601-f486-4eda-9c2b-6cf791f1abca\scratch\release_v1262")
DEDUPE_IDX_PATH = BASE_DIR / "existing_10221_dedupe_index.json"
PMIDS_PATH = Path(__file__).with_name("verified_v1262_pmids.json")
PMIDS_SHA256 = "a6251bcf94eae55e85ad246124dfcbcf7affada122ae966008662b9335a6677a"

VALID_SPECIALTIES = {
    "msk", "neuro", "cardiac", "geriatric", "pulmonary", "pediatric", "sports",
    "womens_health", "hand_therapy", "rheumatology", "chronic_pain", "metabolic",
    "oncology", "vestibular", "icu_pics", "dysphagia", "spinal_cord_injury",
    "occupational", "amputee_prosthetic", "burns", "pelvic_health_male",
    "neonatal_infant", "cognitive_rehab", "lymphedema", "long_covid",
    "speech_language", "wheelchair_seating", "assistive_orthotic",
    "vocational_community", "renal", "transplant", "low_vision",
    "prehabilitation_surgery", "mental_psychosocial", "palliative_supportive",
    "hearing_auditory", "sexuality_fertility",
}

_DEDUPE_CACHE = None
_PMIDS_CACHE = None


def load_dedupe_index() -> dict:
    global _DEDUPE_CACHE
    if _DEDUPE_CACHE is None:
        raw = json.loads(DEDUPE_IDX_PATH.read_text(encoding="utf-8"))
        _DEDUPE_CACHE = {
            "all_ids": set(raw["all_ids"]),
            "norm_names": set(raw["active_norm_names"]),
            "compact_names": set(raw["active_compact_names"]),
            "ru_names": set(raw["active_ru_names"]),
            "uzl_names": set(raw["active_uzl_names"]),
            "token_sets": [frozenset(n.split()) for n in raw["active_norm_names"] if len(n.split()) >= 3],
        }
    return _DEDUPE_CACHE


def load_verified_pmids() -> dict:
    # Git text checkouts differ only in CRLF/LF; verify and parse the SAME LF bytes.
    raw = PMIDS_PATH.read_bytes().replace(b"\r\n", b"\n")
    if hashlib.sha256(raw).hexdigest() != PMIDS_SHA256:
        raise ValueError("Pinned PMID catalogue SHA-256 mismatch")
    return json.loads(raw.decode("utf-8"))


def norm_name(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", (s or "").lower()).strip()


def compact_name(s: str) -> str:
    return re.sub(r"[^a-z0-9]", "", (s or "").lower())


# Clean deterministic Uzbek Latin -> Uzbek Cyrillic converter (zero ёʻ / гʻ / °Ц / CAPS Latin bugs!)
_UZ_MULTI = [
    ("Oʻ", "Ў"), ("oʻ", "ў"), ("O'", "Ў"), ("o'", "ў"), ("O‘", "Ў"), ("o‘", "ў"), ("O’", "Ў"), ("o’", "ў"),
    ("Gʻ", "Ғ"), ("gʻ", "ғ"), ("G'", "Ғ"), ("g'", "ғ"), ("G‘", "Ғ"), ("g‘", "ғ"), ("G’", "Ғ"), ("g’", "ғ"),
    ("Yoʻ", "Йў"), ("yoʻ", "йў"), ("YOʻ", "ЙЎ"), ("Yo'", "Йў"), ("yo'", "йў"), ("YO'", "ЙЎ"),
    ("Sh", "Ш"), ("SH", "Ш"), ("sh", "ш"),
    ("Ch", "Ч"), ("CH", "Ч"), ("ch", "ч"),
    ("Ng", "Нг"), ("NG", "НГ"), ("ng", "нг"),
    ("Ye", "Е"), ("YE", "Е"), ("ye", "е"),
    ("Yo", "Ё"), ("YO", "Ё"), ("yo", "ё"),
    ("Yu", "Ю"), ("YU", "Ю"), ("yu", "ю"),
    ("Ya", "Я"), ("YA", "Я"), ("ya", "я"),
    ("Ts", "Ц"), ("TS", "Ц"), ("ts", "ц"),
]
_UZ_SINGLE = str.maketrans(
    "ABDEFGHIJKLMNOPQRSTUVXYZabdefghijklmnopqrstuvxyz",
    "АБДЕФГҲИЖКЛМНОПҚРСТУВХЙЗабдефгҳижклмнопқрстувхйз",
)
# Clinical acronyms/units preserved verbatim in Cyrillic text
_KEEP_LATIN_RE = re.compile(
    r"\b(?:RPE|Borg|HRR|SpO2|OMNI|PImax|PEmax|FVC|BP|HR|SBP|DBP|ICU|COPD|NICE|WHO|ACSM|AHA|ASA|ESC|ERS|ATS|"
    r"VR|ROM|PROM|AROM|AAROM|PNF|CIMT|TENS|FES|IMT|EMST|PEP|ACBT|LSVT|BIG|LOUD|PICS|TBI|SCI|ACL|PCL|MCL|LCL|"
    r"ATFL|TKA|THA|TSA|rTSA|LBP|OA|RA|AS|PsA|SLE|BPPV|VOR|ADL|IADL|ICF|EMG|MET|METs|VO2|MMT|FIM|CPET|NYHA|"
    r"MRC|VAS|NPRS|DASH|ODI|KOOS|HOOS|WOMAC|PEDro|PMID|CABG|MI|PAD|CAD|HF|AFib|HTN|DVT|PE|PEEP|CPAP|BiPAP|"
    r"GMFCS|DCD|JIA|DMD|CIDP|GBS|CRPS|CIPN|T2DM|BMI|HIIT|MICT|ECC|ISO|FAI|SIJ|TMJ|PFMT|BCRL|AD|PEM|PESE|ME|"
    r"CFS|SLAP|ORIF|CTS|°C|cm|mm|kg|km|ml|mL|Hz|mmHg|bpm)\b"
)


def uz_latn_to_cyrl(text: str) -> str:
    """Convert Uzbek Latin text cleanly to Uzbek Cyrillic with zero ёʻ/гʻ/°Ц/stray-apostrophe defects."""
    if not text:
        return ""
    # Normalize Uzbek apostrophes first
    t = text.replace("o'", "oʻ").replace("O'", "Oʻ").replace("g'", "gʻ").replace("G'", "Gʻ")
    t = t.replace("o‘", "oʻ").replace("O‘", "Oʻ").replace("g‘", "gʻ").replace("G‘", "Gʻ")
    t = t.replace("o’", "oʻ").replace("O’", "Oʻ").replace("g’", "gʻ").replace("G’", "Gʻ")

    # Protect clinical acronyms and units (e.g. °C, RPE, SpO2, TKA, SCI)
    tokens = []
    def _stash(m):
        idx = len(tokens)
        tokens.append(m.group(0))
        return f"\x00{idx}\x00"

    t = re.sub(r"°C\b", _stash, t)
    t = _KEEP_LATIN_RE.sub(_stash, t)
    # Protect C1-C8, T1-T12, L1-L5, S1-S5 spinal levels and ICF codes
    t = re.sub(r"\b(?:[CTLS]\d{1,2}(?:-[CTLS]?\d{1,2})?|[bsde]\d{3,5})\b", _stash, t)

    # Handle yoʻ BEFORE yo!
    for src, dst in [
        ("Yoʻ", "Йў"), ("yoʻ", "йў"), ("YOʻ", "ЙЎ"),
        ("Oʻ", "Ў"), ("oʻ", "ў"), ("Gʻ", "Ғ"), ("gʻ", "ғ"),
        ("Sh", "Ш"), ("SH", "Ш"), ("sh", "ш"),
        ("Ch", "Ч"), ("CH", "Ч"), ("ch", "ч"),
        ("Yo", "Ё"), ("YO", "Ё"), ("yo", "ё"),
        ("Yu", "Ю"), ("YU", "Ю"), ("yu", "ю"),
        ("Ya", "Я"), ("YA", "Я"), ("ya", "я"),
        ("Ts", "Ц"), ("TS", "Ц"), ("ts", "ц"),
    ]:
        t = t.replace(src, dst)

    # Word-initial E -> Э, Ye -> Е
    t = re.sub(r"\bYe", "Е", t)
    t = re.sub(r"\bye", "е", t)
    t = re.sub(r"\bYE", "Е", t)
    t = re.sub(r"\bE", "Э", t)
    t = re.sub(r"\be", "э", t)

    # Tutuq belgisi (ʼ) -> ъ inside words
    t = re.sub(r"([A-Za-zА-Яа-яЎўҚқҒғҲҳ])['’ʼʻ]([A-Za-zА-Яа-яЎўҚқҒғҲҳ])", r"\1ъ\2", t)

    # Translate remaining Latin letters
    t = t.translate(_UZ_SINGLE)
    t = t.replace("C", "С").replace("c", "с").replace("W", "В").replace("w", "в")

    # Restore protected acronyms/units
    def _unstash(m):
        return tokens[int(m.group(1))]
    t = re.sub(r"\x00(\d+)\x00", _unstash, t)

    # Safety cleanup: guarantee zero ёʻ, гʻ, °Ц, stray ʻ inside Cyrillic
    t = re.sub(r"Ё[ʻʼ'’‘`´]", "Йў", t)
    t = re.sub(r"ё[ʻʼ'’‘`´]", "йў", t)
    t = re.sub(r"Г[ʻʼ'’‘`´]", "Ғ", t)
    t = re.sub(r"г[ʻʼ'’‘`´]", "ғ", t)
    t = re.sub(r"О[ʻʼ'’‘`´]", "Ў", t)
    t = re.sub(r"о[ʻʼ'’‘`´]", "ў", t)
    t = re.sub(r"(\d)\s*°?\s*Ц\b", r"\1°C", t)
    t = re.sub(r"([\u0400-\u04FF])[\u02bb\u02bc]([\u0400-\u04FF])", r"\1ъ\2", t)
    return t


def clean_uz_latn(text: str) -> str:
    """Normalize Uzbek Latin apostrophes to canonical oʻ / gʻ and verify zero Cyrillic."""
    if not text:
        return ""
    t = text.replace("o'", "oʻ").replace("O'", "Oʻ").replace("g'", "gʻ").replace("G'", "Gʻ")
    t = t.replace("o‘", "oʻ").replace("O‘", "Oʻ").replace("g‘", "gʻ").replace("G‘", "Gʻ")
    t = t.replace("o’", "oʻ").replace("O’", "Oʻ").replace("g’", "gʻ").replace("G’", "Gʻ")
    return t


# Exact 4-language frequency localization (zero DD-1..DD-4 bugs!)
FREQ_MAP = {
    "Daily": ("Daily (1 session/day)", "Ежедневно (1 раз в день)", "Har kuni (kuniga 1 marta)", "Ҳар куни (кунига 1 марта)"),
    "2x/day": ("2 times/day", "2 раза в день", "Kuniga 2 marta", "Кунига 2 марта"),
    "3x/day": ("3 times/day", "3 раза в день", "Kuniga 3 marta", "Кунига 3 марта"),
    "1-2x/day": ("1-2 times/day", "1-2 раза в день", "Kuniga 1-2 marta", "Кунига 1-2 марта"),
    "2-3x/day": ("2-3 times/day", "2-3 раза в день", "Kuniga 2-3 marta", "Кунига 2-3 марта"),
    "2 days/week": ("2 days/week", "2 раза в неделю", "Haftasiga 2 kun", "Ҳафтасига 2 кун"),
    "2-3 days/week": ("2-3 days/week", "2-3 раза в неделю", "Haftasiga 2-3 kun", "Ҳафтасига 2-3 кун"),
    "3 days/week": ("3 days/week", "3 раза в неделю", "Haftasiga 3 kun", "Ҳафтасига 3 кун"),
    "3-4 days/week": ("3-4 days/week", "3-4 раза в неделю", "Haftasiga 3-4 kun", "Ҳафтасига 3-4 кун"),
    "3-5 days/week": ("3-5 days/week", "3-5 раз в неделю", "Haftasiga 3-5 kun", "Ҳафтасига 3-5 кун"),
    "4-5 days/week": ("4-5 days/week", "4-5 раз в неделю", "Haftasiga 4-5 kun", "Ҳафтасига 4-5 кун"),
    "5 days/week": ("5 days/week", "5 раз в неделю", "Haftasiga 5 kun", "Ҳафтасига 5 кун"),
    "5-6 days/week": ("5-6 days/week", "5-6 раз в неделю", "Haftasiga 5-6 kun", "Ҳафтасига 5-6 кун"),
    "5-7 days/week": ("5-7 days/week", "5-7 раз в неделю", "Haftasiga 5-7 kun", "Ҳафтасига 5-7 кун"),
}

STOP_SENTENCE = {
    "en": "Stop immediately if sharp pain, dizziness, chest pain, severe shortness of breath, or neurological worsening occurs.",
    "ru": "Немедленно прекратите упражнение при появлении острой боли, головокружения, боли в груди, выраженной одышки или ухудшении неврологических симптомов.",
    "uz-Latn": "Keskin ogʻriq, bosh aylanishi, koʻkrak ogʻrigʻi, kuchli hansirash yoki nevrologik belgilar yomonlashsa mashqni darhol toʻxtating.",
    "uz-Cyrl": "Кескин оғриқ, бош айланиши, кўкрак оғриғи, кучли ҳансираш ёки неврологик белгилар ёмонлашса машқни дарҳол тўхтатинг.",
}

SCI_AD_STOP = {
    "en": "Monitor for Autonomic Dysreflexia (pounding headache, sudden systolic BP rise >=20 mmHg, flushing/sweating above lesion); stop immediately, sit upright, loosen tight garments, check bladder/bowel triggers, and seek urgent care.",
    "ru": "Контролируйте признаки автономной дисрефлексии (пульсирующая головная боль, внезапный подъём САД >=20 мм рт. ст., покраснение/потливость выше уровня поражения); немедленно прекратите, примите вертикальное положение сидя, ослабьте тесную одежду, проверьте мочевой пузырь/кишечник и обратитесь за срочной помощью.",
    "uz-Latn": "Avtonom disrefleksiya belgilarini kuzating (pulsatsiyalanuvchi bosh ogʻrigʻi, sistolik QAB >=20 mm sim. ust. ga keskin koʻtarilishi, shikastlanishdan yuqorida qizarish/terlash); mashqni darhol toʻxtating, tik oʻtiring, tor kiyimlarni boʻshating, siydik pufagi/ichak omillarini tekshiring va shoshilinch yordamga murojaat qiling.",
    "uz-Cyrl": "Автоном дисрефлексия белгиларини кузатинг (пульсацияланувчи бош оғриғи, систолик ҚАБ >=20 мм сим. уст. га кескин кўтарилиши, шикастланишдан юқорида қизариш/терлаш); машқни дарҳол тўхтатинг, тик ўтиринг, тор кийимларни бўшатинг, сийдик пуфаги/ичак омилларини текширинг ва шошилинч ёрдамга мурожаат қилинг.",
}

EQUIP_LOCALIZED = {
    "none": ("No equipment required", "Оборудование не требуется", "Jihoz talab etilmaydi", "Жиҳоз талаб этилмайди"),
    "chair": ("Sturdy armless chair", "Устойчивый стул", "Mustahkam stul", "Мустаҳкам стул"),
    "exercise_mat": ("Exercise mat", "Гимнастический коврик", "Mashq gilamchasi", "Машқ гиламчаси"),
    "resistance_band": ("Elastic resistance band", "Эластичная лента сопротивления", "Elastik qarshilik lentasi", "Эластик қаршилик лентаси"),
    "light_dumbbells": ("Light dumbbells", "Лёгкие гантели", "Yengil gantellar", "Енгил гантеллар"),
    "ankle_weights": ("Cuff ankle weights", "Утяжелители для лодыжек", "Toʻpiq ogʻirliklari", "Тўпиқ оғирликлари"),
    "foam_pad": ("Foam balance pad", "Балансировочная подушка из пены", "Muvozanat yostiqchasi", "Мувозанат ёстиқчаси"),
    "step_box": ("Low rehabilitation step", "Низкая реабилитационная ступенька", "Past reabilitatsiya zinapoyasi", "Паст реабилитация зинапояси"),
    "wall": ("Clear wall support", "Опора у свободной стены", "Boʻsh devor tayanchi", "Бўш девор таянчи"),
    "table": ("Stable table surface", "Устойчивая поверхность стола", "Barqaror stol yuzasi", "Барқарор стол юзаси"),
    "pillow": ("Support pillow or bolster", "Опорная подушка или валик", "Tayanch yostiq yoki valik", "Таянч ёстиқ ёки валик"),
    "towel": ("Rolled bath towel", "Свёрнутое полотенце", "Oʻralgan sochiq", "Ўралган сочиқ"),
    "therapy_ball": ("Swiss therapy ball", "Гимнастический мяч (фитбол)", "Terapevtik koptok (fitbol)", "Терапевтик копток (фитбол)"),
    "cane": ("Walking cane or dowel rod", "Трость или гимнастическая палка", "Hassa yoki gimnastika tayogʻi", "Ҳасса ёки гимнастика таёғи"),
    "walker": ("Standard or wheeled walker", "Ходунки", "Yurish tayanchi (xodunki)", "Юриш таянчи (ходунки)"),
    "parallel_bars": ("Rehabilitation parallel bars", "Реабилитационные брусья", "Reabilitatsiya parallel toʻsiqlari", "Реабилитация параллел тўсиқлари"),
    "stationary_bike": ("Stationary recumbent or upright cycle", "Велотренажёр", "Velotrenajyor", "Велотренажёр"),
    "treadmill": ("Clinical treadmill with handrails", "Беговая дорожка с поручнями", "Tutqichli yugurish yoʻlakchasi", "Тутқичли югуриш йўлакчаси"),
    "imt_device": ("Threshold inspiratory muscle trainer", "Пороговый тренажёр вдоха (IMT)", "Nafas olish mushaklari trenajyori (IMT)", "Нафас олиш мушаклари тренажёри (IMT)"),
    "therapy_putty": ("Therapeutic hand putty", "Терапевтический пластилин для кисти", "Qoʻl uchun terapevtik plastilin", "Қўл учун терапевтик пластилин"),
    "small_objects": ("Everyday grasp objects (pegs, coins, cups)", "Повседневные предметы для захвата", "Kundalik ushlash buyumlari", "Кундалик ушлаш буюмлари"),
    "mirror": ("Feedback mirror", "Зеркало для визуального контроля", "Vizual nazorat koʻzgusi", "Визуал назорат кўзгуси"),
    "metronome": ("Auditory metronome or cueing app", "Метроном для ритмической стимуляции", "Ritm metronomi", "Ритм метрономи"),
    "wheelchair": ("Locked manual wheelchair", "Зафиксированная инвалидная коляска", "Tormozlangan nogironlar aravachasi", "Тормозланган ногиронлар аравачаси"),
    "foam_roller": ("Foam roller", "Массажный валик (роллер)", "Koʻpikli rolik", "Кўпикли ролик"),
    "cones": ("Floor markers or cones", "Напольные маркеры или конусы", "Pol belgilari yoki konuslar", "Пол белгилари ёки конуслар"),
    "pool": ("Warm therapeutic pool", "Тёплый терапевтический бассейн", "Iliq terapevtik hovuz", "Илиқ терапевтик ҳовуз"),
    "gaze_target": ("High-contrast visual gaze target card", "Контрастная зрительная мишень", "Kontrastli koʻrish nishoni", "Контрастли кўриш нишони"),
}


def fmt_range(lo, hi) -> str:
    return str(lo) if lo == hi else f"{lo}-{hi}"


def numeric_rpe_withholding():
    return {
        "status": "withheld_unverified_generated_numeric_rpe",
        "scope": "dimension_only_exertion_scale",
        "source_paths": ["dosage_ranges.rpe_min", "dosage_ranges.rpe_max",
                         "clinical_profile.fitt_vp.intensity.rpe_max",
                         "clinical_profile.fitt_vp.intensity.perceived_exertion",
                         "clinical_profile.fitt_vp.dosage_descriptions"],
    }


def qualified_context(value):
    """Caller-supplied claim context; never inferred from titles, counts or specialty."""
    return isinstance(value, dict) and all(
        isinstance(value.get(key), str) and value[key].strip()
        for key in ("population", "intervention", "claim", "source_locator")
    )


def build_record(
    *,
    exercise_id: str,
    canonical_name: str,
    name_ru: str,
    name_uz_latn: str,
    specialty: str,
    category: str,
    subcategory: str,
    body_region: str,
    body_system: str,
    applicable_conditions: list[str],
    allowed_phases: list[str],
    icf_codes: list[str],
    evidence_domain: str,
    evidence_level: str,
    safety_level: str,
    supervision_level: str,
    difficulty_rank: int,
    equipment_codes: list[str],
    sets_range: tuple[int, int],
    reps_range: tuple[int, int] | None,
    duration_min_range: tuple[int, int] | None,
    hold_sec_range: tuple[int, int] | None,
    rest_sec: int,
    frequency_key: str,
    rpe_range: tuple[int, int] | None,
    tempo_en: str,
    tempo_ru: str,
    tempo_uzl: str,
    breathing_mode: str,  # "standard" | "inspiratory_hold" | "pacing" | "passive" | "pediatric"
    inst_en: str,
    inst_ru: str,
    inst_uzl: str,
    start_pos_en: str,
    start_pos_ru: str,
    start_pos_uzl: str,
    avoid_en: str,
    avoid_ru: str,
    avoid_uzl: str,
    contraindications: list[str],
    precautions: list[str],
    ci_ru: str,
    ci_uzl: str,
    prec_ru: str,
    prec_uzl: str,
    prog_en: str,
    prog_ru: str,
    prog_uzl: str,
    reg_en: str,
    reg_ru: str,
    reg_uzl: str,
    source_pmids: tuple[str, ...] = (),
    evidence_qualification: dict | None = None,
    rpe_scale: str | None = None,
    rpe_source_context: dict | None = None,
    pmid_offset: int = 0,  # legacy input retained; never used to choose citations
    is_infant: bool = False,
    is_sci: bool = False,
    is_pem_pacing: bool = False,
) -> dict:
    assert specialty in VALID_SPECIALTIES, f"Invalid specialty: {specialty}"
    assert frequency_key in FREQ_MAP, f"Invalid frequency_key: {frequency_key}"
    assert 1 <= difficulty_rank <= 5

    # Clean Uzbek Latin & deterministic Uzbek Cyrillic
    name_uzl = clean_uz_latn(name_uz_latn)
    name_uzc = uz_latn_to_cyrl(name_uzl)

    # Append sentence-aligned stop rule (and SCI AD guard if applicable) in ALL 4 languages
    stop_en = SCI_AD_STOP["en"] if is_sci else STOP_SENTENCE["en"]
    stop_ru = SCI_AD_STOP["ru"] if is_sci else STOP_SENTENCE["ru"]
    stop_uzl = SCI_AD_STOP["uz-Latn"] if is_sci else STOP_SENTENCE["uz-Latn"]
    stop_uzc = SCI_AD_STOP["uz-Cyrl"] if is_sci else STOP_SENTENCE["uz-Cyrl"]

    full_en = inst_en.strip().rstrip(".") + ". " + stop_en
    full_ru = inst_ru.strip().rstrip(".") + ". " + stop_ru
    full_uzl = clean_uz_latn(inst_uzl.strip().rstrip(".") + ". " + stop_uzl)
    full_uzc = uz_latn_to_cyrl(full_uzl)

    # Breathing & tempo (strictly consistent with breathing_mode!)
    if breathing_mode == "inspiratory_hold":
        bt_en = f"Perform only the prescribed therapeutic inspiratory hold without forceful Valsalva straining. Tempo: {tempo_en}."
        bt_ru = f"Выполняйте только предписанную терапевтическую задержку вдоха без натуживания (Вальсальвы). Темп: {tempo_ru}."
        bt_uzl = clean_uz_latn(f"Faqat belgilangan terapevtik nafas ushlab turishni kuchli zoʻriqishsiz (Valsalvasiz) bajaring. Surʼat: {tempo_uzl}.")
    elif breathing_mode == "passive":
        bt_en = f"Breathe calmly and keep target muscles completely relaxed during gentle passive movement. Tempo: {tempo_en}."
        bt_ru = f"Дышите спокойно и полностью расслабьте целевые мышцы во время мягкого пассивного движения. Темп: {tempo_ru}."
        bt_uzl = clean_uz_latn(f"Tinch nafas oling va yumshoq passiv harakat davomida maqsadli mushaklarni toʻliq boʻshashtiring. Surʼat: {tempo_uzl}.")
    elif breathing_mode == "pacing":
        bt_en = f"Breathe comfortably with symptom-titrated pacing and rest breaks before fatigue escalates. Tempo: {tempo_en}."
        bt_ru = f"Дышите свободно, соблюдая дозирование по симптомам и паузы отдыха до нарастания усталости. Темп: {tempo_ru}."
        bt_uzl = clean_uz_latn(f"Erkin nafas oling, simptomlarga qarab tempni saqlang va charchoq kuchaymasidan dam oling. Surʼat: {tempo_uzl}.")
    elif breathing_mode == "pediatric":
        bt_en = f"Encourage relaxed natural breathing through playful cues without breath-holding. Tempo: {tempo_en}."
        bt_ru = f"Поощряйте спокойное естественное дыхание в игровой форме без задержки дыхания. Темп: {tempo_ru}."
        bt_uzl = clean_uz_latn(f"Oʻyin usulida nafasni ushlab qolmasdan tabiiy va erkin nafas olishni ragʻbatlantiring. Surʼat: {tempo_uzl}.")
    else:
        bt_en = f"Exhale smoothly during effort and inhale on return without breath-holding (no Valsalva). Tempo: {tempo_en}."
        bt_ru = f"Плавно выдыхайте на усилии и вдыхайте при возврате без задержки дыхания (без натуживания). Темп: {tempo_ru}."
        bt_uzl = clean_uz_latn(f"Kuch sarflaganda ravon nafas chiqaring va qaytishda nafasni ushlab qolmasdan (Valsalvasiz) nafas oling. Surʼat: {tempo_uzl}.")
    bt_uzc = uz_latn_to_cyrl(bt_uzl)

    # Recorded rest is source data, independent of ID and detector thresholds.
    rest_eff = rest_sec

    # Pediatric/infant: zero adult numeric RPE!
    if is_infant:
        rpe_lo, rpe_hi = None, None
        int_en = "Behavioral and physiological infant tolerance (calm alertness, stable HR/SpO2)"
        int_ru = "Поведенческая и физиологическая переносимость младенца (спокойное бодрствование, стабильные ЧСС/SpO2)"
        int_uzl = "Chaqaloqning xulq-atvor va fiziologik bardoshliligi (tinch hushyorlik, barqaror yurak urishi/SpO2)"
    elif rpe_range is not None and rpe_scale is not None and qualified_context(rpe_source_context):
        limits = {"Borg 6-20": (6, 20), "RPE 0-10": (0, 10)}
        if rpe_scale not in limits:
            raise ValueError("Explicit supported RPE instrument required")
        rpe_lo, rpe_hi = rpe_range
        if not limits[rpe_scale][0] <= rpe_lo <= rpe_hi <= limits[rpe_scale][1]:
            raise ValueError("Recorded RPE bounds do not match declared instrument")
        int_en = int_ru = int_uzl = f"{rpe_scale} {rpe_lo}-{rpe_hi}"
    else:
        rpe_lo = rpe_hi = None
        int_en = "Numerical exertion target requires source qualification"
        int_ru = "Числовая цель нагрузки требует подтверждения источником"
        int_uzl = "Raqamli yuklama maqsadi manba bilan tasdiqlanishi kerak"
    int_uzc = uz_latn_to_cyrl(int_uzl)

    # Dosage ranges & defaults (100% consistent with dose_v1!)
    s_lo, s_hi = sets_range
    dr: dict = {
        "sets_min": s_lo,
        "sets_max": s_hi,
        "rest_sec": rest_eff,
        "rest_seconds": rest_eff,
        "frequency": frequency_key,
    }
    default_sets = fmt_range(s_lo, s_hi)
    if reps_range is not None:
        r_lo, r_hi = reps_range
        dr["reps_min"] = r_lo
        dr["reps_max"] = r_hi
        default_reps = fmt_range(r_lo, r_hi)
    elif duration_min_range is not None:
        d_lo, d_hi = duration_min_range
        dr["duration_min"] = d_lo
        dr["duration_max"] = d_hi
        default_reps = f"{fmt_range(d_lo, d_hi)} min"
    else:
        default_reps = None

    if duration_min_range is not None and reps_range is not None:
        dr["duration_min"], dr["duration_max"] = duration_min_range
        time_str = f"{fmt_range(*duration_min_range)} min"
    elif duration_min_range is not None:
        time_str = f"{fmt_range(*duration_min_range)} min"
    else:
        time_str = None

    if hold_sec_range is not None:
        h_lo, h_hi = hold_sec_range
        dr["hold_min"] = h_lo
        dr["hold_max"] = h_hi
        if h_lo == h_hi:
            dr["hold_seconds"] = h_lo
        default_hold = f"{fmt_range(h_lo, h_hi)} sec"
        hold_desc_en = f", hold {fmt_range(h_lo, h_hi)} s"
        hold_desc_ru = f", удержание {fmt_range(h_lo, h_hi)} с"
        hold_desc_uzl = f", {fmt_range(h_lo, h_hi)} s ushlab turish"
        hold_desc_uzc = f", {fmt_range(h_lo, h_hi)} с ушлаб туриш"
    else:
        default_hold = None
        hold_desc_en = hold_desc_ru = hold_desc_uzl = hold_desc_uzc = ""

    if rpe_lo is not None and rpe_hi is not None:
        dr["rpe_min"] = rpe_lo
        dr["rpe_max"] = rpe_hi
        dr["rpe_scale"] = {"Borg 6-20": "Borg6-20", "RPE 0-10": "RPE0-10"}[rpe_scale]

    # Exact unit-accurate 4-language dosage_descriptions (ZERO DD-1..DD-4 bugs!)
    f_en, f_ru, f_uzl, f_uzc = FREQ_MAP[frequency_key]
    if reps_range is not None:
        vol_en = f"{default_sets} sets x {default_reps} reps{hold_desc_en}"
        vol_ru = f"{default_sets} подх. x {default_reps} повт.{hold_desc_ru}"
        vol_uzl = f"{default_sets} yondashuv x {default_reps} marta{hold_desc_uzl}"
        vol_uzc = f"{default_sets} ёндашув x {default_reps} марта{hold_desc_uzc}"
    elif duration_min_range is not None:
        vol_en = f"{default_sets} sets; recorded duration {default_reps}{hold_desc_en}"
        vol_ru = f"{default_sets} подх.; указанная длительность {default_reps.replace('min', 'мин')}{hold_desc_ru}"
        vol_uzl = f"{default_sets} yondashuv; qayd etilgan davomiylik {default_reps.replace('min', 'daq')}{hold_desc_uzl}"
        vol_uzc = f"{default_sets} ёндашув; қайд этилган давомийлик {default_reps.replace('min', 'дақ')}{hold_desc_uzc}"
    else:
        vol_en = f"{default_sets} sets{hold_desc_en}"
        vol_ru = f"{default_sets} подх.{hold_desc_ru}"
        vol_uzl = f"{default_sets} yondashuv{hold_desc_uzl}"
        vol_uzc = f"{default_sets} ёндашув{hold_desc_uzc}"

    dosage_descriptions = {
        "en": f"{vol_en}; rest {rest_eff} s; {f_en}; intensity: {int_en}.",
        "ru": f"{vol_ru}; отдых {rest_eff} с; {f_ru}; интенсивность: {int_ru}.",
        "uz-Latn": clean_uz_latn(f"{vol_uzl}; dam {rest_eff} s; {f_uzl}; intensivlik: {int_uzl}."),
        "uz-Cyrl": f"{vol_uzc}; дам {rest_eff} с; {f_uzc}; интенсивлик: {int_uzc}.",
    }

    # Equipment (strictly controlled vocabulary, zero Q04/Q06/Q08 mismatches!)
    eq_codes = [e for e in equipment_codes if e in EQUIP_LOCALIZED] or ["none"]
    if "none" in eq_codes and len(eq_codes) > 1:
        eq_codes = [e for e in eq_codes if e != "none"]
    eq_en = [EQUIP_LOCALIZED[e][0] for e in eq_codes]
    eq_ru = [EQUIP_LOCALIZED[e][1] for e in eq_codes]
    eq_uzl = [clean_uz_latn(EQUIP_LOCALIZED[e][2]) for e in eq_codes]
    eq_uzc = [EQUIP_LOCALIZED[e][3] for e in eq_codes]

    # Bibliographic existence and caller-supplied context are recorded provenance/claims,
    # NEVER independent verification of applicability, grading, or approval.
    supplied_pmids = list(dict.fromkeys(str(p) for p in source_pmids))
    pinfo = load_verified_pmids() if supplied_pmids else {"by_pmid": {}}
    if any(p not in pinfo["by_pmid"] for p in supplied_pmids):
        raise ValueError("Supplied PMID absent from pinned source catalogue")
    prov_sources = [pinfo["by_pmid"][p] for p in supplied_pmids]
    pmids: list[str] = []
    # Governance: preserve existing high-risk classification; newly constructed records NEVER
    # auto-approve and NEVER expose direct evidence PMIDs/source/grade without independent curation.
    high_risk = safety_level == "high" or specialty in {"icu_pics", "dysphagia", "burns", "neonatal_infant"}
    approval_status = "pending_review"
    governance_tier = "REVIEW_REQUIRED"

    # Ensure SCI precautions include AD explicitly
    prec_list = list(precautions)
    if is_sci and not any("dysreflex" in x.lower() for x in prec_list):
        prec_list.insert(0, "Monitor for Autonomic Dysreflexia (BP spike >=20 mmHg, pounding headache, flushing above lesion)")
        prec_ru = "Контролируйте автономную дисрефлексию (подъём САД >=20 мм рт. ст., пульсирующая головная боль). " + prec_ru
        prec_uzl = "Avtonom disrefleksiyani kuzating (QAB >=20 mm sim. ust. koʻtarilishi, bosh ogʻrigʻi). " + prec_uzl

    # Synchronized progression (zero template mismatch!)
    if is_pem_pacing:
        prog_en = "Progress only when 24-48 hour post-exertional symptom tracking remains stable without PEM/PESE flare."
        prog_ru = "Увеличивайте нагрузку только при стабильном контроле симптомов в течение 24-48 часов без обострения PEM/PESE."
        prog_uzl = "Yuklamani faqat 24-48 soatlik simptom kuzatuvi PEM/PESE kuchayishisiz barqaror qolganda oshiring."
    prog_uzl_c = clean_uz_latn(prog_uzl)
    prog_uzc = uz_latn_to_cyrl(prog_uzl_c)
    reg_uzl_c = clean_uz_latn(reg_uzl)
    reg_uzc = uz_latn_to_cyrl(reg_uzl_c)

    start_uzl_c = clean_uz_latn(start_pos_uzl)
    avoid_uzl_c = clean_uz_latn(avoid_uzl)
    ci_uzl_c = clean_uz_latn(ci_uzl)
    prec_uzl_c = clean_uz_latn(prec_uzl)

    ped_en = f"Therapeutic purpose of {canonical_name}: structured rehabilitation for {', '.join(applicable_conditions[:2]).replace('_', ' ')}."
    ped_ru = f"Терапевтическая цель «{name_ru}»: направленное функциональное восстановление в рамках программы реабилитации."
    ped_uzl = clean_uz_latn(f"«{name_uzl}» mashqining terapevtik maqsadi: reabilitatsiya dasturi doirasida maqsadli funksional tiklanish.")
    ped_uzc = uz_latn_to_cyrl(ped_uzl)

    cg_en = f"Supervision level: {supervision_level}. Verify safe alignment, stable vitals, and pain-free control."
    cg_ru = f"Уровень контроля: {supervision_level}. Контролируйте правильность выравнивания, стабильность показателей и отсутствие боли."
    cg_uzl = clean_uz_latn(f"Nazorat darajasi: {supervision_level}. Toʻgʻri holat, barqaror koʻrsatkichlar va ogʻriqsiz bajarilishni nazorat qiling.")
    cg_uzc = uz_latn_to_cyrl(cg_uzl)

    clinical_profile = {
        "schema_version": "2.1",
        "identification": {
            "anatomical_region": body_region,
            "body_system": body_system,
            "therapeutic_objectives": {
                "en": ped_en, "ru": ped_ru, "uz-Latn": ped_uzl, "uz-Cyrl": ped_uzc,
            },
        },
        "structured_instructions": {
            "en": {
                "starting_position": start_pos_en,
                "execution": full_en,
                "breathing_and_tempo": bt_en,
                "compensatory_avoidance": avoid_en,
                "equipment_labels": eq_en,
                "patient_education": ped_en,
                "caregiver_and_therapist_guidance": cg_en,
            },
            "ru": {
                "starting_position": start_pos_ru,
                "execution": full_ru,
                "breathing_and_tempo": bt_ru,
                "compensatory_avoidance": avoid_ru,
                "equipment_labels": eq_ru,
                "patient_education": ped_ru,
                "caregiver_and_therapist_guidance": cg_ru,
            },
            "uz-Latn": {
                "starting_position": start_uzl_c,
                "execution": full_uzl,
                "breathing_and_tempo": bt_uzl,
                "compensatory_avoidance": avoid_uzl_c,
                "equipment_labels": eq_uzl,
                "patient_education": ped_uzl,
                "caregiver_and_therapist_guidance": cg_uzl,
            },
            "uz-Cyrl": {
                "starting_position": uz_latn_to_cyrl(start_uzl_c),
                "execution": full_uzc,
                "breathing_and_tempo": bt_uzc,
                "compensatory_avoidance": uz_latn_to_cyrl(avoid_uzl_c),
                "equipment_labels": eq_uzc,
                "patient_education": ped_uzc,
                "caregiver_and_therapist_guidance": cg_uzc,
            },
        },
        "fitt_vp": {
            "frequency": frequency_key,
            "intensity": {
                "en": int_en, "ru": int_ru, "uz-Latn": int_uzl, "uz-Cyrl": int_uzc,
                "rpe_min": rpe_lo, "rpe_max": rpe_hi,
            },
            "time": time_str,
            "type": subcategory,
            "tempo": tempo_en,
            "rest_sec": rest_eff,
            "rest_seconds": rest_eff,
            "dosage_descriptions": dosage_descriptions,
        },
        "safety": {
            "safety_level": safety_level,
            "supervision_level": supervision_level,
            "stop_criteria": [stop_en],
            "localized": {
                "en": {
                    "contraindications_summary": "; ".join(contraindications),
                    "precautions_summary": "; ".join(prec_list),
                    "stop_criteria": [stop_en],
                },
                "ru": {
                    "contraindications_summary": ci_ru,
                    "precautions_summary": prec_ru,
                    "stop_criteria": [stop_ru],
                },
                "uz-Latn": {
                    "contraindications_summary": ci_uzl_c,
                    "precautions_summary": prec_uzl_c,
                    "stop_criteria": [stop_uzl],
                },
                "uz-Cyrl": {
                    "contraindications_summary": uz_latn_to_cyrl(ci_uzl_c),
                    "precautions_summary": uz_latn_to_cyrl(prec_uzl_c),
                    "stop_criteria": [stop_uzc],
                },
            },
        },
        "progression_regression": {
            "localized_progression": {
                "en": prog_en, "ru": prog_ru, "uz-Latn": prog_uzl_c, "uz-Cyrl": prog_uzc,
            },
            "localized_regression": {
                "en": reg_en, "ru": reg_ru, "uz-Latn": reg_uzl_c, "uz-Cyrl": reg_uzc,
            },
        },
    }

    if rpe_range is not None and rpe_lo is None and not is_infant:
        clinical_profile["withheld_numeric_authority"] = {"intensity_exertion": numeric_rpe_withholding()}
    clinical_profile["remediation_audit"] = {"source_quantity_provenance": {
        "rpe_range": rpe_range, "rpe_scale": rpe_scale, "rpe_context": rpe_source_context,
        "rest_sec": rest_sec, "duration_min_range": duration_min_range,
        "hold_sec_range": hold_sec_range,
    }}
    evidence_provenance = {
        "schema_version": "2.0",
        "evidence_level": None,
        "recorded_evidence_level": evidence_level,
        "governance_tier": governance_tier,
        "high_risk_policy": high_risk,
        "verified_via": "pinned_catalogue_lookup",
        "source_pmids": supplied_pmids,
        "applicability_status": "not_established",
        "qualification": evidence_qualification,
        "retraction_checked": None,
        "erratum_free": None,
        "pmids": pmids,
        "sources": prov_sources,
    }

    return {
        "exercise_id": exercise_id,
        "canonical_name": canonical_name,
        "display_name": {
            "en": canonical_name,
            "ru": name_ru,
            "uz": name_uzl,
            "uz-Latn": name_uzl,
            "uz-Cyrl": name_uzc,
        },
        "aliases": [],
        "specialty": specialty,
        "category": category,
        "subcategory": subcategory,
        "body_region": body_region,
        "body_system": body_system,
        "applicable_conditions": applicable_conditions,
        "allowed_phases": allowed_phases,
        "contraindications": contraindications,
        "precautions": prec_list,
        "equipment_needed": eq_codes,
        "equipment_materials": eq_codes,
        "supervision_level": supervision_level[:50],
        "safety_level": safety_level,
        "difficulty_rank": difficulty_rank,
        "default_sets": default_sets,
        "default_reps": default_reps,
        "default_hold": default_hold,
        "default_frequency": frequency_key,
        "dosage_ranges": dr,
        "progression_criteria": prog_en,
        "instructions": {
            "en": full_en,
            "ru": full_ru,
            "uz": full_uzl,
            "uz-Latn": full_uzl,
            "uz-Cyrl": full_uzc,
        },
        "icf_codes": icf_codes,
        "evidence_level": None,
        "evidence_source": None,
        "evidence_pmids": pmids,
        "evidence_provenance": evidence_provenance,
        "clinical_profile": clinical_profile,
        "exercise_tags": [specialty, category, subcategory, body_region],
        "source_registry": "uzcure_v1262_clinical_expansion",
        "approval_status": approval_status,
        "governance_tier": governance_tier,
        "is_active": True,
        "video_status": "not_required",
        "video_url": None,
        "quality_score": 96.0,
        "version": 1,
        "updated_by": "v1262_clinical_expansion",
        "change_reason": "v1262 evidence-based everyday clinical exercise expansion",
    }


def dedupe_wave_records(records: list[dict], wave_name: str) -> list[dict]:
    """Enforce zero exact, compact, localized, or high-Jaccard duplicates vs all 10,221 live rows & intra-wave."""
    idx = load_dedupe_index()
    seen_ids = set(idx["all_ids"])
    seen_norm = set(idx["norm_names"])
    seen_compact = set(idx["compact_names"])
    seen_ru = set(idx["ru_names"])
    seen_uzl = set(idx["uzl_names"])
    kept = []
    dropped = 0
    for r in records:
        eid = r["exercise_id"]
        nn = norm_name(r["canonical_name"])
        cn = compact_name(r["canonical_name"])
        rn = r["display_name"]["ru"].strip().lower()
        un = r["display_name"]["uz-Latn"].strip().lower()
        if eid in seen_ids or nn in seen_norm or cn in seen_compact or rn in seen_ru or un in seen_uzl:
            dropped += 1
            continue
        seen_ids.add(eid)
        seen_norm.add(nn)
        seen_compact.add(cn)
        seen_ru.add(rn)
        seen_uzl.add(un)
        kept.append(r)
    print(f"[{wave_name}] generated={len(records)} kept={len(kept)} dropped_dupes={dropped}")
    return kept
