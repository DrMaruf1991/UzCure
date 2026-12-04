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


# THERE IS NO DETERMINISTIC FALLBACK COPY (owner universal-engine rule,
# 2026-10-09). `translate_fallback` and its table ("Requires doctor assessment",
# "CONSERVATIVE PLAN ...") served rule-based plan builders that no longer exist;
# nothing called it. A plan's words come from the three calls and the registry's
# reviewed texts; a stopped run is a typed draft (doctor_draft). This module
# normalizes language CODES only; which language a case is written in is read by
# ASSESS (plan_generation/application/case_language.py), never guessed here.
