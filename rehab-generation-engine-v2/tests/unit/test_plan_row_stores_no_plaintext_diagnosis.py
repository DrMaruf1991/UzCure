"""E5-1 (diagnosis) / W6-e: the approved plan row keeps the diagnosis only in its encrypted column.

`rehab_plans.diagnosis` is EncryptedText with a blind index. The writer also copied the same diagnosis in
plaintext into two unencrypted columns of the same row: `plan_text` ("<diagnosis> — N phases ...") and
`ai_raw_response.plan_metadata.diagnosis_short`. Decision (ledger/decisions.md, E5-1 diagnosis, W6-e):
encrypt the diagnosis copies. The writer now stores no plaintext copy: plan_text states the plan's span in
the plan's language and the JSON copy is blanked; the encrypted column is the one diagnosis of the row.
These tests drive the real writer INSERT on SQLite and read the stored columns back.
"""
from __future__ import annotations

import json

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker

from app.features.plan_generation.infrastructure import plan_writer as pw
from app.features.plan_generation.jobs.recovery import _canonical

DIAGNOSIS = "Synthetic diagnosis marker ZQX-4417 after fixation"


def _result(diagnosis: str = DIAGNOSIS) -> dict:
    return {
        "plan_metadata": {
            "patient_id": "42",
            "patient_name": "",
            "diagnosis_short": diagnosis,
            "total_duration_weeks": 6,
        },
        "phases": [{"phase_number": 1, "phase_name": "P1"}, {"phase_number": 2, "phase_name": "P2"}],
        "__meta": {"artifact": {"signed": True}, "model": "m"},
    }


def test_plan_text_holds_no_diagnosis_in_any_language():
    for language in ("en", "ru", "uz", "uz-cyrl"):
        assert DIAGNOSIS not in pw._short_plan_text(_result(), language), language


def test_the_plan_row_json_copy_has_no_diagnosis_and_the_job_result_is_untouched():
    result = _result()
    row = pw._without_artifact(result)
    assert DIAGNOSIS not in json.dumps(row, ensure_ascii=False)
    assert row["plan_metadata"]["diagnosis_short"] == ""
    assert result["plan_metadata"]["diagnosis_short"] == DIAGNOSIS


def test_recovery_matches_a_row_written_before_the_change():
    old_row = {k: v for k, v in _result().items() if k != "__meta"} | {"__meta": {"model": "m"}}
    assert _canonical(old_row) == _canonical(_result())


class _Encryptor:
    def encrypt(self, value: str) -> str:
        return "enc::" + value[::-1]


@pytest.fixture()
def db(monkeypatch):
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
    session = sessionmaker(bind=engine)()
    monkeypatch.setattr(pw, "get_encryptor", lambda: _Encryptor())
    monkeypatch.setattr(pw, "blind_index_field", lambda value, context: "bidx")
    yield session
    session.close()


def test_the_real_insert_stores_the_diagnosis_only_encrypted(db, monkeypatch):
    writer = pw.SqlPlanWriter.__new__(pw.SqlPlanWriter)
    writer._db = db
    monkeypatch.setattr(writer, "_resolve_patient_id", lambda **_: 7, raising=False)
    monkeypatch.setattr(writer, "_resolve_output_language", lambda **_: "ru", raising=False)
    monkeypatch.setattr(writer, "_next_version", lambda *_: 1.0, raising=False)
    monkeypatch.setattr(pw, "verified_pipeline_signature", lambda _r: None)
    media_scopes = []

    def prepare_media(_result, *, job_id, doctor_id, clinic_id):
        media_scopes.append((job_id, doctor_id, clinic_id))

    monkeypatch.setattr(writer, "_prepare_media_authority", prepare_media, raising=False)

    real_execute = db.execute
    stored: dict = {}

    def execute(statement, params=None, *a, **k):
        sql = str(statement)
        if "pg_advisory_xact_lock" in sql:
            return None
        if "INSERT INTO rehab_plans" in sql:
            result = real_execute(statement, params, *a, **k)
            row = result.first()
            stored.update(real_execute(text("SELECT diagnosis, plan_text, ai_raw_response FROM rehab_plans")).one()._mapping)
            raise _Stop(row)
        return real_execute(statement, params, *a, **k)

    monkeypatch.setattr(db, "execute", execute)
    with pytest.raises(_Stop):
        writer._write_sync(job_id="j", doctor_id=1, clinic_id=1, result_json=_result(), approved_by_id=1)
    assert media_scopes == [("j", 1, 1)]
    assert stored["diagnosis"] == "enc::" + DIAGNOSIS[::-1]
    plaintext_columns = (stored["plan_text"] or "") + (stored["ai_raw_response"] or "")
    assert DIAGNOSIS not in plaintext_columns
    assert "ZQX-4417" not in plaintext_columns
    assert stored["plan_text"] == "фаз: 2; недель: 6"


class _Stop(Exception):
    pass
