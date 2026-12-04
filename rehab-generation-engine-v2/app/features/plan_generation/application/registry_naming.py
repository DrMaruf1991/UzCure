"""A registry exercise's name comes from the REGISTRY, never from the model.

`exercise_library.display_name` is a curated, reviewed, four-language field
({"en": ..., "ru": ..., "uz-Latn": ..., "uz-Cyrl": ...}). It was being used only as a PROMPT SEED:
the model received it and then wrote whatever name it liked, and the server kept
the model's rendering.

Measured on production, 2026-08-30, the SAME registry exercise across runs
(`invented_exercise_count = 0` — every exercise in these plans came from the
registry):

    TKA_SHORT_ARC_QUAD_001   registry uz "Qisqa yoyli kvadriseps"
                             model    uz "Kvadriseps uchun tizzani qisqa yoy
                                          boʻylab yozish"
    TKA_GAIT_TRAINING_001    registry uz "Yurish mashqi"
                             model    uz "Yordamchi vosita bilan yurishni mashq
                                          qildirish"
    TKA_HAMSTRING_STRETCH_001  v5-uz    "Son orqa mushaklarini choʻzish"
                               v6-uz    "Son orqa mushaklarini chozish"
                               uz-Cyrl  "Сон орқа мушакларини чозиш"  (should be
                                        "чўзиш" — the model's transliteration is
                                        orthographically wrong)

So the same exercise was named differently in different runs of the SAME
language, sometimes with wrong Uzbek orthography, while a correct curated
translation sat unused in the database. Re-deriving a stored value with a
non-deterministic model is the defect; the registry is the canonical
multilingual source and must win.

Invented exercises (registry misses) are untouched here: they have no registry
row, so the model's name is the only name, and it stays subject to the language
gate like any other authored text.
"""

from __future__ import annotations

import unicodedata
from typing import Any

from app.features.plan_generation.domain.entities import PlanLanguage
from app.features.plan_generation.infrastructure.language_check import script_mismatch_paths


def validated_registry_name(value: Any, language: PlanLanguage) -> str | None:
    """Select structurally intact stored text; never repair it during generation.

    This checks encoding/script integrity, not clinical translation approval.
    Catalog corrections need their own reviewed, auditable write.
    """
    return validated_registry_text(value, language)


# Line structure an instruction may carry; every other control character is
# corruption, never content.
_TEXT_LINE_BREAKS = frozenset("\n\r\t")


def validated_registry_text(value: Any, language: PlanLanguage, *, line_breaks: bool = False) -> str | None:
    """ONE structural contract for every stored registry localization - names and
    instructions alike: present, holds letters, no replacement character or
    control character (an instruction may keep its line breaks), and written in
    the language's own script. A row being present is not a translation (N2)."""
    if not isinstance(value, str):
        return None
    text = value.strip()
    if not text or not any(char.isalpha() for char in text):
        return None
    if "\ufffd" in text or any(unicodedata.category(char).startswith("C")
                               and not (line_breaks and char in _TEXT_LINE_BREAKS) for char in text):
        return None
    if script_mismatch_paths({"name": text}, language, strict=True):
        return None
    return text


def registry_display_name(candidate: Any, language: Any) -> str | None:
    """Return a stored translation, or None for the caller to disclose/gate.

    Legacy ``uz`` is a Latin translation alias. Missing Cyrillic is not
    transliterated per generation; missing translations do not become English
    or a model-authored synonym. English canonical names serve English only.
    """
    code = str(getattr(language, "value", language) or "en").strip().lower()
    requested = PlanLanguage.match(code)
    if code.replace("_", "-") == "uz-cyrillic":
        requested = PlanLanguage.UZ_CYRILLIC
    if requested is None:
        return None
    fields = {
        PlanLanguage.EN: ("display_name_en", "canonical_name"),
        PlanLanguage.RU: ("display_name_ru",),
        PlanLanguage.UZ: ("display_name_uz_latn", "display_name_uz"),
        PlanLanguage.UZ_CYRILLIC: ("display_name_uz_cyrl",),
    }[requested]
    for field in fields:
        name = validated_registry_name(getattr(candidate, field, None), requested)
        if name is not None:
            return name
    return None
