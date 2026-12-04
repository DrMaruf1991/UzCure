"""Every documented current problem reaches a need, a delivered item, or the doctor (NEED-1).

WHY. The need universe was whatever Call 1 named, as a closed list of
functional tasks citing whole source documents. Nothing compared the accepted
facts with the needs, so a documented problem no need named was absent from
the plan and from every check: staging 2026-10-10/11, TKA 8b29f360 (quadriceps
3/5, knee flexion 70 deg: no range-of-motion or quadriceps exercise), hip
092c21f0 (COPD GOLD 3, sarcopenia, MMSE 21: no breathing, nutrition or
strength need), ARDS 100cedf4 (MRC sum 44/60: no strengthening), stroke
bdd24020 (PHQ-9 14, cognition, caregiver: no need). Every one of those facts
was accepted and shown in `case_facts`.

WHAT IS CLOSED. The facts Call 1 accepted as current and present under the
record sections that hold a patient's problems and limitations
(`CLOSURE_SECTIONS`, the IPS sections of domain/fact_categories). A record
taxonomy decides the scope, never a clinical word list; which facts matter
for rehabilitation is Call 1's reading, and this module only checks that the
reading is complete against Call 1's own facts.

STATES, per fact:
    served           a need cites it and that need is served in the delivered
                     plan (an exercise names the need), or a delivered item is
                     grounded in the fact (claim provenance cites it)
    need_not_served  a need cites it and nothing in the delivered plan serves
                     the need or cites the fact
    not_addressed    no need cites it and no delivered item cites it

The doctor is told about every fact that is not served
(`DOCUMENTED_PROBLEM_NOT_ADDRESSED`). It is information for the doctor's
review, not an approval blocker: the minimum safety layer blocks only a named
patient-safety risk.

Identities and membership only; nothing here is clinical knowledge.
"""

from __future__ import annotations

import re
from typing import Any, Iterable, Mapping, Sequence

# The IPS sections (domain/fact_categories) that hold the patient's problems,
# limitations and their context: the condition, every other current problem,
# functional status, measured results (strength, range, scales, laboratory)
# and the social situation (support, home). Alerts are restrictions (plan
# constraints), medications have their own schedule and closure (MED roots).
CLOSURE_SECTIONS: tuple[str, ...] = (
    "index_condition",
    "comorbidity",
    "functional_status",
    "diagnostic_result",
    "social_history",
)

DOCUMENTED_PROBLEM_NOT_ADDRESSED = "documented_problem_not_addressed"

SERVED = "served"
NEED_NOT_SERVED = "need_not_served"
NOT_ADDRESSED = "not_addressed"

_EXERCISE_PATH = re.compile(r"phases\.(\d+)\.exercises\.(\d+)")


def _annotation(fact: Mapping[str, Any], key: str) -> str:
    """The fact's own label, or its assessment annotation on a projected record."""
    value = fact.get(key)
    if not value or (key == "category" and value == "source_excerpt"):
        value = (fact.get("assessment_annotations") or {}).get(key)
    return str(value or "").strip().lower()


def in_scope(fact: Mapping[str, Any]) -> bool:
    """A current, present fact filed under a problem section."""
    return (
        _annotation(fact, "category") in CLOSURE_SECTIONS
        and _annotation(fact, "temporality") == "current"
        and _annotation(fact, "presence") == "present"
    )


def needs_by_fact(needs: Iterable[Mapping[str, Any]]) -> dict[str, list[str]]:
    """fact_id -> the need ids that cite it, in need order."""
    out: dict[str, list[str]] = {}
    for need in needs or []:
        if not isinstance(need, Mapping):
            continue
        need_id = str(need.get("need_id") or "").strip()
        for fact_id in need.get("fact_ids") or []:
            fact_id = str(fact_id or "").strip()
            if need_id and fact_id and need_id not in out.setdefault(fact_id, []):
                out[fact_id].append(need_id)
    return out


