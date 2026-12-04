"""Separate literal source membership from unverified model interpretation.

Membership proves that a quotation occurs in the submitted record. It does not
prove an assessor's paraphrase, diagnosis category, or temporal interpretation.
Only the server sets the origin marker, after the assessment schema/source
checks and before previously accepted structured records are merged.
"""
from __future__ import annotations

from typing import Any, Mapping


SOURCE_MEMBERSHIP_ONLY = "_source_membership_only"
ANNOTATION_FIELDS = ("category", "presence", "temporality", "certainty", "laterality")


def provider_source_facts(assessment: Mapping[str, Any]) -> list[dict[str, Any]]:
    """A citation references source words, never an unadjudicated paraphrase.

The full privacy-filtered original_sources travel alongside these records, so
surrounding context, temporal relationships and omitted observations remain
available to independent authorship and verification. Explicitly accepted
structured records retain their existing authority and attributes.

THE QUOTE TRAVELS ONCE. A membership-only record used to carry the quote
twice, as `source_quote` and again as `value` (set to the quote so the
assessor's paraphrase could not ride along). On the 21 recorded staging
successes (2026-10-04) every one of 522 facts was membership-only, and the
second copy was 1,923 characters per job (median) in each of the author,
verifier and repair requests. `authority: source_quote_only` already says the
quote is the whole record; the paraphrase stays out either way.
"""
    result = []
    for fact in assessment.get("facts") or []:
        if not isinstance(fact, dict):
            continue
        if fact.get(SOURCE_MEMBERSHIP_ONLY) is True:
            quote = str(fact.get("source_quote") or "")
            result.append({
                **{key: fact[key] for key in ("fact_id", "id", "source_id") if key in fact},
                "source_quote": quote,
                "authority": "source_quote_only",
            })
        else:
            result.append({key: value for key, value in fact.items() if not key.startswith("_")})
    return result


def doctor_source_facts(assessment: Mapping[str, Any]) -> list[dict[str, Any]]:
    """Preserve excerpts and explicitly demote unverified semantic labels.

    NOTHING IS CLIPPED (ledger PL-9). This returned ``result[:80]`` and
    ``source_quote[:1000]`` with no marker while Call 1 may return 150 facts
    and a membership-checked quotation is a whole source sentence: facts past
    the eightieth and the end of a long quotation left the review screen
    silently. The CaseFact entity's limits now follow Call 1's contract.
    """
    from app.features.plan_generation.application.pipeline.assessment import planned_fact_ids

    result = []
    # The index runs over the whole list, exactly as `assign_fact_ids` numbers
    # it, so a fact skipped here never shifts the id of the facts after it, and
    # a model-written id is kept or replaced by the same rule (NEED-1).
    identities = planned_fact_ids(assessment.get("facts") or [])
    for index, fact in enumerate(assessment.get("facts") or []):
        if not isinstance(fact, dict):
            continue
        quote = str(fact.get("source_quote") or "").strip()
        category = str(fact.get("category") or "").strip()
        if not quote or not category:
            continue
        annotations = {key: str(fact.get(key) or "").strip()[:64 if key == "category" else 32]
                       for key in ANNOTATION_FIELDS}
        unverified = fact.get(SOURCE_MEMBERSHIP_ONLY) is True
        result.append({
            # The id a recommendation cites this fact by (recommendation_coverage
            # sources, statements); the plan's record of the fact carries it.
            "fact_id": identities[index],
            "source_quote": quote,
            **annotations,
            **({"category": "source_excerpt", **{key: "" for key in ANNOTATION_FIELDS if key != "category"}}
               if unverified else {}),
            "annotation_authority": "unverified" if unverified else "accepted_record",
            "assessment_annotations": annotations if unverified else {},
        })
    return result
