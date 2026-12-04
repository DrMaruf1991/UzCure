"""What the patient does now is scheduled from day 1, or the doctor is told (PH).

WHY. The activation HOLD is a gate before the programme: the server keeps a
plan with a current acute concern from the patient until the doctor clears it
(safety_review ACUTE_ACTIVATION_REVIEW), and approval is that activation. The
author also wrote the hold INTO the programme. Staging hip 092c21f0
(2026-10-10): phase 1 "Weeks 1-2" held only bed mobility, its progression
criterion was the clinician's clearance, phase 2's entry criterion was the same
clearance, and walking (fact-11: walks 15 m with a frame today; fact-05 full
weight-bearing as tolerated) first appeared on day 15. After activation the
patient would have spent 14 days in bed-only rehabilitation, and nothing told
the doctor.

WHAT IS CHECKED. Every exercise need Call 1 grounded in a CURRENT, PRESENT
functional-status fact (the IPS functional-status section: what the record
documents the patient doing now, at its documented assistance) is placed on the
delivered schedule: the first phase an exercise serving it is in, and that
phase's first day from the delivered phase lengths. A need first served after
phase 1 is named to the doctor (CURRENT_FUNCTION_DEFERRED). Whether the
deferral is right is the doctor's decision; this module only states it.

Identities, fact sections and phase arithmetic only; nothing here is clinical
knowledge.
"""

from __future__ import annotations

from typing import Any, Iterable, Mapping, Sequence

from .need_closure import _annotation

CURRENT_FUNCTION_DEFERRED = "current_function_deferred"
CURRENT_FUNCTION_SECTION = "functional_status"
DAY_ONE = "day_one"
DEFERRED = "deferred"


def _current_function_facts(facts: Iterable[Mapping[str, Any]]) -> set[str]:
    return {
        str(fact.get("fact_id") or "")
        for fact in facts or []
        if isinstance(fact, Mapping)
        and _annotation(fact, "category") == CURRENT_FUNCTION_SECTION
        and _annotation(fact, "temporality") == "current"
        and _annotation(fact, "presence") == "present"
        and str(fact.get("fact_id") or "")
    }


def _phase_start_days(phases: Sequence[Any]) -> list[int | None]:
    """Day 1 is the day the plan is activated; None once a length is not stated."""
    starts: list[int | None] = []
    day: int | None = 1
    for phase in phases:
        starts.append(day)
        length = phase.get("duration_days") if isinstance(phase, Mapping) else None
        if day is None or isinstance(length, bool) or not isinstance(length, int) or length <= 0:
            day = None
        else:
            day += length
    return starts


def current_function_schedule(
    facts: Iterable[Mapping[str, Any]],
    needs: Iterable[Mapping[str, Any]],
    plan: Any,
) -> list[dict[str, Any]]:
    """One row per need grounded in a current function and served by a delivered exercise."""
    current = _current_function_facts(facts)
    phases = [p for p in ((plan or {}).get("phases") or []) if isinstance(p, Mapping)] if isinstance(plan, Mapping) else []
    starts = _phase_start_days(phases)
    first_phase: dict[str, int] = {}
    for index, phase in enumerate(phases):
        for exercise in phase.get("exercises") or []:
            if not isinstance(exercise, Mapping):
                continue
            need_id = str(exercise.get("need_id") or "").strip().split(":", 1)[0]
            if need_id and need_id not in first_phase:
                first_phase[need_id] = index + 1
    rows = []
    for need in needs or []:
        if not isinstance(need, Mapping):
            continue
        need_id = str(need.get("need_id") or "").strip()
        grounded = [str(f) for f in need.get("fact_ids") or [] if str(f) in current]
        if not need_id or not grounded or need_id not in first_phase:
            continue
        phase_number = first_phase[need_id]
        rows.append({
            "need_id": need_id,
            "fact_ids": grounded,
            "first_phase": phase_number,
            "first_day": starts[phase_number - 1],
            "state": DAY_ONE if phase_number == 1 else DEFERRED,
        })
    return rows


def deferral_findings(
    rows: Sequence[Mapping[str, Any]], needs: Iterable[Mapping[str, Any]]
) -> list[dict[str, Any]]:
    """One finding naming every deferred need, each by Call 1's own words for it."""
    from app.features.plan_generation.domain.finding_subjects import SUBJECT_MAX_CHARS

    deferred = [row for row in rows if row.get("state") == DEFERRED]
    if not deferred:
        return []
    queries = {str(n.get("need_id") or ""): str(n.get("query") or "") for n in needs or [] if isinstance(n, Mapping)}
    return [{
        "kind": CURRENT_FUNCTION_DEFERRED,
        "outcome": "PROCEED",
        "detail": (
            f"{len(deferred)} task(s) the record documents the patient doing now are first scheduled "
            "after phase 1: "
            + ", ".join(f"{row['need_id']} (phase {row['first_phase']}, day {row['first_day'] or 'not stated'}, "
                        f"facts {', '.join(row['fact_ids'])})" for row in deferred[:8])
            + ". The doctor decides whether each starts on day 1."
        ),
        "paths": [f"need_decisions.{row['need_id']}" for row in deferred],
        "subjects": {
            f"need_decisions.{row['need_id']}": {"text": queries[row["need_id"]][:SUBJECT_MAX_CHARS], "source": "registry"}
            for row in deferred if queries.get(row["need_id"])
        },
    }]


def activation_gate_context(review: Mapping[str, Any] | None) -> dict[str, Any]:
    """The verifier's view of the activation hold: its state and named concerns, or nothing.

    The same compact review the author receives (state, concerns with their
    required action); a NORMAL run sends nothing, so its context is unchanged.
    """
    if not isinstance(review, Mapping) or str(review.get("state") or "NORMAL") == "NORMAL":
        return {}
    return {"activation_gate": {
        "state": review.get("state"),
        "concerns": [
            {key: row.get(key) for key in ("concern", "required_action")}
            for row in review.get("concerns") or [] if isinstance(row, Mapping)
        ][:12],
    }}
