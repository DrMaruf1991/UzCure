"""Hold affected decisions, not everything (B2B item 3, owner never-fail spec).

Four stops used to hand the doctor an EMPTY draft although most of the run was
sound (ledger/resolutions/never-fail.json, the d4 / d6 / d8 / d18 deviations).
Each now withholds only the element that failed and says so:

* d4  - a layer-1 fact that breaks the schema or cites a source the server
        never supplied is dropped with a Doctor Attention finding; the rest of
        the assessment is graded as before (any other schema or id fault still
        stops the run).
* d6  - a quarantined identifier value echoed elsewhere in the assessment is
        redacted from every string before anything downstream reads it, and
        re-scanned; the run continues only when no echo remains, so nothing
        unredacted is ever sent (the stop stays when redaction cannot clear it).
* d8  - an evidence question whose routing is invalid (no identity, no valid
        need state), or that reuses another question's id, is not searched; the
        valid ones are; a case with no question at all proceeds with no pack.
        Each is a disclosed gap.
* d18 - retired 2026-10-14 (R-W7-1): a plan verification partly refused is
        delivered by the ONE pipeline path, the refused content withheld and
        named, approval refused until the doctor writes each required text
        (plan_body.DOCTOR_WRITTEN_PHASE_FIELDS). The separate "verified
        remainder" rebuilt the plan with its media, exercise drafts, medicines,
        verdicts and doctor proposals set empty.

Nothing here writes clinical content, and nothing unverified is presented as
verified.
"""

from __future__ import annotations

import json
import re
from typing import Any, Iterable, Mapping, Sequence

# Finding kinds (each has a sentence in review_localization._TEXT, 4 languages).
INVALID_FACTS_WITHHELD = "invalid_facts_withheld"
RESIDUAL_IDENTIFIER_REDACTED = "privacy_residual_identifier_redacted"
EVIDENCE_ROUTING_INVALID = "evidence_routing_invalid"
EVIDENCE_QUESTIONS_ABSENT = "evidence_questions_absent"

_FACT_INDEX = re.compile(r"^facts/(\d+)(?:/|:)")
_REDACTED = "[REDACTED]"


# ── d4 ────────────────────────────────────────────────────────────────────


def bad_fact_indexes(
    assessment: Mapping[str, Any], schema: Mapping[str, Any] | None, supplied_ids: Iterable[str]
) -> list[int]:
    """Facts that break the schema or cite a source the server did not supply.

    `schema=None`: the answer already satisfied this schema or a stricter one
    (HX F-G14); only membership is checked.
    """
    from app.features.plan_generation.policy.failure_policy import schema_violations

    facts = assessment.get("facts")
    if not isinstance(facts, list):
        return []
    supplied = {str(s).strip() for s in supplied_ids if str(s or "").strip()}
    bad: set[int] = set()
    for violation in schema_violations(assessment, schema) if schema is not None else []:
        found = _FACT_INDEX.match(violation)
        if found:
            bad.add(int(found.group(1)))
    for index, fact in enumerate(facts):
        if not isinstance(fact, dict):
            bad.add(index)
        elif supplied and str(fact.get("source_id") or "").strip() not in supplied:
            bad.add(index)
    return sorted(i for i in bad if i < len(facts))


def without_facts(assessment: Mapping[str, Any], indexes: Sequence[int]) -> dict[str, Any]:
    drop = set(indexes)
    return {**assessment, "facts": [f for i, f in enumerate(assessment.get("facts") or []) if i not in drop]}


def invalid_facts_finding(assessment: Mapping[str, Any], indexes: Sequence[int]) -> dict[str, Any]:
    facts = assessment.get("facts") or []
    subjects = {
        f"facts[{i}]": {"text": str(facts[i].get("value"))[:200], "source": "assessment"}
        for i in indexes
        if i < len(facts) and isinstance(facts[i], dict) and isinstance(facts[i].get("value"), str)
        and facts[i]["value"].strip()
    }
    return {
        "kind": INVALID_FACTS_WITHHELD,
        "outcome": "DOCTOR_ATTENTION",
        "detail": (
            f"{len(indexes)} extracted fact(s) broke the assessment contract or cited a source that "
            "was not supplied, and were not admitted; the plan was written without them"
        ),
        "paths": [f"facts[{i}]" for i in indexes],
        **({"subjects": subjects} if subjects else {}),
    }


# ── d6 ────────────────────────────────────────────────────────────────────

# Fields a search is built from: a redaction there removes the value (a
# bracketed token is a PubMed field tag), elsewhere it is marked.
_SEARCH_FIELDS = frozenset({
    "condition", "intervention", "population", "rehabilitation_phase", "search_condition",
    "search_intervention", "query", "drugs",
})


def _pattern(value: str) -> re.Pattern[str]:
    # The same token-bounded, case-insensitive membership the quarantine uses.
    return re.compile(r"(?<!\w)" + re.escape(value) + r"(?!\w)", re.IGNORECASE)


def redact_values(value: Any, values: Sequence[str], key: str | None = None) -> tuple[Any, int]:
    """Every occurrence of each value removed from every string; returns (copy, count)."""
    if isinstance(value, str):
        count = 0
        out = value
        for item in values:
            out, n = _pattern(item).subn("" if key in _SEARCH_FIELDS else _REDACTED, out)
            count += n
        return (" ".join(out.split()) if count and key in _SEARCH_FIELDS else out), count
    if isinstance(value, Mapping):
        total, out = 0, {}
        for k, v in value.items():
            out[k], n = redact_values(v, values, k)
            total += n
        return out, total
    if isinstance(value, (list, tuple)):
        total, out_list = 0, []
        for v in value:
            item, n = redact_values(v, values, key)
            out_list.append(item)
            total += n
        return out_list, total
    return value, 0


def echoes(value: Any, values: Sequence[str]) -> bool:
    if isinstance(value, str):
        return any(_pattern(item).search(value) for item in values)
    if isinstance(value, Mapping):
        return any(echoes(v, values) for v in value.values())
    if isinstance(value, (list, tuple)):
        return any(echoes(v, values) for v in value)
    return False


def redaction_finding(count: int) -> dict[str, Any]:
    # Kinds and counts only: no value, no subject, no case text.
    return {
        "kind": RESIDUAL_IDENTIFIER_REDACTED,
        "rule_kind": "PRIVACY_RESIDUAL_IDENTIFIER_REDACTED",
        "outcome": "DOCTOR_ATTENTION",
        "detail": (
            f"{count} copy(ies) of a value classified as an identifier remained in the assessment and "
            "were redacted before anything was searched or sent; check the original case text"
        ),
        "count": count,
    }


# ── d8 ────────────────────────────────────────────────────────────────────


def routing_invalid_finding(query_ids: Sequence[str], reason: str) -> dict[str, Any]:
    return {
        "kind": EVIDENCE_ROUTING_INVALID,
        "outcome": "DOCTOR_ATTENTION",
        "detail": f"{len(query_ids)} evidence question(s) were not searched: {reason}",
        "paths": [q for q in query_ids if q],
    }


def questions_absent_finding() -> dict[str, Any]:
    return {
        "kind": EVIDENCE_QUESTIONS_ABSENT,
        "outcome": "DOCTOR_ATTENTION",
        "detail": "the assessment named no evidence question; the plan was written with no literature pack",
        "paths": [],
    }
