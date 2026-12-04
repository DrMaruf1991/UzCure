"""One answer to "which plans may this patient touch, and which one is live".

FLOW-012. A replaced plan keeps `status="delivered"` — correctly, it was
delivered, and the deliver path (frozen) must not rewrite history. So neither
status nor ownership can tell a patient's live plan from a version their
clinician has already replaced, and nothing but `is_current_version` settles it.

This module exists because that decision was being made in four places at once.
Round 2 gave the patient READS a single projection, but it lived as a private
helper inside `app/api/endpoints/plans.py`, so the reads in
`patient_upcoming.py` and `patient_documents.py` and every patient WRITE kept
their own predicates — and the writes' predicate was ownership alone. A patient
could act on a plan the API would not show them. A rule that decides
authorization cannot live in one endpoint module and be copied into the others;
it has to be somewhere all of them import.

The projection is `patient_readable_plans`. Everything else here is defined in
terms of it, so a plan can never be listed by one surface, refused by a second
and silently written by a third.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Iterable, Optional

from sqlalchemy.orm import Session

from app.core.exception_handler import AppException
from app.core.messages import MessageKey
from app.domain.plan.lifecycle import PATIENT_VISIBLE_STATUSES
from app.models.rehab_plan import RehabPlan

# The statuses a patient may see at all. `is_approved` is applied alongside it
# because the endpoints have always applied both, and `is_patient_visible`'s
# docstring records that the two agree only by way of the transition graph.
PATIENT_READABLE_STATUSES = tuple(s.value for s in PATIENT_VISIBLE_STATUSES)


def patient_readable_plans(db: Session, *, patient_id: int, clinic_id: int):
    """This patient's readable plans: their clinic, patient-visible, approved.

    A query, not a list, so callers can add `.filter(RehabPlan.id == ...)` or
    order it without a second predicate that could drift from this one.
    """
    return db.query(RehabPlan).filter(
        RehabPlan.patient_id == patient_id,
        RehabPlan.clinic_id == clinic_id,
        RehabPlan.status.in_(PATIENT_READABLE_STATUSES),
        RehabPlan.is_approved.is_(True),
    )


def current_of(plans: Iterable) -> Optional[int]:
    """The current plan among rows ALREADY fetched from the readable set.

    The same decision `current_version_plan_id` makes in SQL, expressed over a
    result set a caller is holding, so a read that has already selected every
    readable row does not go back for a second, later snapshot. The ordering is
    the resolver's: flagged-current first, then most recent, then highest id.
    """
    rows = list(plans)
    if not rows:
        return None
    best = max(
        rows,
        key=lambda p: (
            p.is_current_version is True,
            p.created_at or datetime.min.replace(tzinfo=timezone.utc),
            p.id,
        ),
    )
    return int(best.id)


def current_version_plan_id(db: Session, *, patient_id: int, clinic_id: int) -> Optional[int]:
    """The id of the patient's live plan, resolved over what they may READ.

    Two decisions, both of which an earlier version of this resolver got wrong:

    **It resolves over the patient-readable projection, not the whole table.**
    Resolving over every row let a patient reading their delivered plan be told
    `superseded_by_plan_id: <id of an approved-but-undelivered draft>` — an id
    for a document these endpoints refuse to serve them. A replacement
    reference has to authorize its TARGET as well as its source. Worse than the
    leak: startability was gated on that resolution, so an invisible draft made
    the patient's own delivered plan unstartable.

    **With no row flagged current, the most recent readable plan IS current.**
    `is_current_version` is nullable with a Python-side default, so any row not
    written through the ORM path can be NULL, and reading `bool(None)` as
    "superseded" labelled a patient's only plan a replaced version. It also
    covers the case where the truly-current row exists but is not yet the
    patient's: the last plan they were actually given is the plan they are on.

    A row a clinician explicitly superseded is never promoted while a readable
    flagged-current row exists — the TRUE row always sorts first.
    """
    row = (
        patient_readable_plans(db, patient_id=patient_id, clinic_id=clinic_id)
        .order_by(
            # `.is_(True)` rather than the column, so FALSE and NULL both sort
            # as "not flagged current" (DESC puts NULLs first in Postgres).
            RehabPlan.is_current_version.is_(True).desc(),
            RehabPlan.created_at.desc(),
            RehabPlan.id.desc(),
        )
        .first()
    )
    return int(row.id) if row is not None else None


def version_truth(plan: RehabPlan, current_plan_id: Optional[int]) -> dict:
    """The two fields every patient-facing plan read owes the client.

    `is_current_version` and `superseded_by_plan_id` are computed together so
    they can never contradict each other: exactly one of "this is your plan"
    and "this was replaced by plan N" is true of any row.

    `superseded_by_plan_id` is null whenever there is nothing the patient may
    open — never a plan id they cannot read. False plus null is a real and
    honest answer: "not your live version, and there is nothing further we can
    show you."

    Read-only history is deliberately still SERVED. A patient following an old
    notification link should be able to read what they were told last week;
    what they must not be able to do is mistake it for what they were told
    today, which is what a response carrying no version field left them to do.
    """
    if current_plan_id is not None:
        is_current = plan.id == current_plan_id
    else:
        is_current = bool(plan.is_current_version)
    return {
        "is_current_version": is_current,
        "superseded_by_plan_id": None if is_current else current_plan_id,
    }


def require_readable_plan(
    db: Session, *, patient_id: int, clinic_id: int, plan_id: int
) -> RehabPlan:
    """One of this patient's readable plans, or 404 — superseded or not.

    For the writes that record a fact about something that really happened, and
    so remain correct on a version that has since been replaced.
    """
    plan = (
        patient_readable_plans(db, patient_id=patient_id, clinic_id=clinic_id)
        .filter(RehabPlan.id == plan_id)
        .first()
    )
    if plan is None:
        # Exactly what the reads answer. A refusal that named the status would
        # disclose something about a document this API will not show them —
        # which is what `400 Cannot set start date in status 'approved'` did.
        raise AppException.not_found(MessageKey.PLAN_NOT_FOUND)
    return plan


def require_actionable_plan(
    db: Session, *, patient_id: int, clinic_id: int, plan_id: int
) -> RehabPlan:
    """The plan a patient may ACT on: readable, and not replaced.

    Two wrongs, two different answers, deliberately:

    * **Not readable → 404**, identical to the reads, disclosing nothing.
    * **Readable but superseded → 409 `PLAN_SUPERSEDED`, naming
      `current_plan_id`.** Not 404: the patient CAN read this plan — the read
      serves it as history — so calling it "not found" would be a lie, and
      would strand someone who tapped "start" on yesterday's instructions with
      nowhere to go. The read says what replaced it; the write refuses and says
      the same thing, so the client can move the action to the live plan.

    Callers that record a historical fact rather than change a plan (the
    delivery confirmations) use `require_readable_plan` instead.
    """
    plan = require_readable_plan(db, patient_id=patient_id, clinic_id=clinic_id, plan_id=plan_id)
    current_plan_id = current_version_plan_id(db, patient_id=patient_id, clinic_id=clinic_id)
    if current_plan_id is not None and plan.id != current_plan_id:
        raise AppException.conflict(
            MessageKey.PLAN_SUPERSEDED,
            details=[{"current_plan_id": current_plan_id}],
        )
    return plan
