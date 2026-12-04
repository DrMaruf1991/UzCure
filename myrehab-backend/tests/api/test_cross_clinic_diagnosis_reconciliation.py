"""Two hospitals disagreeing about a diagnosis must reach the receiving doctor.

v7 §18: "The receiving doctor should see a coherent longitudinal Patient 360
while retaining source provenance and conflict visibility. **Never silently
overwrite one hospital's clinical fact with another hospital's conflicting
fact.**"

`get_cross_clinic_history` returned `diagnosis` -- the ORIGIN clinic's value,
alone. The grant it runs under carries `viewing_patient_id`: the caller's own
record for the same person. Nothing compared them, so a doctor reading Hospital
A's diagnosis had no way to know their own clinic's record said something else.
One hospital's fact silently stood in for both.

`reconcile()` existed to prevent exactly that and had no caller. This is the
caller.

WHY THE TWO VALUES MAY BE COMPARED AT ALL

§76 permits deterministic comparison "only when equivalence is established under
governed rules". Both values are the `diagnosis` field of one patient identity,
reached through an authorised grant that binds the two records together. That is
the rule -- not a guess that two free-text strings mean the same thing, which is
why both facts are tagged with the same internal code before reconciliation.
"""

from __future__ import annotations

import os
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from tests.fixture_schema import create_tables

os.environ.setdefault("SECRET_KEY", "test-only-secret-key-not-for-production-use!!")
os.environ.setdefault("DATABASE_URL", "sqlite:///./test_cc_recon.db")
os.environ.setdefault("ENVIRONMENT", "test")

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.models.cross_clinic_access import CrossClinicAccess
from app.models.exchange_governance import OrganizationTrust
from app.services.record_reconciliation import SourceFact, reconcile

ORIGIN = 1
VIEWING = 2
ORIGIN_PATIENT = 10
VIEWING_PATIENT = 11
BACKFILL_SCOPES = ["diagnoses", "rehab_plan", "outcomes"]


def _session():
    eng = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    create_tables(eng, CrossClinicAccess)
    create_tables(eng, OrganizationTrust)
    return sessionmaker(bind=eng, expire_on_commit=False)()


def _facts(origin_value: str | None, local_value: str | None) -> list[SourceFact]:
    """Exactly the shape the endpoint builds."""
    out = []
    for value, clinic in ((origin_value, ORIGIN), (local_value, VIEWING)):
        if value:
            out.append(
                SourceFact(
                    category="diagnoses",
                    source_organization=f"clinic:{clinic}",
                    value=value,
                    code="patient.diagnosis",
                    code_system="uzcure/internal",
                    display="diagnosis",
                )
            )
    return out


# --------------------------------------------------------------------------
# The disagreement survives and is visible
# --------------------------------------------------------------------------


def test_two_hospitals_disagreeing_on_diagnosis_is_reported_as_a_conflict():
    """The gap this closes: previously only the origin value was returned."""
    out = reconcile(_facts("Post-stroke hemiparesis", "Post-MI rehabilitation"))

    assert len(out) == 1, "one subject: this patient's diagnosis"
    entry = out[0]
    assert entry["is_conflict"] is True
    assert {v["value"] for v in entry["values"]} == {
        "Post-stroke hemiparesis",
        "Post-MI rehabilitation",
    }
    assert entry["source_organizations"] == [f"clinic:{ORIGIN}", f"clinic:{VIEWING}"]


def test_neither_hospitals_diagnosis_is_chosen_as_the_answer():
    """'Never silently overwrite' means no winner, not a better winner."""
    entry = reconcile(_facts("Post-stroke hemiparesis", "Post-MI rehabilitation"))[0]
    assert entry["resolved_value"] is None


def test_the_receiving_doctor_can_see_which_hospital_said_what():
    """Provenance retained -- a conflict nobody can attribute is unusable."""
    entry = reconcile(_facts("Post-stroke hemiparesis", "Post-MI rehabilitation"))[0]
    by_org = {v["source_organization"]: v["value"] for v in entry["values"]}
    assert by_org[f"clinic:{ORIGIN}"] == "Post-stroke hemiparesis"
    assert by_org[f"clinic:{VIEWING}"] == "Post-MI rehabilitation"


