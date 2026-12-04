"""Serving a patient's record to another hospital, under one disclosure grant.

    "Do not implement unrestricted cross-hospital database access ... MINIMUM-
     NECESSARY disclosure, provenance ... access audit."          — v7 §18/§76

WHAT WAS MISSING

`disclosure_grants` recorded authority to release named categories of one
patient's record, under a stated legal basis, until a stated date. Nothing ever
served data under one. The permits existed and no door opened with them, which
made the whole governance layer decorative — permits nobody checks are worse
than no permits, because they suggest a control that is not there.

The only cross-hospital read in the system (`get_cross_clinic_history`) uses the
older per-patient grant and returns a fixed summary. It cannot express "this
clinic may see medications but not labs", which is what minimum-necessary means
operationally.

HOW SCOPE IS ENFORCED

One request asks for ONE category. `assert_may_disclose` decides, and this
module then reads only that category. A caller granted `medications` who asks
for `labs` is refused — not silently given an empty list, which would read as
"this patient has no labs" and is a different, dangerous statement.

The mapping below is deliberately explicit rather than generic. A scope that
this module does not know how to read is refused rather than approximated, so
adding a category is a decision someone makes on purpose.

EVERY READ IS RECORDED

`record_access` writes what was actually read, by whom, under which basis, and
how many records. A grant that was never exercised and one exercised two
hundred times are otherwise indistinguishable, and §76 requires cross-hospital
access to be audited — which means the USE, not merely the authority.
"""

from __future__ import annotations

import logging

from sqlalchemy.orm import Session

from app.models.exchange_governance import (
    SCOPE_ALLERGIES,
    SCOPE_DIAGNOSES,
    SCOPE_LABS,
    SCOPE_MEDICATIONS,
    SCOPE_OUTCOMES,
    SCOPE_REHAB_PLAN,
)

logger = logging.getLogger(__name__)


class UnsupportedScope(ValueError):
    """A scope this module cannot read.

    Distinct from "not permitted": the grant may well allow it, but nothing here
    knows how to fetch it. Refusing is the honest answer; returning an empty
    list would assert the patient has no such records.
    """


def _diagnoses(ro: Session, patient_id: int) -> list[dict]:
    from app.models.patient import Patient

    p = ro.query(Patient).filter(Patient.id == patient_id).first()
    if p is None or not getattr(p, "diagnosis", None):
        return []
    return [{"diagnosis": p.diagnosis}]


def _medications(ro: Session, patient_id: int) -> list[dict]:
    from app.models.patient_medication import PatientMedication

    rows = (
        ro.query(PatientMedication)
        .filter(PatientMedication.patient_id == patient_id)
        .order_by(PatientMedication.id.desc())
        .all()
    )
    return [
        {
            "name": r.medication_name or r.drug_name,
            "dose": r.dose,
            "frequency": r.frequency,
            "route": r.route,
            "is_active": bool(r.is_active),
        }
        for r in rows
    ]


def _allergies(ro: Session, patient_id: int) -> list[dict]:
    from app.models.patient_allergy import PatientAllergy

    rows = (
        ro.query(PatientAllergy)
        .filter(PatientAllergy.patient_id == patient_id)
        .order_by(PatientAllergy.id.desc())
        .all()
    )
    return [{"allergen": r.allergen, "type": r.allergy_type, "severity": r.severity} for r in rows]


def _labs(ro: Session, patient_id: int) -> list[dict]:
    from app.models.patient_lab_result import PatientLabResult

    rows = (
        ro.query(PatientLabResult)
        .filter(PatientLabResult.patient_id == patient_id)
        .order_by(PatientLabResult.id.desc())
        .limit(200)
        .all()
    )
    return [
        {
            "test_name": r.test_name,
            "loinc_code": r.loinc_code,
            "value": str(r.value) if r.value is not None else None,
            "unit": r.unit,
            # Carried because a receiving clinician reading a bare number
            # cannot tell whether it was flagged by the originating lab.
            # None = not assessed against a range; never rendered as normal.
            "is_abnormal": r.is_abnormal,
            "collected_at": r.collected_at.isoformat() if r.collected_at else None,
        }
        for r in rows
    ]


def _rehab_plan(ro: Session, patient_id: int) -> list[dict]:
    from app.models.rehab_plan import RehabPlan

    rows = (
        ro.query(RehabPlan)
        .filter(RehabPlan.patient_id == patient_id)
        .order_by(RehabPlan.id.desc())
        .limit(20)
        .all()
    )
    return [
        {
            "plan_id": r.id,
            "status": r.status,
            "created_at": r.created_at.isoformat() if r.created_at else None,
        }
        for r in rows
    ]


def _outcomes(ro: Session, patient_id: int) -> list[dict]:
    from app.models.rehab_progress import RehabProgress

    rows = (
        ro.query(RehabProgress)
        .filter(RehabProgress.patient_id == patient_id)
        .order_by(RehabProgress.id.desc())
        .limit(20)
        .all()
    )
    return [
        {
            "current_day": r.current_day,
            "current_phase": r.current_phase,
            "plan_start_date": r.plan_start_date.isoformat() if r.plan_start_date else None,
            "last_completed_date": (
                r.last_completed_date.isoformat() if r.last_completed_date else None
            ),
        }
        for r in rows
    ]


# Explicit, not generic. Each entry is a decision that this category may cross an
# organisational boundary and in what shape.
_READERS = {
    SCOPE_DIAGNOSES: _diagnoses,
    SCOPE_MEDICATIONS: _medications,
    SCOPE_ALLERGIES: _allergies,
    SCOPE_LABS: _labs,
    SCOPE_REHAB_PLAN: _rehab_plan,
    SCOPE_OUTCOMES: _outcomes,
}

SUPPORTED_SCOPES = frozenset(_READERS)


def read_scope(ro: Session, *, patient_id: int, scope: str) -> list[dict]:
    """Read exactly one category for one patient, from an origin-pinned session.

    `ro` must already be pinned to the disclosing clinic's RLS context by the
    caller; this function performs no authorisation of its own. Authorisation is
    `assert_may_disclose`, which runs first and refuses before any read happens.
    """
    reader = _READERS.get(scope)
    if reader is None:
        raise UnsupportedScope(
            f"no reader for scope {scope!r}; supported: {', '.join(sorted(SUPPORTED_SCOPES))}"
        )
    return reader(ro, patient_id)
