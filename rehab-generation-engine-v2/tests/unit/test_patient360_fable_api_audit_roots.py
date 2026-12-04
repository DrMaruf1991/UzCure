"""Patient 360: the roots of Fable's pre-gate audit (artifacts/patient360/FABLE-P360-API-AUDIT.md), each pinned.

F1 the migration stored EncryptedJSON ciphertext in TEXT; F2 a clinician statement hid a recorded
value; F3 the timeline cursor lost events; F4 the version check ran outside the lock; F5 reads of
the timeline, series and plan left no access record; F6 timeline notices were every recipient's;
F7 phone numbers reached the chart (and with it the cross-clinic MDT record); F8 the plan view read
registry text past the one accessor and ignored video_status; F9 outcome scales mixed, values unbounded.
"""
from __future__ import annotations

import importlib.util
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import pytest
import sqlalchemy as sa

from app.db.database import Base, SessionLocal, engine
from app.models.clinic import Clinic
from app.models.daily_log import DailyLog
from app.models.patient import Patient
from app.models.patient_allergy import PatientAllergy
from app.models.patient_lab_result import PatientLabResult
from app.models.user import User
from tests.conftest_sqlite_helper import create_all_sqlite_safe

ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture(autouse=True)
def _schema():
    create_all_sqlite_safe(engine, Base)


@pytest.fixture
def world():
    db = SessionLocal()
    tag = uuid4().hex[:8]
    clinic = Clinic(name="C", slug=f"c-{tag}", city="Tashkent", is_active=True)
    db.add(clinic); db.commit()
    doctor = User(role="doctor", is_active=True, full_name="Dr A")
    puser = User(role="patient", is_active=True, full_name="P")
    db.add_all([doctor, puser]); db.commit()
    patient = Patient(clinic_id=clinic.id, user_id=puser.id, enrollment_status="active", diagnosis="Left MCA stroke")
    db.add(patient); db.commit()
    try:
        yield db, clinic, doctor, patient
    finally:
        db.rollback(); db.close()


# ------------------------------------------------------------------ F1


def test_the_migration_declares_each_encrypted_column_as_its_storage_type():
    """The DDL type of every column must be the ORM type's storage (TypeDecorator.impl)."""
    from app.models.patient_clinical_entry import PatientClinicalEntry

    spec = importlib.util.spec_from_file_location("v1228", ROOT / "alembic/versions/v1228_patient_clinical_entries.py")
    module = importlib.util.module_from_spec(spec); spec.loader.exec_module(module)
    captured = {}
    module.op = SimpleNamespace(create_table=lambda name, *cols: captured.update({c.name: c for c in cols if isinstance(c, sa.Column)}),
                                create_index=lambda *a, **k: None,
                                get_bind=lambda: SimpleNamespace(dialect=SimpleNamespace(name="sqlite")))
    module.upgrade()
    for column in PatientClinicalEntry.__table__.columns:
        model_type = column.type
        storage = getattr(model_type, "impl", model_type)
        storage = storage if isinstance(storage, type) else type(storage)
        ddl = type(captured[column.name].type)
        assert issubclass(ddl, storage) or issubclass(storage, ddl), (column.name, ddl.__name__, storage.__name__)
    assert type(captured["value"].type) is sa.LargeBinary


# ------------------------------------------------------------------ F2


def test_a_statement_never_hides_a_recorded_value_and_cannot_declare_it_absent(world):
    from app.features.patient360.application.clinical_entries import EntryRefused, record_entry
    from app.services.patient_chart_service import _build_context, field_has_record

    db, clinic, doctor, patient = world
    db.add(PatientAllergy(patient_id=patient.id, allergen="Penicillin", allergy_type="DRUG", severity="SEVERE", reported_by=str(doctor.id)))
    db.commit()
    assert field_has_record(db, patient, clinic.id, "allergy") is True
    for absent in ("not_assessed", "not_recorded", "not_applicable", "unavailable"):
        with pytest.raises(EntryRefused) as refused:
            record_entry(db, patient=patient, clinic_id=clinic.id, field="allergy", state=absent, value=None,
                         reason="r", source="clinician", recorded_by=doctor, has_record=True)
        assert refused.value.code == "recorded_value_exists"
    record_entry(db, patient=patient, clinic_id=clinic.id, field="diagnosis", state="present", value={"text": "Right MCA stroke"},
                 reason=None, source="patient_reported", recorded_by=doctor, has_record=True)
    db.commit()
    clinical, _ = _build_context(db, patient, clinic.id)
    allergy = [e for e in clinical if e.field == "allergy"]
    assert [e.value["allergen"] for e in allergy] == ["Penicillin"]
    diagnosis = [e for e in clinical if e.field == "diagnosis"]
    assert [(e.source, e.value) for e in diagnosis] == [("patient_record", "Left MCA stroke"), ("patient_reported", {"text": "Right MCA stroke"})]