def served_need_ids(plan: Any, withheld: Iterable[str] = ()) -> set[str]:
    """Need ids an exercise of the delivered plan names (a withheld exercise serves nothing)."""
    removed = set(withheld or ())
    out: set[str] = set()
    if not isinstance(plan, Mapping):
        return out
    for pi, phase in enumerate(plan.get("phases") or []):
        if not isinstance(phase, Mapping) or f"phases.{pi}" in removed:
            continue
        for ei, exercise in enumerate(phase.get("exercises") or []):
            if not isinstance(exercise, Mapping) or f"phases.{pi}.exercises.{ei}" in removed:
                continue
            need_id = str(exercise.get("need_id") or "").strip()
            if need_id:
                out.add(need_id)
                # a task component serves its parent's citations too
                out.add(need_id.split(":", 1)[0])
    return out


def grounded_fact_ids(claim_provenance: Iterable[Mapping[str, Any]]) -> set[str]:
    """Facts a delivered item of the plan is grounded in (claim provenance rows)."""
    out: set[str] = set()
    for row in claim_provenance or []:
        if not isinstance(row, Mapping) or row.get("withheld") is True:
            continue
        out.update(str(v) for v in row.get("patient_fact_ids") or [] if str(v or "").strip())
    return out


def close_facts(
    facts: Sequence[Mapping[str, Any]],
    needs: Iterable[Mapping[str, Any]],
    *,
    plan: Any = None,
    withheld: Iterable[str] = (),
    claim_provenance: Iterable[Mapping[str, Any]] = (),
) -> dict[str, Any]:
    """The closure record: every in-scope fact with its needs and state."""
    cited = needs_by_fact(needs)
    known = {str(f.get("fact_id") or "") for f in facts if isinstance(f, Mapping)}
    served = served_need_ids(plan, withheld)
    grounded = grounded_fact_ids(claim_provenance)
    rows = []
    for fact in facts:
        if not isinstance(fact, Mapping) or not in_scope(fact):
            continue
        fact_id = str(fact.get("fact_id") or "")
        if not fact_id:
            continue
        need_ids = list(cited.get(fact_id) or [])
        if fact_id in grounded or any(n in served for n in need_ids):
            state = SERVED
        elif need_ids:
            state = NEED_NOT_SERVED
        else:
            state = NOT_ADDRESSED
        rows.append({
            "fact_id": fact_id,
            "category": _annotation(fact, "category"),
            "need_ids": need_ids,
            "grounded": fact_id in grounded,
            "state": state,
        })
    return {
        "contract": "need-closure/1",
        "sections": list(CLOSURE_SECTIONS),
        "facts": rows,
        # A need citing a fact this run does not hold (dropped at quote
        # validation or quarantine, or never written) is recorded, not trusted.
        "unknown_fact_refs": sorted({f for f in cited if f not in known}),
    }


def closure_finding(
    closure: Mapping[str, Any], facts: Sequence[Mapping[str, Any]] = ()
) -> dict[str, Any] | None:
    """One doctor-facing finding naming every in-scope fact the plan does not serve.

    Each row is named by the fact's own source quotation (the case's words),
    which only the finding carries; the closure record holds ids and states.
    """
    from app.features.plan_generation.domain.finding_subjects import SUBJECT_MAX_CHARS

    open_rows = [row for row in closure.get("facts") or [] if row.get("state") != SERVED]
    if not open_rows:
        return None
    quotes = {
        str(f.get("fact_id") or ""): str(f.get("source_quote") or "").strip()
        for f in facts if isinstance(f, Mapping)
    }
    unaddressed = [row["fact_id"] for row in open_rows if row["state"] == NOT_ADDRESSED]
    unserved = [row["fact_id"] for row in open_rows if row["state"] == NEED_NOT_SERVED]
    parts = []
    if unaddressed:
        parts.append(f"{len(unaddressed)} documented current problem(s) have no need and no plan item: "
                     + ", ".join(unaddressed[:12]))
    if unserved:
        parts.append(f"{len(unserved)} have a need that no delivered item serves: " + ", ".join(unserved[:12]))
    return {
        "kind": DOCUMENTED_PROBLEM_NOT_ADDRESSED,
        "outcome": "PROCEED",
        "detail": "; ".join(parts) + ". The doctor decides whether the plan addresses them.",
        "paths": [row["fact_id"] for row in open_rows],
        "fact_states": {row["fact_id"]: row["state"] for row in open_rows},
        "subjects": {
            fact_id: {"text": quote[:SUBJECT_MAX_CHARS], "source": "case"}
            for fact_id, quote in quotes.items()
            if fact_id in {row["fact_id"] for row in open_rows} and quote
        },
    }
