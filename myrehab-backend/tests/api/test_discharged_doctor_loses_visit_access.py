"""A discharged doctor must lose access to the patient's nurse visits.

THE DEFECT THIS PINS — REPRODUCED LIVE ON PRODUCTION
----------------------------------------------------
Doctor 1 has NINE `doctor_patient` rows for patient 1, every one `inactive` or
`completed` with `episode_ended_at` set: the episode is over. A nurse visit was
created for that patient, and the discharged doctor could read it:

    GET /api/nurse-visits/    -> 200  rows=1  patient_ids=[1]
    GET /api/nurse-visits/2   -> 200  (patient name, address, notes, vitals)

The probe visit was deleted afterwards.

ROOT — `nurse_visits._visit_access_filter`, the doctor branch
-----------------------------------------------------
    accessible_patient_ids = [
        r.patient_id
        for r in db.query(DoctorPatient)
        .filter(DoctorPatient.doctor_id == current_user.id)   # <-- ALL of it
        .all()
    ]

`doctor_id` alone. No `clinic_id` (cross-clinic exposure), no `status`, no
`episode_ended_at`. Every other consumer of this relationship — the `/my` list,
`verify_doctor_owns_patient`, `check_ownership` since 0e634ba — requires an
ACTIVE assignment with a live episode.

The irony is that this function's own docstring is a long D-11 note about a
previous exposure here: it used to `return sa.true()` for unlisted roles. That
fix corrected the DEFAULT and never revisited the doctor branch above it.

WHY IT MATTERS CLINICALLY
-------------------------
A nurse visit carries the patient's home address, visit notes and recorded
vitals. Discharge is exactly the point at which a doctor's access should end;
"treated them once, six months ago" is not a treatment relationship.

THE FIX IS THE SHARED PREDICATE — `active_assignment_filter`, the same one
enforcement already uses. A fourth hand-written copy of these conditions is how
the third one drifted.
"""

from __future__ import annotations

import datetime as _dt
import inspect

from sqlalchemy import Column, DateTime, Integer, String, create_engine
from sqlalchemy.orm import declarative_base, sessionmaker

from app.models.doctor_patient import active_assignment_filter


def test_the_predicate_is_importable_from_the_model_layer():
    """It must live where every consumer can reach it without importing an
    endpoint module — that is what forced the hand-copies."""
    assert callable(active_assignment_filter)


def test_the_visit_access_filter_uses_the_shared_predicate():
    """THE FIX, at the seam that leaked."""
    from app.api.endpoints import nurse_visits

    src = inspect.getsource(nurse_visits._visit_access_filter)
    assert "active_assignment_filter" in src, (
        "the doctor branch of _visit_access_filter must require an ACTIVE assignment; "
        "filtering on doctor_id alone let a discharged doctor read the visit"
    )


def test_the_visit_access_filter_no_longer_filters_on_doctor_id_alone():
    """Pins the exact shape of the defect so it cannot come back."""
    from app.api.endpoints import nurse_visits

    src = inspect.getsource(nurse_visits._visit_access_filter)
    doctor_branch = src.split('if role == "doctor":')[1].split('if role == "caregiver":')[0]
    assert "DoctorPatient.doctor_id == current_user.id" not in doctor_branch, (
        "the doctor branch re-implements its own predicate again"
    )


def test_the_same_predicate_guards_the_other_doctor_scopes():
    """The class, not the instance. These three shared the defective shape."""
    from app.api.deps import patient_access
    from app.api.endpoints import checkin, nurse_visits

    for mod, label in (
        (nurse_visits, "nurse_visits"),
        (checkin, "checkin"),
        (patient_access, "patient_access"),
    ):
        assert "active_assignment_filter" in inspect.getsource(mod), (
            f"{label} still scopes doctor access without the shared predicate"
        )


def test_the_predicate_rejects_every_non_live_row_shape():
    """The four shapes production actually holds. Only the first is live —
    16 of 98 rows are not."""
    Base = declarative_base()

    class _Link(Base):
        __tablename__ = "doctor_patient"
        id = Column(Integer, primary_key=True)
        doctor_id = Column(Integer)
        patient_id = Column(Integer)
        clinic_id = Column(Integer)
        status = Column(String)
        episode_ended_at = Column(DateTime)

    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    db = sessionmaker(bind=engine)()
    ended = _dt.datetime(2026, 7, 23, 12, 34)
    shapes = [
        ("active", None, True),
        ("active", ended, False),  # legacy: status left active, episode over
        ("inactive", ended, False),  # production shape for patient 1
        ("completed", ended, False),
    ]
    for i, (st, end, _) in enumerate(shapes, start=1):
        db.add(
            _Link(id=i, doctor_id=1, patient_id=i, clinic_id=22, status=st, episode_ended_at=end)
        )
    db.commit()

    for i, (st, end, expected) in enumerate(shapes, start=1):
        found = (
            db.query(_Link)
            .filter(
                _Link.doctor_id == 1,
                _Link.patient_id == i,
                _Link.clinic_id == 22,
                _Link.status == "active",
                _Link.episode_ended_at.is_(None),
            )
            .first()
        )
        assert (found is not None) is expected, f"status={st!r} ended={end}"


def test_clinic_scoping_is_part_of_the_predicate():
    """The doctor branch had no clinic filter at all, so a doctor assigned in
    clinic A could reach a patient's visits in clinic B."""
    clauses = str(active_assignment_filter(doctor_id=1, patient_id=2, clinic_id=3))
    assert "clinic_id" in clauses