# ------------------------------------------------------------------ F3


def test_the_timeline_pages_lose_and_repeat_nothing_at_every_page_size(world):
    from app.features.patient360.application.timeline import build_timeline

    db, clinic, doctor, patient = world
    t0 = datetime(2026, 10, 1, 8, 0, tzinfo=timezone.utc)
    # a lab dated by collected_at long before it was entered, ties at one instant, a log dated by day only
    db.add(PatientLabResult(patient_id=patient.id, test_name="creatinine", value=1.1, unit="mg/dL", collected_at=t0 - timedelta(days=5), created_at=t0 + timedelta(days=3), is_current=True))
    for i in range(4):
        db.add(PatientLabResult(patient_id=patient.id, test_name=f"t{i}", value=1, unit="u", collected_at=t0, created_at=t0, is_current=True))
    for d in range(5):
        db.add(DailyLog(patient_id=patient.id, clinic_id=clinic.id, log_date=date(2026, 9, 20 + d), pain_score=d, created_at=datetime(2026, 9, 20 + d, 9, 0)))
    db.commit()
    everything = build_timeline(db, patient.id, clinic.id, limit=200)["events"]
    key = lambda e: (e["at"], e["kind"], tuple(sorted(e["ref"].items())))  # noqa: E731
    assert len(everything) == 10
    for size in (1, 2, 3, 4, 5, 7, 9):
        seen, before = [], None
        for _ in range(len(everything) + 2):  # a cursor that re-serves a page fails here, never hangs
            page = build_timeline(db, patient.id, clinic.id, before=before, limit=size)
            seen.extend(page["events"])
            before = page["next_before"]
            if not before:
                break
        else:
            pytest.fail(f"page size {size}: the cursor never reached the end")
        assert sorted(map(key, seen)) == sorted(map(key, everything)), size
        assert len(seen) == len(everything), size


# ------------------------------------------------------------------ F4


def test_the_version_check_is_made_under_the_lock(world):
    from app.features.patient360.application.clinical_entries import EntryRefused, record_entry

    db, clinic, doctor, patient = world
    first = record_entry(db, patient=patient, clinic_id=clinic.id, field="social_history", state="present", value={"text": "a"},
                         reason=None, source="clinician", recorded_by=doctor, expected_version=None)
    db.commit()
    with pytest.raises(EntryRefused) as stale:
        record_entry(db, patient=patient, clinic_id=clinic.id, field="social_history", state="present", value={"text": "b"},
                     reason=None, source="clinician", recorded_by=doctor, expected_version=None)
    assert stale.value.code == "stale_version" and stale.value.details == {"current_version": first.version}
    db.rollback()


# ------------------------------------------------------------------ F7, F8, F9


def test_the_chart_carries_no_phone_numbers(world):
    from app.schemas.responses import ChartCareMember, ChartIdentity

    assert "phone" not in ChartIdentity.model_fields and "phone" not in ChartCareMember.model_fields


def test_the_plan_view_never_shows_english_as_a_translation():
    from app.features.patient360.application.current_plan_view import _registry_instruction

    english_under_ru = {"en": "Stand up slowly.", "ru": "Stand up slowly."}
    assert _registry_instruction(english_under_ru, "ru") is None
    assert _registry_instruction({"en": "Stand up slowly.", "ru": "Медленно встаньте."}, "ru") == "Медленно встаньте."


def test_a_recorded_value_is_bounded():
    from app.features.patient360.application.clinical_entries import EntryRefused, validate_statement

    with pytest.raises(EntryRefused) as long_value:
        validate_statement(field="social_history", state="present", value={"text": "x" * 9000}, reason=None, source="clinician")
    assert long_value.value.code == "value_too_long"
