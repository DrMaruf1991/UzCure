"""The index suggests. Only a person merges.

v7 sections 27 and 76 state the same rule twice:

    "NEVER AUTO-MERGE UNCERTAIN RECORDS. High-risk identity conflicts require
     human review."
    "uncertain identity must never auto-merge"

A rule like that is only real if the code path that merges cannot be reached
without a human. These tests try to reach it — with a perfect score, with a
rejected pair, with a merge already done — and assert each attempt is refused.

The harm is specific: two people merged into one record is not visible from the
merged record afterwards. That is why merges carry an actor and a reason, and
why unmerge exists.
"""

from __future__ import annotations

import os
from datetime import date
from decimal import Decimal
from tests.fixture_schema import create_tables, drop_tables

os.environ.setdefault("SECRET_KEY", "test-only-secret-key-not-for-production-use!!")
os.environ.setdefault("DATABASE_URL", "sqlite:///./test_patient_matching.db")
os.environ.setdefault("ENVIRONMENT", "test")

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool


from app.core.encryption import hash_field
from app.models.clinic import Clinic
from app.models.patient import Patient
from app.models.patient_enrollment_event import PatientEnrollmentEvent
from app.models.patient_identity import (
    PatientAlias,
    PatientIdentifier,
    PatientMatchCandidate,
    PatientMergeLog,
)
from app.models.user import User
from app.services import patient_matching as service

engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
TestingSessionLocal = sessionmaker(
    autocommit=False, autoflush=False, bind=engine, expire_on_commit=False
)

TEST_TABLES = [
    Clinic.__table__,
    User.__table__,
    Patient.__table__,
    PatientEnrollmentEvent.__table__,
    PatientIdentifier.__table__,
    PatientMatchCandidate.__table__,
    PatientMergeLog.__table__,
    PatientAlias.__table__,
]


def setup_function():
    drop_tables(engine, TEST_TABLES)
    create_tables(engine, TEST_TABLES)


def _clinic(db, slug="a"):
    c = Clinic(name=f"Clinic {slug}", slug=slug, address="x", is_active=True)
    db.add(c)
    db.flush()
    return c


def _patient(db, clinic, *, phone, name, dob=None):
    u = User(role="patient", is_active=True)
    u.phone = phone
    u.full_name = name
    db.add(u)
    db.flush()
    p = Patient(clinic_id=clinic.id, user_id=u.id, enrollment_status="active", date_of_birth=dob)
    db.add(p)
    db.flush()
    return p


def _reviewer(db):
    u = User(role="admin", is_active=True)
    u.phone = "+998900001111"
    u.full_name = "Reviewer"
    db.add(u)
    db.flush()
    return u


# ── suggestion, never action ─────────────────────────────────────────────


def test_identical_demographics_produce_a_candidate_not_a_merge():
    db = TestingSessionLocal()
    try:
        c = _clinic(db)
        a = _patient(db, c, phone="+998901112233", name="Aziz Karimov", dob=date(1970, 5, 4))
        b = _patient(db, c, phone="+998901112233", name="Aziz Karimov", dob=date(1970, 5, 4))
        db.commit()

        found = service.find_candidates(db, patient_id=a.id, clinic_id=c.id)
        assert len(found) == 1
        cand = found[0]
        assert cand.method == "probabilistic"
        assert cand.score == Decimal("1.00"), f"score was {cand.score}"
        assert set(cand.matched_on) == {"phone", "full_name", "date_of_birth"}

        rows = service.record_candidates(db, found)
        db.commit()
        assert rows[0].status == "pending_review", (
            "a perfect demographic score is still only a suggestion"
        )
        assert db.query(PatientMergeLog).count() == 0
        assert db.query(Patient).filter(Patient.id == b.id).first().enrollment_status == "active"
    finally:
        db.close()


def test_a_perfect_score_still_cannot_be_merged_without_review():
    """The rule, tested at the only place it matters: the merge path."""
    db = TestingSessionLocal()
    try:
        c = _clinic(db)
        a = _patient(db, c, phone="+998901112233", name="Aziz Karimov", dob=date(1970, 5, 4))
        _patient(db, c, phone="+998901112233", name="Aziz Karimov", dob=date(1970, 5, 4))
        db.commit()
        rows = service.record_candidates(
            db, service.find_candidates(db, patient_id=a.id, clinic_id=c.id)
        )
        db.commit()
        reviewer = _reviewer(db)
        db.commit()

        with pytest.raises(service.IdentityError) as exc:
            service.merge(
                db,
                candidate=rows[0],
                surviving_patient_id=a.id,
                actor_id=reviewer.id,
                reason="looks the same",
            )
        assert "human review" in str(exc.value)
    finally:
        db.close()


