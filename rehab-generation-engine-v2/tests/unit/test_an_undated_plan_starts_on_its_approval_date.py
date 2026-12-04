"""PL-8: a plan approved without a doctor-set start date starts on the approval date.

start_date was NULL on 20/20 engine plans (R22): the author never sets `plan_metadata.start_date`
(the engine must not infer a start date from the case), and the writer copied that absence into
`rehab_plans.planned_start_date`. Decision (ledger/decisions.md, PL-8): the approval date is the
default, shown and editable; a doctor-set date always wins; the engine never invents one from the case.
These tests drive the real writer INSERT on SQLite and read `planned_start_date` back.
"""
from __future__ import annotations

from datetime import date, datetime, timezone

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker

from app.core.clinic_time import clinic_date_of
from app.features.plan_generation.infrastructure import plan_writer as pw


def _result(start_date=None) -> dict:
    metadata = {"patient_id": "42", "diagnosis_short": "", "total_duration_weeks": 6}
    if start_date is not None:
        metadata["start_date"] = start_date
    return {
        "plan_metadata": metadata,
        "phases": [{"phase_number": 1, "phase_name": "P1"}],
        "__meta": {"artifact": {"signed": True}, "model": "m"},
    }


class _Stop(Exception):
    pass


@pytest.fixture()
def writer(monkeypatch):
    engine = create_engine("sqlite://")
    with engine.begin() as conn:
        conn.execute(
            text(
                """CREATE TABLE rehab_plans (id INTEGER PRIMARY KEY AUTOINCREMENT, version_number REAL,
                is_current_version BOOLEAN, is_approved BOOLEAN, approved_at TIMESTAMP, approved_by_id INTEGER,
                patient_id INTEGER, doctor_id INTEGER, diagnosis TEXT, diagnosis_hash TEXT, plan_text TEXT,
                duration_weeks INTEGER, duration_days INTEGER, total_phases INTEGER, current_phase_number INTEGER,
                status TEXT, clinic_id INTEGER, output_language TEXT, ai_provider TEXT, ai_raw_response TEXT,
                engine_version TEXT, planned_start_date DATE, created_at TIMESTAMP, updated_at TIMESTAMP,
                activated_at TIMESTAMP)"""
            )
        )
    db = sessionmaker(bind=engine)()
    monkeypatch.setattr(pw, "get_encryptor", lambda: type("E", (), {"encrypt": lambda self, v: v})())
    monkeypatch.setattr(pw, "blind_index_field", lambda value, context: "bidx")
    monkeypatch.setattr(pw, "verified_pipeline_signature", lambda _r: None)
    instance = pw.SqlPlanWriter.__new__(pw.SqlPlanWriter)
    instance._db = db
    monkeypatch.setattr(instance, "_resolve_patient_id", lambda **_: 7, raising=False)
    monkeypatch.setattr(instance, "_resolve_output_language", lambda **_: "uz", raising=False)
    monkeypatch.setattr(instance, "_next_version", lambda *_: 1.0, raising=False)
    media_scopes = []

    def prepare_media(_result, *, job_id, doctor_id, clinic_id):
        media_scopes.append((job_id, doctor_id, clinic_id))

    monkeypatch.setattr(instance, "_prepare_media_authority", prepare_media, raising=False)
    real_execute = db.execute
    stored: dict = {}

    def execute(statement, params=None, *a, **k):
        sql = str(statement)
        if "pg_advisory_xact_lock" in sql:
            return None
        if "INSERT INTO rehab_plans" in sql:
            real_execute(statement, params, *a, **k)
            row = real_execute(text("SELECT planned_start_date, approved_at FROM rehab_plans")).one()
            stored.update(planned=row[0], approved_at=row[1])
            raise _Stop()
        return real_execute(statement, params, *a, **k)

    monkeypatch.setattr(db, "execute", execute)

    def write(result: dict) -> dict:
        stored.clear()
        media_scopes.clear()
        with pytest.raises(_Stop):
            instance._write_sync(job_id="j", doctor_id=1, clinic_id=1, result_json=result, approved_by_id=1)
        assert media_scopes == [("j", 1, 1)]
        return dict(stored)

    yield write
    db.close()


def _as_date(value) -> date:
    return value if isinstance(value, date) and not isinstance(value, datetime) else date.fromisoformat(str(value)[:10])


def test_an_undated_plan_starts_on_the_clinic_date_of_its_approval(writer):
    before = clinic_date_of(datetime.now(timezone.utc))
    stored = writer(_result())
    after = clinic_date_of(datetime.now(timezone.utc))
    assert stored["planned"] is not None, "an approved plan without a doctor-set date has no start date"
    assert before <= _as_date(stored["planned"]) <= after


def test_a_blank_start_date_is_the_same_as_none(writer):
    stored = writer(_result(start_date=""))
    assert stored["planned"] is not None


def test_the_doctor_set_date_always_wins(writer):
    stored = writer(_result(start_date="2031-05-17"))
    assert _as_date(stored["planned"]) == date(2031, 5, 17)
