"""A case-wide restriction has one structured home and reaches every exercise (CON).

WHY. A restriction a clinician gave that binds ALL of the patient's activity
for a period (the surgeon's posterior hip precautions for 6 weeks, a
weight-bearing order) had no structured home. Call 1 kept restrictions only per
need (`retrieval_needs[].restrictions`, 053af72); the author was left to repeat
the restriction in every exercise's precautions, and the patient's stop rules
are built from those precautions alone (patient_projection.patient_exercise_row
-> plan_exercises.precautions). Staging hip 092c21f0 (2026-10-10): fact-04 was
one safety alert, 2 of 5 exercise rows stated it in full, the standing and
stair rows omitted it.

THE HOME. Call 1 recognises each case-wide restriction (`case_restrictions`:
kind and the fact_ids of the accepted facts that record it; the LLM reads the
case, nothing here does). The author writes ONE safety alert for it, addressed
to the patient, marked `binds_every_exercise` and grounded in those facts. That
alert is verified, translated and edited like every other alert, and the
projection appends it to the precautions of every exercise card the patient
receives. A restriction no delivered binding alert carries is named to the
doctor (CASE_RESTRICTION_NOT_BOUND).

Identities and structure only; nothing here is clinical knowledge.
"""

from __future__ import annotations

from typing import Any, Iterable, Mapping, Sequence

CASE_RESTRICTION_NOT_BOUND = "case_restriction_not_bound"
BOUND = "bound"
NOT_BOUND = "not_bound"


def accepted_case_restrictions(assessment: Mapping[str, Any] | None) -> list[dict[str, Any]]:
    """Call 1's case-wide restrictions, each citing at least one accepted fact.

    A fact id this run does not hold is dropped from its row; a row left with
    none is not a restriction the plan can be checked against and is dropped.
    """
    known = {
        str(f.get("fact_id") or "")
        for f in (assessment or {}).get("facts") or []
        if isinstance(f, Mapping) and str(f.get("fact_id") or "")
    }
    rows = []
    for row in (assessment or {}).get("case_restrictions") or []:
        if not isinstance(row, Mapping):
            continue
        fact_ids = list(dict.fromkeys(str(f) for f in row.get("fact_ids") or [] if str(f) in known))
        if fact_ids:
            rows.append({"kind": str(row.get("kind") or "other"), "fact_ids": fact_ids})
    return rows


def _alerts(plan: Any) -> list[Any]:
    return list(plan.get("safety_alerts") or []) if isinstance(plan, Mapping) else []


def binding_alert_texts(plan: Any) -> list[str]:
    """The text of every delivered safety alert that binds every exercise."""
    texts = []
    for alert in _alerts(plan):
        if isinstance(alert, Mapping) and alert.get("binds_every_exercise") is True:
            text = " ".join(str(alert.get(k) or "").strip() for k in ("alert", "detail") if str(alert.get(k) or "").strip())
            if text and text not in texts:
                texts.append(text)
    return texts


def with_bound_restrictions(precautions: str, bound: Sequence[str]) -> str:
    """An exercise's precautions with every binding restriction it does not already state."""
    own = str(precautions or "").strip()
    missing = [text for text in bound if text and text not in own]
    return " ".join([own, *missing]).strip()


def restriction_record(
    rows: Sequence[Mapping[str, Any]],
    plan: Any,
    claim_provenance: Iterable[Mapping[str, Any]],
) -> list[dict[str, Any]]:
    """Each restriction with the delivered binding alert that carries it, or not_bound."""
    alerts = _alerts(plan)
    cited: dict[str, set[str]] = {}
    for row in claim_provenance or []:
        if isinstance(row, Mapping) and row.get("withheld") is not True:
            cited.setdefault(str(row.get("claim_path") or ""), set()).update(
                str(v) for v in row.get("patient_fact_ids") or [])
    out = []
    for row in rows:
        facts = set(row.get("fact_ids") or [])
        path = next((
            f"safety_alerts.{index}"
            for index, alert in enumerate(alerts)
            if isinstance(alert, Mapping) and alert.get("binds_every_exercise") is True
            and facts & cited.get(f"safety_alerts.{index}", set())
        ), None)
        out.append({"kind": row.get("kind"), "fact_ids": list(row.get("fact_ids") or []),
                    "state": BOUND if path else NOT_BOUND, "alert_path": path})
    return out


def not_bound_finding(
    record: Sequence[Mapping[str, Any]], facts: Sequence[Mapping[str, Any]] = ()
) -> dict[str, Any] | None:
    """One finding naming every case-wide restriction the delivered plan does not carry."""
    from app.features.plan_generation.domain.finding_subjects import SUBJECT_MAX_CHARS

    open_rows = [row for row in record if row.get("state") != BOUND]
    if not open_rows:
        return None
    quotes = {str(f.get("fact_id") or ""): str(f.get("source_quote") or "").strip()
              for f in facts if isinstance(f, Mapping)}
    paths = [row["fact_ids"][0] for row in open_rows]
    return {
        "kind": CASE_RESTRICTION_NOT_BOUND,
        "outcome": "DOCTOR_ATTENTION",
        "detail": (
            f"{len(open_rows)} restriction(s) the record gives for all of the patient's activity are not "
            "carried by a safety alert that applies to every exercise: " + ", ".join(paths)
            + ". The patient's exercise instructions do not state them; add them before approval."
        ),
        "paths": paths,
        "subjects": {path: {"text": quotes[path][:SUBJECT_MAX_CHARS], "source": "case"}
                     for path in paths if quotes.get(path)},
    }