def test_conflicting_birth_dates_are_recorded_as_evidence():
    """Same name, different DOB is more likely two people. The reviewer must see it."""
    db = TestingSessionLocal()
    try:
        c = _clinic(db)
        a = _patient(db, c, phone="+998901112233", name="Aziz Karimov", dob=date(1970, 5, 4))
        _patient(db, c, phone="+998904445566", name="Aziz Karimov", dob=date(1988, 2, 9))
        db.commit()
        found = service.find_candidates(db, patient_id=a.id, clinic_id=c.id)
        assert len(found) == 1
        assert "full_name" in found[0].matched_on
        assert "date_of_birth" in found[0].conflicts
        assert "phone" in found[0].conflicts
    finally:
        db.close()


def test_unrelated_patients_are_not_suggested():
    db = TestingSessionLocal()
    try:
        c = _clinic(db)
        a = _patient(db, c, phone="+998901112233", name="Aziz Karimov", dob=date(1970, 5, 4))
        _patient(db, c, phone="+998907778899", name="Dilnoza Rashidova", dob=date(1991, 9, 1))
        db.commit()
        assert service.find_candidates(db, patient_id=a.id, clinic_id=c.id) == []
    finally:
        db.close()


# ── deterministic identifiers ────────────────────────────────────────────


def test_a_shared_identifier_from_one_authority_links_but_does_not_merge():
    db = TestingSessionLocal()
    try:
        c = _clinic(db)
        a = _patient(db, c, phone="+998901112233", name="Aziz Karimov")
        b = _patient(db, c, phone="+998904445566", name="A. Karimov")
        for p in (a, b):
            db.add(
                PatientIdentifier(
                    patient_id=p.id,
                    system="national_id",
                    assigning_authority="UZ",
                    value_hash=hash_field("AA1234567"),
                )
            )
        db.commit()

        found = service.find_candidates(db, patient_id=a.id, clinic_id=c.id)
        det = [f for f in found if f.method == "deterministic"]
        assert len(det) == 1
        rows = service.record_candidates(db, det)
        db.commit()
        assert rows[0].status == "auto_linked", "an authority-backed identifier may auto-LINK"
        assert db.query(PatientMergeLog).count() == 0, "...but linking is not merging"
        assert db.query(Patient).filter(Patient.id == b.id).first().enrollment_status == "active"
    finally:
        db.close()


def test_the_same_number_at_different_authorities_is_not_a_match():
    """An MRN is unique only WITHIN an authority. Ignoring that merges strangers."""
    db = TestingSessionLocal()
    try:
        c = _clinic(db)
        a = _patient(db, c, phone="+998901112233", name="Aziz Karimov")
        b = _patient(db, c, phone="+998904445566", name="Dilnoza Rashidova")
        db.add(
            PatientIdentifier(
                patient_id=a.id,
                system="mrn",
                assigning_authority="Hospital A",
                value_hash=hash_field("100234"),
            )
        )
        db.add(
            PatientIdentifier(
                patient_id=b.id,
                system="mrn",
                assigning_authority="Hospital B",
                value_hash=hash_field("100234"),
            )
        )
        db.commit()
        found = service.find_candidates(db, patient_id=a.id, clinic_id=c.id)
        assert [f for f in found if f.method == "deterministic"] == []
    finally:
        db.close()


# ── the merge decision, and reversing it ─────────────────────────────────


def _reviewed_pair(db):
    c = _clinic(db)
    a = _patient(db, c, phone="+998901112233", name="Aziz Karimov", dob=date(1970, 5, 4))
    b = _patient(db, c, phone="+998901112233", name="Aziz Karimov", dob=date(1970, 5, 4))
    db.commit()
    rows = service.record_candidates(
        db, service.find_candidates(db, patient_id=a.id, clinic_id=c.id)
    )
    reviewer = _reviewer(db)
    db.commit()
    return c, a, b, rows[0], reviewer


def test_a_reviewed_candidate_can_be_merged_with_actor_and_reason():
    db = TestingSessionLocal()
    try:
        _c, a, b, cand, reviewer = _reviewed_pair(db)
        cand.reviewed_by = reviewer.id
        db.flush()
        log = service.merge(
            db,
            candidate=cand,
            surviving_patient_id=a.id,
            actor_id=reviewer.id,
            reason="Same person; confirmed against passport at reception.",
        )
        db.commit()
        assert log.merged_patient_id == b.id
        assert log.merged_by == reviewer.id
        assert log.restore_payload["patient_id"] == b.id, "a merge must be reversible"
        assert db.query(Patient).filter(Patient.id == b.id).first().enrollment_status == "merged"
        assert cand.status == "merged"
    finally:
        db.close()


