"""OM-86 / E5-13 (visibility): the engine's plan_visibility_rules row states every display switch.

The approve write inserts plan_visibility_rules with raw SQL and names six columns. The real schema
added show_today, show_rest_days, phase_unlock_mode, require_doctor_approval, auto_lock_on_red_flag
and is_locked by `ALTER TABLE ... ADD COLUMN` with no server default (v817), and the model's
defaults are Python-side (ORM inserts only), so every engine-written row stored NULL in all six:
a NULL show_rest_days reads as false and hides rest days. This drives the real writer against a
table with the live column definitions (no server defaults) and reads the row back.
"""
from __future__ import annotations

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker

from app.features.plan_generation.infrastructure import plan_writer as pw
from app.models.plan_visibility import PlanVisibilityRule

SWITCHES = (
    "show_today",
    "show_rest_days",
    "phase_unlock_mode",
    "require_doctor_approval",
    "auto_lock_on_red_flag",
    "is_locked",
)
MESSAGES = ("locked_phase_message", "future_content_message", "rest_day_message")


@pytest.fixture()
def stored_rule(monkeypatch):
    engine = create_engine("sqlite://")
    with engine.begin() as conn:
        conn.execute(text(
            """CREATE TABLE rehab_plans (id INTEGER PRIMARY KEY AUTOINCREMENT, version_number REAL,
            is_current_version BOOLEAN, is_approved BOOLEAN, approved_at TIMESTAMP, approved_by_id INTEGER,
            patient_id INTEGER, doctor_id INTEGER, diagnosis TEXT, diagnosis_hash TEXT, plan_text TEXT,
            duration_weeks INTEGER, duration_days INTEGER, total_phases INTEGER, current_phase_number INTEGER,
            status TEXT, clinic_id INTEGER, output_language TEXT, ai_provider TEXT, ai_raw_response TEXT,
            engine_version TEXT, planned_start_date DATE, created_at TIMESTAMP, updated_at TIMESTAMP,
            activated_at TIMESTAMP)"""
        ))
        # v101 + v817: the switch columns were added without server defaults.
        conn.execute(text(
            """CREATE TABLE plan_visibility_rules (id INTEGER PRIMARY KEY AUTOINCREMENT,
            plan_id INTEGER NOT NULL, patient_id INTEGER, max_visible_phase INTEGER DEFAULT 1,
            unlock_mode VARCHAR(20) DEFAULT 'manual', auto_progress_enabled BOOLEAN DEFAULT 0,
            updated_by INTEGER, clinic_id INTEGER, created_at TIMESTAMP, updated_at TIMESTAMP,
            preview_days INTEGER NOT NULL DEFAULT 7, show_today BOOLEAN, show_rest_days BOOLEAN,
            current_unlocked_phase INTEGER, phase_unlock_mode VARCHAR(30), min_adherence_to_unlock INTEGER,
            min_days_in_phase INTEGER, require_doctor_approval BOOLEAN, auto_lock_on_red_flag BOOLEAN,
            is_locked BOOLEAN, lock_reason VARCHAR(300), locked_at TIMESTAMP, locked_by INTEGER,
            locked_phase_message VARCHAR(500), future_content_message VARCHAR(500),
            rest_day_message VARCHAR(300))"""
        ))
    db = sessionmaker(bind=engine)()
    monkeypatch.setattr(pw, "get_encryptor", lambda: type("E", (), {"encrypt": lambda self, v: v})())
    monkeypatch.setattr(pw, "blind_index_field", lambda value, context: "bidx")
    monkeypatch.setattr(pw, "verified_pipeline_signature", lambda _r: None)
    writer = pw.SqlPlanWriter.__new__(pw.SqlPlanWriter)
    writer._db = db
    writer._commit_on_write = False
    monkeypatch.setattr(writer, "_resolve_patient_id", lambda **_: 7, raising=False)
    monkeypatch.setattr(writer, "_resolve_output_language", lambda **_: "ru", raising=False)
    monkeypatch.setattr(writer, "_next_version", lambda *_: 1.0, raising=False)
    media_scopes = []

    def prepare_media(_result, *, job_id, doctor_id, clinic_id):
        media_scopes.append((job_id, doctor_id, clinic_id))

    monkeypatch.setattr(writer, "_prepare_media_authority", prepare_media, raising=False)
    real_execute = db.execute

    def execute(statement, params=None, *a, **k):
        if "pg_advisory_xact_lock" in str(statement):
            return None
        return real_execute(statement, params, *a, **k)

    monkeypatch.setattr(db, "execute", execute)
    writer._write_sync(
        job_id="j", doctor_id=1, clinic_id=1, approved_by_id=1,
        result_json={"plan_metadata": {"diagnosis_short": "", "total_duration_weeks": 4}, "phases": []},
    )
    assert media_scopes == [("j", 1, 1)]
    row = real_execute(text("SELECT * FROM plan_visibility_rules")).mappings().one()
    yield dict(row)
    db.close()


def test_every_display_switch_is_stated(stored_rule):
    assert {key: stored_rule[key] for key in SWITCHES if stored_rule[key] is None} == {}


def test_the_switches_carry_the_models_declared_defaults(stored_rule):
    for key in SWITCHES:
        expected = PlanVisibilityRule.__table__.c[key].default.arg
        assert stored_rule[key] == expected, key
    assert bool(stored_rule["show_rest_days"]) is True


def test_no_english_patient_message_is_written(stored_rule):
    # The model's message defaults are English literals; the patient reads ru/uz/uz-Cyrl too.
    assert {key: stored_rule[key] for key in MESSAGES} == dict.fromkeys(MESSAGES)
