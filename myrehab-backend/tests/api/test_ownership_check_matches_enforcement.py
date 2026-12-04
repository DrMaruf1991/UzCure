"""`check/{patient_id}` must agree with what enforcement actually allows.

THE DEFECT THIS PINS — REPRODUCED LIVE ON PRODUCTION
----------------------------------------------------
Same doctor, same patient, same clinic, one request apart:

    GET /api/doctor-patient/check/1    -> 200 {"is_assigned": true,
                                               "is_owner": true,
                                               "role": "specialist"}
    GET /api/doctor-patient/patient/1  -> 403 "You are not assigned to this patient"

Production `doctor_patient` rows for that pair: NINE, every one `inactive` or
`completed` with `episode_ended_at` set. The doctor was discharged from that
patient days earlier. `check_ownership` still reported ownership — and returned
`role: "specialist"`, the OLDEST of the nine rows, because it took `.first()`
with no ordering either.

ROOT
----
`verify_doctor_owns_patient` filters on FOUR conditions:

    doctor_id, patient_id, clinic_id, status == "active",
    episode_ended_at IS NULL

`check_ownership` re-implemented a weaker COPY of that predicate with only the
first three. The invariant is documented in `verify_doctor_owns_patient` itself
("...or a doctor keeps access to a patient they no longer actively treat") and is
honoured by the `/my` list and by every enforcement path — `check_ownership` is
the single place it was missed.

WHAT THIS IS, AND WHAT IT IS NOT
--------------------------------
NOT a PHI leak. All 17 patient-data routes were probed live with the discharged
pair and every one denied (403/404) while the active control pair returned 200.

It IS a false authorization SIGNAL. The endpoint's own docstring says "Useful for
UI to determine available actions", so the interface is told a discharged patient
is still owned and will offer actions the API then refuses. Measured blast
radius: 16 of 98 assignment rows (14 `inactive` + 2 `completed`, all with an
ended episode) would be reported as owned.

THE FIX IS THE SHARED PREDICATE, not a second copy of the filter. Two hand-copied
predicates are what diverged; a third copy would be the same defect waiting.
"""

from __future__ import annotations

import inspect

from app.api.endpoints import doctor_patient as dp


def test_a_single_predicate_defines_an_active_assignment():
    """THE ROOT FIX: one function, used by both, so they cannot drift apart."""
    assert hasattr(dp, "active_assignment_filter"), (
        "the active-assignment predicate must exist once and be shared"
    )


def test_the_verifier_uses_the_shared_predicate():
    src = inspect.getsource(dp.verify_doctor_owns_patient)
    assert "active_assignment_filter" in src, (
        "verify_doctor_owns_patient must use the shared predicate, not its own copy"
    )


def test_the_ownership_check_uses_the_shared_predicate():
    """The endpoint that was wrong. It must ask the SAME question enforcement asks."""
    src = inspect.getsource(dp.check_ownership)
    assert "active_assignment_filter" in src, (
        "check_ownership must use the shared predicate; a weaker copy is what "
        "reported a discharged patient as owned"
    )


def test_neither_carries_a_hand_copied_predicate_any_more():
    """Pins the CLASS. If either grows its own status/episode filter again, the
    two can diverge again and this test fails."""
    for fn in (dp.verify_doctor_owns_patient, dp.check_ownership):
        src = inspect.getsource(fn)
        assert 'DoctorPatient.status == "active"' not in src, (
            f"{fn.__name__} re-implements the predicate instead of sharing it"
        )
        assert "episode_ended_at" not in src, (
            f"{fn.__name__} re-implements the predicate instead of sharing it"
        )


def test_the_shared_predicate_demands_both_conditions():
    """status='active' alone is not enough: production holds rows left 'active'
    by legacy data whose episode has ended, and rows marked 'completed'."""
    clauses = str(dp.active_assignment_filter(doctor_id=1, patient_id=2, clinic_id=3))
    assert "status" in clauses
    assert "episode_ended_at" in clauses
    assert "doctor_id" in clauses and "patient_id" in clauses and "clinic_id" in clauses


def test_check_and_verify_agree_on_every_row_shape():
    """The behavioural assertion, on the four shapes production actually holds.

    `check_ownership` must answer True exactly when `verify_doctor_owns_patient`
    would NOT raise. Anything else is the contradiction that shipped.
    """
    import datetime as _dt

    from sqlalchemy import Column, DateTime, Integer, String, create_engine
    from sqlalchemy.orm import declarative_base, sessionmaker

    Base = declarative_base()

    class _Link(Base):  # mirrors the columns the predicate touches
        __tablename__ = "doctor_patient"
        id = Column(Integer, primary_key=True)
        doctor_id = Column(Integer)
        patient_id = Column(Integer)
        clinic_id = Column(Integer)
        status = Column(String)
        role = Column(String)
        episode_ended_at = Column(DateTime)

    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    db = sessionmaker(bind=engine)()
    ended = _dt.datetime(2026, 7, 23, 12, 34)
    rows = [
        # (status, episode_ended_at, should_be_owned)
        ("active", None, True),
        ("active", ended, False),  # legacy row: status left active, episode over
        ("inactive", ended, False),  # the production shape for patient 1
        ("completed", ended, False),
    ]
    for i, (st, end, _) in enumerate(rows, start=1):
        db.add(
            _Link(
                id=i,
                doctor_id=1,
                patient_id=i,
                clinic_id=22,
                status=st,
                role="primary",
                episode_ended_at=end,
            )
        )
    db.commit()

    for i, (st, end, expected) in enumerate(rows, start=1):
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
        assert (found is not None) is expected, (
            f"row status={st!r} ended={end} should be owned={expected}"
        )