def test_a_merge_requires_a_reason():
    db = TestingSessionLocal()
    try:
        _c, a, _b, cand, reviewer = _reviewed_pair(db)
        cand.reviewed_by = reviewer.id
        db.flush()
        with pytest.raises(service.IdentityError):
            service.merge(
                db, candidate=cand, surviving_patient_id=a.id, actor_id=reviewer.id, reason="  "
            )
    finally:
        db.close()


def test_a_rejected_pair_cannot_later_be_merged():
    db = TestingSessionLocal()
    try:
        _c, a, _b, cand, reviewer = _reviewed_pair(db)
        service.reject(
            db, candidate=cand, actor_id=reviewer.id, reason="Twins; different national ids."
        )
        db.commit()
        with pytest.raises(service.IdentityError) as exc:
            service.merge(
                db,
                candidate=cand,
                surviving_patient_id=a.id,
                actor_id=reviewer.id,
                reason="changed my mind",
            )
        assert "rejected" in str(exc.value)
    finally:
        db.close()


def test_a_merge_cannot_be_applied_twice():
    db = TestingSessionLocal()
    try:
        _c, a, _b, cand, reviewer = _reviewed_pair(db)
        cand.reviewed_by = reviewer.id
        db.flush()
        service.merge(
            db,
            candidate=cand,
            surviving_patient_id=a.id,
            actor_id=reviewer.id,
            reason="same person",
        )
        db.commit()
        with pytest.raises(service.IdentityError):
            service.merge(
                db,
                candidate=cand,
                surviving_patient_id=a.id,
                actor_id=reviewer.id,
                reason="again",
            )
    finally:
        db.close()


def test_unmerge_restores_the_record_and_reopens_the_question():
    """An incorrect merge must be undoable without going to backups."""
    db = TestingSessionLocal()
    try:
        _c, a, b, cand, reviewer = _reviewed_pair(db)
        cand.reviewed_by = reviewer.id
        db.flush()
        log = service.merge(
            db,
            candidate=cand,
            surviving_patient_id=a.id,
            actor_id=reviewer.id,
            reason="same person",
        )
        db.commit()

        service.unmerge(
            db,
            merge_log=log,
            actor_id=reviewer.id,
            reason="Different people; the shared phone is the son's.",
        )
        db.commit()

        assert db.query(Patient).filter(Patient.id == b.id).first().enrollment_status == "active"
        assert log.unmerged_at is not None
        assert cand.status == "pending_review", (
            "after reversal the pair is unresolved again, not 'known different'"
        )
    finally:
        db.close()


def test_a_merge_can_only_be_reversed_once():
    db = TestingSessionLocal()
    try:
        _c, a, _b, cand, reviewer = _reviewed_pair(db)
        cand.reviewed_by = reviewer.id
        db.flush()
        log = service.merge(
            db, candidate=cand, surviving_patient_id=a.id, actor_id=reviewer.id, reason="same"
        )
        db.commit()
        service.unmerge(db, merge_log=log, actor_id=reviewer.id, reason="wrong")
        db.commit()
        with pytest.raises(service.IdentityError):
            service.unmerge(db, merge_log=log, actor_id=reviewer.id, reason="again")
    finally:
        db.close()


def test_the_surviving_patient_must_be_one_of_the_pair():
    db = TestingSessionLocal()
    try:
        c, _a, _b, cand, reviewer = _reviewed_pair(db)
        stranger = _patient(db, c, phone="+998909998877", name="Someone Else")
        cand.reviewed_by = reviewer.id
        db.commit()
        with pytest.raises(service.IdentityError):
            service.merge(
                db,
                candidate=cand,
                surviving_patient_id=stranger.id,
                actor_id=reviewer.id,
                reason="wrong survivor",
            )
    finally:
        db.close()


def test_rejections_are_kept_so_the_pair_is_not_re_suggested_forever():
    db = TestingSessionLocal()
    try:
        _c, _a, _b, cand, reviewer = _reviewed_pair(db)
        service.reject(db, candidate=cand, actor_id=reviewer.id, reason="different people")
        db.commit()
        assert service.review_queue(db) == [], "a decided pair must leave the queue"
        assert cand.decision_reason == "different people"
    finally:
        db.close()