def test_agreement_collapses_and_is_not_reported_as_a_conflict():
    """Agreement must not be shown as disagreement, or the flag means nothing."""
    entry = reconcile(_facts("Post-MI rehabilitation", "Post-MI rehabilitation"))[0]
    assert entry["is_conflict"] is False
    assert entry["status"] == "agreed"
    assert entry["resolved_value"] == "Post-MI rehabilitation"


def test_formatting_differences_are_not_a_clinical_disagreement():
    """Case and spacing are presentation; flagging them would bury real conflicts."""
    entry = reconcile(_facts("Post-MI rehabilitation", "  post-mi   REHABILITATION "))[0]
    assert entry["is_conflict"] is False


def test_only_the_origin_clinic_has_a_diagnosis(pytestconfig=None):
    """The common case: the receiving clinic has not recorded one yet."""
    out = reconcile(_facts("Post-stroke hemiparesis", None))
    assert len(out) == 1
    assert out[0]["is_conflict"] is False
    assert out[0]["status"] == "single_source"
    assert out[0]["resolved_value"] == "Post-stroke hemiparesis"


def test_no_diagnosis_anywhere_reconciles_to_nothing():
    assert reconcile(_facts(None, None)) == []


# --------------------------------------------------------------------------
# The endpoint actually returns it
# --------------------------------------------------------------------------


def _trust(db):
    db.add(
        OrganizationTrust(
            disclosing_clinic_id=ORIGIN,
            receiving_clinic_id=VIEWING,
            status="active",
            permitted_scopes=list(BACKFILL_SCOPES),
            effective_from=datetime.now(timezone.utc) - timedelta(minutes=1),
        )
    )


def test_the_endpoint_exposes_the_reconciliation_fields():
    """Guards against the reconciliation being computed and then dropped.

    A value calculated but never returned is the same as not calculating it,
    and that failure is invisible from the service layer.
    """
    import pathlib

    src = (
        pathlib.Path(__file__).resolve().parents[2]
        / "app"
        / "api"
        / "endpoints"
        / "cross_clinic.py"
    ).read_text(encoding="utf-8")

    assert "diagnosis_reconciliation=diagnosis_entry" in src, "not returned"
    assert "diagnosis_conflict=diagnosis_conflict" in src, "conflict flag not returned"
    assert "reconcile(facts)" in src, "reconcile() is not called"
    assert "grant.viewing_patient_id" in src, "the caller's own record is never read"


def test_the_response_model_declares_both_fields():
    from app.api.endpoints.cross_clinic import CrossClinicHistoryResult

    fields = CrossClinicHistoryResult.model_fields
    assert "diagnosis_reconciliation" in fields
    assert "diagnosis_conflict" in fields
    # The original field must survive, or existing clients break.
    assert "diagnosis" in fields


def test_a_conflict_is_still_gated_by_trust_and_scope():
    """Reconciliation must not become a way around the disclosure gate."""
    db = _session()
    db.add(
        CrossClinicAccess(
            patient_user_id=100,
            origin_clinic_id=ORIGIN,
            origin_patient_id=ORIGIN_PATIENT,
            viewing_clinic_id=VIEWING,
            viewing_patient_id=VIEWING_PATIENT,
            revoked_at=None,
        )
    )
    db.commit()  # grant exists, but NO trust relationship

    from app.api.endpoints.cross_clinic import get_cross_clinic_history

    with pytest.raises(HTTPException) as ei:
        get_cross_clinic_history(
            origin_patient_id=ORIGIN_PATIENT,
            db=db,
            current_user=SimpleNamespace(id=7, role="doctor"),
            caller_clinic_id=VIEWING,
        )
    assert ei.value.status_code == 403
    assert "integration relationship" in str(ei.value.detail)


# --------------------------------------------------------------------------
# THE ENDPOINT ITSELF, with two conflicting records
# --------------------------------------------------------------------------
#
# The first version of this file tested reconcile() in isolation plus the
# endpoint's source text. Mutation testing showed that was hollow: forcing
# `diagnosis_conflict = False`, or `if False:` on the caller's-record lookup,
# left every test green -- the source-text assertions still matched because the
# strings were still present. These drive the endpoint and read what it returns.

import contextlib  # noqa: E402

from app.models.daily_log import DailyLog  # noqa: E402
from app.models.doctor_action import DoctorAction  # noqa: E402
from app.models.patient import Patient  # noqa: E402
from app.models.rehab_plan import RehabPlan  # noqa: E402
from app.models.rehab_progress import RehabProgress  # noqa: E402


