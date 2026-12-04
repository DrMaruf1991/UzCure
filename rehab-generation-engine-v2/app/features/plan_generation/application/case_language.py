"""The language each case source was written in, recorded with its provenance.

REQUIREMENT 2 (owner, 2026-10-09): the case history is kept verbatim, with its
source language and provenance. Doctors write in English, Russian or Uzbek in
either script, and are never asked to write English.

Which language a text is written in is the model's judgement (owner spec
2026-10-04: no word or letter lists): ASSESS states it per source in the same
call that reads the case (`source_languages`), so no call is added. The server
keeps only the whole-script fact it can observe by Unicode range and records
whether the declaration agrees with it; a declaration the script contradicts is
kept as declared and marked, never silently corrected or trusted.
"""
from __future__ import annotations

import hashlib
from typing import Any, Mapping, Sequence

CASE_LANGUAGES: tuple[str, ...] = ("en", "ru", "uz", "uz-cyrl", "mixed", "other")
_EXPECTED_SCRIPT = {"en": "latin", "uz": "latin", "ru": "cyrillic", "uz-cyrl": "cyrillic"}


def case_input_provenance(declared: Any, sources: Mapping[str, str]) -> dict[str, Any]:
    """{source_id: {language, declared_by, observed_script, script_agrees, characters, sha256}}.

    Only supplied sources are recorded; a declaration naming an unknown id is
    dropped. A source ASSESS did not declare is recorded with language None.
    """
    from app.features.plan_generation.infrastructure.language_check import observed_script

    by_id: dict[str, str] = {}
    for row in declared if isinstance(declared, Sequence) and not isinstance(declared, str) else []:
        if not isinstance(row, Mapping):
            continue
        source_id, language = str(row.get("source_id") or ""), row.get("language")
        if source_id in sources and language in CASE_LANGUAGES and source_id not in by_id:
            by_id[source_id] = str(language)
    recorded: dict[str, Any] = {}
    for source_id, text in sources.items():
        text = text if isinstance(text, str) else ""
        script = observed_script(text)
        language = by_id.get(source_id)
        expected = _EXPECTED_SCRIPT.get(language or "")
        recorded[str(source_id)] = {
            "language": language,
            "declared_by": "assess_patient_context" if language else None,
            "observed_script": script,
            # None when nothing can be compared (undeclared, mixed or other).
            "script_agrees": (script in (expected, "mixed")) if expected else None,
            "characters": len(text),
            "sha256": hashlib.sha256(text.encode("utf-8")).hexdigest(),
        }
    return {"sources": recorded}


# The languages a plan is presented in (domain PlanLanguage values).
PLAN_LANGUAGES: tuple[str, ...] = ("en", "ru", "uz", "uz-cyrl")


def case_written_language(case_input: Mapping[str, Any] | None, source_id: str = "case_history") -> str | None:
    """The plan language the case history is written in, as ASSESS recognised it, or None.

    LANG-1: an automatic request (no language named, none recorded for the patient)
    is presented in the case's own language. The model's declaration decides (owner
    spec: no word or letter lists); it is used only when it names one plan language
    and the observed whole script does not contradict it. Mixed, other, undeclared
    or contradicted: None, and the caller says so.
    """
    row = ((case_input or {}).get("sources") or {}).get(source_id) if isinstance(case_input, Mapping) else None
    if not isinstance(row, Mapping):
        return None
    language = row.get("language")
    if language not in PLAN_LANGUAGES or row.get("script_agrees") is False:
        return None
    return str(language)
