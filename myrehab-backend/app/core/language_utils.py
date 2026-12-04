"""
Language Utilities v1.0 — Single source of truth for language normalization.
============================================================================
All components MUST use normalize_language() instead of raw language strings.
Supports: full words, ISO codes, locale codes, Cyrillic self-references.
"""

from typing import Dict, Tuple

# ── Master language registry ──
# Add new languages here ONLY — everything else auto-resolves
SUPPORTED_LANGUAGES: Dict[str, Dict] = {
    "en": {"name": "English", "native": "English", "direction": "ltr"},
    "ru": {"name": "Russian", "native": "Русский", "direction": "ltr"},
    "uz": {"name": "Uzbek", "native": "O'zbek", "direction": "ltr"},
}

# ── Aliases → canonical ISO code ──
_ALIAS_MAP: Dict[str, str] = {
    # Full English names
    "english": "en",
    "russian": "ru",
    "uzbek": "uz",
    # ISO 639-1
    "en": "en",
    "ru": "ru",
    "uz": "uz",
    # Locale variants
    "en-us": "en",
    "en-gb": "en",
    "ru-ru": "ru",
    "uz-uz": "uz",
    "en_us": "en",
    "en_gb": "en",
    "ru_ru": "ru",
    "uz_uz": "uz",
    # Cyrillic self-references (doctor may type in Russian)
    "русский": "ru",
    "рус": "ru",
    "узбекский": "uz",
    "английский": "en",
    # Common misspellings
    "eng": "en",
    "rus": "ru",
    "uzb": "uz",
    "uzk": "uz",
    # Script variants fold onto their base UI locale — see SCRIPT_VARIANTS.
    # Listed explicitly rather than relying on the 2-char prefix fallback so the
    # collapse is a stated decision, not an accident of string slicing.
    "uz-cyrl": "uz",
    "uz_cyrl": "uz",
    "uz-latn": "uz",
    "uzbek_cyrillic": "uz",
}

# ── Script variants ──
# Uzbek is written in two scripts. They are ONE UI locale (the static message /
# SMS / fallback tables below are keyed by base locale only, and duplicating them
# per script would be a maintenance trap) but TWO distinct PLAN OUTPUT languages —
# a patient who reads Cyrillic cannot read a Latin plan.
#
# So the two concepts are deliberately separated:
#   * normalize_language()  -> base UI locale        (en/ru/uz)  — folds uz-cyrl to uz
#   * PlanLanguage.from_str -> plan content language (en/ru/uz/uz-cyrl) — keeps the script
#
# Both must accept the same STORED codes, which is what STORABLE_LANGUAGE_CODES
# below defines. Anything that persists a language on a patient or plan row must
# validate against that set, never against a hand-written regex — three separate
# copies of `^(en|ru|uz)$` in app/schemas/patient.py silently made it impossible
# to record an Uzbek-Cyrillic patient at all (HTTP 422 on write, and the same
# pattern on the RESPONSE model would 500 on read if the row existed).
SCRIPT_VARIANTS: Dict[str, str] = {"uz-cyrl": "uz"}

# Every language code that may legitimately be STORED on a patient or plan row.
STORABLE_LANGUAGE_CODES: Tuple[str, ...] = tuple(SUPPORTED_LANGUAGES) + tuple(SCRIPT_VARIANTS)

# Regex for pydantic `pattern=` on any persisted language field. Generated from
# the tuple above so a new language cannot be added in one place and forgotten
# in another.
STORABLE_LANGUAGE_PATTERN: str = "^(%s)$" % "|".join(
    code.replace("-", "\\-") for code in STORABLE_LANGUAGE_CODES
)

# UzCure serves Uzbek clinics first; unknown/missing input must fall back
# to Uzbek so we do not silently emit English plans. See i18n leak fix.
DEFAULT_LANGUAGE = "uz"


def normalize_language(language: str | None) -> str:
    """
    Normalize any language input to ISO 639-1 code.

    Accepts: 'russian', 'ru', 'ru-RU', 'Русский', None, '', etc.
    Returns: 'en', 'ru', or 'uz' (always lowercase ISO code)
    Falls back to 'uz' (DEFAULT_LANGUAGE) for unknown input.

    >>> normalize_language('russian')
    'ru'
    >>> normalize_language('uz')
    'uz'
    >>> normalize_language(None)
    'uz'
    >>> normalize_language('Русский')
    'ru'
    """
    if not language or not isinstance(language, str):
        return DEFAULT_LANGUAGE

    cleaned = language.strip().lower()

    # Direct alias lookup
    if cleaned in _ALIAS_MAP:
        return _ALIAS_MAP[cleaned]

    # Try first 2 chars (handles 'russian' → 'ru' even without alias)
    prefix = cleaned[:2]
    if prefix in SUPPORTED_LANGUAGES:
        return prefix

    return DEFAULT_LANGUAGE