def _endpoint_session():
    """The tables this endpoint's model graph actually touches.

    Explicit rather than Base.metadata.create_all: the full metadata contains
    Postgres ARRAY and JSONB columns on unrelated tables that SQLite cannot
    render. Patient eagerly loads enrollment events, so that table is required
    even though the endpoint never queries it directly.
    """
    from app.models.patient_enrollment_event import PatientEnrollmentEvent

    eng = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    create_tables(eng, (
        CrossClinicAccess.__table__,
        OrganizationTrust.__table__,
        Patient.__table__,
        PatientEnrollmentEvent.__table__,
        RehabPlan.__table__,
        DailyLog.__table__,
        RehabProgress.__table__,
        DoctorAction.__table__,
    ))
    return sessionmaker(bind=eng, expire_on_commit=False)()


def _call_endpoint(monkeypatch, *, origin_dx, local_dx):
    """Drive the real endpoint with two records for one person."""
    import app.api.endpoints.cross_clinic as cc

    db = _endpoint_session()
    db.add(Patient(id=ORIGIN_PATIENT, clinic_id=ORIGIN, diagnosis=origin_dx))
    db.add(Patient(id=VIEWING_PATIENT, clinic_id=VIEWING, diagnosis=local_dx))
    db.add(
        CrossClinicAccess(
            patient_user_id=100,
            origin_clinic_id=ORIGIN,
            origin_patient_id=ORIGIN_PATIENT,
            viewing_clinic_id=VIEWING,
            viewing_patient_id=VIEWING_PATIENT,
            revoked_at=None,
        )
    )
    _trust(db)
    db.commit()

    # The RLS bypass and the audit sink are separate concerns with their own
    # tests; substituting them keeps this test on the reconciliation path.
    @contextlib.contextmanager
    def _fake_origin_read(origin_clinic_id, audit_context=""):
        yield db

    monkeypatch.setattr(cc, "origin_clinic_read", _fake_origin_read)
    monkeypatch.setattr(cc, "_audit", lambda *a, **k: None)

    return cc.get_cross_clinic_history(
        origin_patient_id=ORIGIN_PATIENT,
        db=db,
        current_user=SimpleNamespace(id=7, role="doctor"),
        caller_clinic_id=VIEWING,
    )


def test_endpoint_reports_a_real_diagnosis_conflict(monkeypatch):
    """The mutation the earlier tests missed: the flag must actually be set."""
    res = _call_endpoint(
        monkeypatch, origin_dx="Post-stroke hemiparesis", local_dx="Post-MI rehabilitation"
    )
    assert res.diagnosis_conflict is True
    assert res.diagnosis_reconciliation is not None
    values = {v["value"] for v in res.diagnosis_reconciliation["values"]}
    assert values == {"Post-stroke hemiparesis", "Post-MI rehabilitation"}


def test_endpoint_does_not_pick_a_winner(monkeypatch):
    res = _call_endpoint(
        monkeypatch, origin_dx="Post-stroke hemiparesis", local_dx="Post-MI rehabilitation"
    )
    assert res.diagnosis_reconciliation["resolved_value"] is None
    # The origin value is still surfaced unchanged for existing callers...
    assert res.diagnosis == "Post-stroke hemiparesis"
    # ...but never as the settled answer.
    assert res.diagnosis_conflict is True


def test_endpoint_reads_the_callers_own_record(monkeypatch):
    """Catches the caller's-record lookup being disabled: without it there is
    only one source and no conflict can ever be reported."""
    res = _call_endpoint(
        monkeypatch, origin_dx="Post-stroke hemiparesis", local_dx="Post-MI rehabilitation"
    )
    orgs = set(res.diagnosis_reconciliation["source_organizations"])
    assert orgs == {f"clinic:{ORIGIN}", f"clinic:{VIEWING}"}


def test_endpoint_reports_agreement_as_agreement(monkeypatch):
    res = _call_endpoint(
        monkeypatch, origin_dx="Post-MI rehabilitation", local_dx="Post-MI rehabilitation"
    )
    assert res.diagnosis_conflict is False
    assert res.diagnosis_reconciliation["status"] == "agreed"


def test_endpoint_handles_the_caller_having_no_diagnosis(monkeypatch):
    res = _call_endpoint(monkeypatch, origin_dx="Post-stroke hemiparesis", local_dx=None)
    assert res.diagnosis_conflict is False
    assert res.diagnosis_reconciliation["status"] == "single_source"
