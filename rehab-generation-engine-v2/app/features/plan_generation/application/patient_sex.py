"""The patient's sex as each supplied source states it, compared by the server (D1, engine half).

STAGING (2026-10-10): the host sent `patient_gender=female` for 6/6 jobs although the patient
records held no sex (D1 host half). The ARDS case 100cedf4 states "male"; the engine labelled the
host's value a clinician-submitted field, nothing compared the two, and the conflict reached the
doctor only as one sentence of authored prose in `uncertainty`, bundled with an unrelated claim.

THE CONTRACT: Call 1 reads, for each supplied source that states the Patient's sex, the sex it
states and the verbatim quote (`patient_sex_by_source`; recognising it in any language is the
model's job). The server knows the submitted value itself (it wrote the submitted-fields source),
checks every quote for membership in its own source, and compares identities: two sources stating
different sexes are a record conflict the doctor resolves, named with both sources. No word list,
no default and no inference here; a source that states no sex contributes nothing.
"""

from __future__ import annotations

from typing import Any, Mapping

SUBMITTED_FIELDS_SOURCE = "submitted_fields"
SEXES: tuple[str, ...] = ("male", "female")
_SUBMITTED_SEX_KEY = "patient_gender"
PATIENT_SEX_SOURCES_DISAGREE = "patient_sex_sources_disagree"

PATIENT_SEX_BY_SOURCE_SCHEMA: dict[str, Any] = {
    "type": "array",
    "maxItems": 8,
    "description": (
        "One row for each supplied source (case history, clinician-submitted fields, recorded "
        "sources) that states the Patient's sex: the source_id, the sex it states and the verbatim "
        "clause stating it. Omit a source that does not state it; never infer a sex."
    ),
    "items": {
        "type": "object",
        "additionalProperties": False,
        "required": ["source_id", "sex", "source_quote"],
        "properties": {
            "source_id": {"type": "string", "minLength": 1},
            "sex": {"type": "string", "enum": list(SEXES)},
            "source_quote": {"type": "string", "minLength": 1},
        },
    },
}


def render_submitted_fields(gender: Any, pregnant: Any) -> str:
    """The submitted-fields source text: structural labels and the submitted values only."""
    lines = []
    if gender is not None:
        lines.append(f"{_SUBMITTED_SEX_KEY}: {gender}")
    if pregnant is not None:
        lines.append(f"is_pregnant: {'true' if pregnant else 'false'}")
    return "\n".join(lines)


def submitted_sex(text: str | None) -> str | None:
    """The sex value the server itself wrote into the submitted-fields source, if any."""
    for line in str(text or "").splitlines():
        key, _, value = line.partition(":")
        if key.strip() == _SUBMITTED_SEX_KEY and value.strip() in SEXES:
            return value.strip()
    return None


def sex_by_source(assessment: Mapping[str, Any] | None, sources: Mapping[str, str]) -> dict[str, dict[str, str]]:
    """source_id -> {"sex", "quote"}: the server's own submitted value, and every Call 1 row whose
    quote is verbatim in the source it names (llm_functions.validate_assessed_fact_source_quotes)."""
    from .llm_functions import validate_assessed_fact_source_quotes

    out: dict[str, dict[str, str]] = {}
    submitted = submitted_sex(sources.get(SUBMITTED_FIELDS_SOURCE))
    if submitted:
        out[SUBMITTED_FIELDS_SOURCE] = {"sex": submitted, "quote": f"{_SUBMITTED_SEX_KEY}: {submitted}"}
    for row in (assessment or {}).get("patient_sex_by_source") or []:
        if not isinstance(row, Mapping) or row.get("sex") not in SEXES:
            continue
        source_id = str(row.get("source_id") or "")
        if source_id == SUBMITTED_FIELDS_SOURCE or source_id in out:
            continue
        if validate_assessed_fact_source_quotes(
            [{"source_id": source_id, "source_quote": row.get("source_quote")}], sources
        ):
            continue  # an unknown source or a quote the source does not hold states nothing
        out[source_id] = {"sex": str(row["sex"]), "quote": str(row.get("source_quote") or "")}
    return out


def sex_conflict_findings(
    assessment: Mapping[str, Any] | None, sources: Mapping[str, str]
) -> tuple[dict[str, dict[str, str]], list[dict[str, Any]]]:
    """(the stated sex per source, the record-conflict finding when two sources disagree)."""
    from app.features.plan_generation.domain.finding_subjects import SUBJECT_MAX_CHARS

    stated = sex_by_source(assessment, sources)
    if len({row["sex"] for row in stated.values()}) < 2:
        return stated, []
    return stated, [{
        "kind": PATIENT_SEX_SOURCES_DISAGREE,
        "outcome": "DOCTOR_ATTENTION",
        "decision_class": "record",
        "detail": "the supplied sources state different sexes for the patient: "
                  + ", ".join(f"{source}={row['sex']}" for source, row in sorted(stated.items())),
        "paths": sorted(stated),
        "subjects": {
            source: {"text": f"{row['sex']}: {row['quote']}"[:SUBJECT_MAX_CHARS], "source": "case"}
            for source, row in sorted(stated.items())
        },
    }]
