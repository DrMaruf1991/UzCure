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
                "value": quote,
                "authority": "source_quote_only",
            })
        else:
            result.append({key: value for key, value in fact.items() if not key.startswith("_")})
    return result


def doctor_source_facts(assessment: Mapping[str, Any]) -> list[dict[str, Any]]:
    """Preserve excerpts and explicitly demote unverified semantic labels."""
    result = []
    for fact in assessment.get("facts") or []:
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
            "source_quote": quote[:1000],
            **annotations,
            **({"category": "source_excerpt", **{key: "" for key in ANNOTATION_FIELDS if key != "category"}}
               if unverified else {}),
            "annotation_authority": "unverified" if unverified else "accepted_record",
            "assessment_annotations": annotations if unverified else {},
        })
    return result[:80]