def get_language_name(code: str) -> str:
    """Get English name for language code. e.g. 'ru' → 'Russian'"""
    normalized = normalize_language(code)
    return SUPPORTED_LANGUAGES.get(normalized, {}).get("name", "English")


def get_native_name(code: str) -> str:
    """Get native name for language code. e.g. 'ru' → 'Русский'"""
    normalized = normalize_language(code)
    return SUPPORTED_LANGUAGES.get(normalized, {}).get("native", "English")


def get_supported_codes() -> Tuple[str, ...]:
    """Return tuple of supported ISO codes."""
    return tuple(SUPPORTED_LANGUAGES.keys())


def is_supported(language: str | None) -> bool:
    """Check if language is supported (after normalization)."""
    return normalize_language(language) in SUPPORTED_LANGUAGES


# ── Deterministic-fallback localization ──
# Used ONLY by safe/fallback plan builders when LLM output is unavailable.
# When LLM succeeds, Claude generates all narrative text in the requested language
# based on the prompt directive. This dict only covers the handful of strings
# the rule-based fallback emits so those aren't stuck in English.
_FALLBACK_TRANSLATIONS: Dict[str, Dict[str, str]] = {
    "en": {
        "see_case_history": "See case history",
        "requires_doctor_assessment": "Requires doctor assessment",
        "not_specified": "Not specified",
        "rehab_plan_for": "Rehabilitation plan for {diagnosis} ({specialty} specialty).",
        "phases_total": "{count} phase(s), {exercises} total exercises prescribed.",
        "relevant_comorbidities": "Relevant comorbidities: {items}.",
        "evidence_grade": "Evidence grade: {grade}.",
        "safety_flags_attention": "ATTENTION: {count} safety flag(s) requiring review:",
        "phases_label": "Phases: {names}.",
        "conservative_plan": "CONSERVATIVE PLAN: Generated with incomplete clinical data",
        "doctor_review_mandatory": "Doctor review mandatory before patient delivery.",
    },
    "ru": {
        "see_case_history": "См. историю болезни",
        "requires_doctor_assessment": "Требуется оценка врача",
        "not_specified": "Не указано",
        "rehab_plan_for": "План реабилитации для {diagnosis} (специальность: {specialty}).",
        "phases_total": "{count} фаз(ы), всего назначено упражнений: {exercises}.",
        "relevant_comorbidities": "Сопутствующие заболевания: {items}.",
        "evidence_grade": "Уровень доказательности: {grade}.",
        "safety_flags_attention": "ВНИМАНИЕ: {count} предупреждени(я/й) требует(ют) пересмотра:",
        "phases_label": "Фазы: {names}.",
        "conservative_plan": "КОНСЕРВАТИВНЫЙ ПЛАН: создан при неполных клинических данных",
        "doctor_review_mandatory": "Перед передачей пациенту обязателен пересмотр врача.",
    },
    "uz": {
        "see_case_history": "Kasallik tarixiga qarang",
        "requires_doctor_assessment": "Shifokor baholashi talab etiladi",
        "not_specified": "Ko'rsatilmagan",
        "rehab_plan_for": "{diagnosis} uchun reabilitatsiya rejasi ({specialty} mutaxassisligi).",
        "phases_total": "Jami {count} faza, {exercises} mashq tayinlangan.",
        "relevant_comorbidities": "Qo'shimcha kasalliklar: {items}.",
        "evidence_grade": "Dalillar darajasi: {grade}.",
        "safety_flags_attention": "DIQQAT: ko'rib chiqilishi lozim bo'lgan {count} xavfsizlik belgisi:",
        "phases_label": "Fazalar: {names}.",
        "conservative_plan": "EHTIYOTKOR REJA: to'liq bo'lmagan klinik ma'lumotlar asosida yaratildi",
        "doctor_review_mandatory": "Bemorga topshirishdan oldin shifokor tomonidan qayta ko'rib chiqilishi shart.",
    },
}


def translate_fallback(key: str, language: str | None = None, **kwargs) -> str:
    """Return a localized fallback string for the given key and language.

    Used by rule-based / deterministic-safe plan builders to avoid hardcoded English.
    Falls back to English if the key is missing in the requested language.
    """
    lang = normalize_language(language)
    # Prefer Uzbek table first (primary user base), then English as final backstop.
    table = (
        _FALLBACK_TRANSLATIONS.get(lang)
        or _FALLBACK_TRANSLATIONS.get("uz")
        or _FALLBACK_TRANSLATIONS["en"]
    )
    template = (
        table.get(key)
        or _FALLBACK_TRANSLATIONS.get("uz", {}).get(key)
        or _FALLBACK_TRANSLATIONS["en"].get(key, key)
    )
    if kwargs:
        try:
            return template.format(**kwargs)
        except (KeyError, IndexError):
            return template
    return template
