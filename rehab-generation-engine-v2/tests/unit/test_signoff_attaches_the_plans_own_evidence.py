"""OM-27 / C7-4 (half): the delivery sign-off attaches the evidence-ledger row of the plan's own
generation, never the patient's newest one.

`_resolve_ledger_plan_id` took the newest evidence_ledger row of the patient generated before the
plan's creation + 30 min: wrong in 16/20 replayed deliveries (a later or parallel generation's
evidence). The plan row stores its job result, whose `__meta.evidence_ledger_id` names the row.
Real SQL on SQLite tables.
"""
import uuid

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker

from app.features.plan_generation.infrastructure.plan_writer import SqlPlanWriter

OWN, NEWER, OTHER_PATIENT = (str(uuid.uuid4()) for _ in range(3))


@pytest.fixture()
def writer():
    engine = create_engine("sqlite://")
    with engine.begin() as conn:
        conn.execute(text("CREATE TABLE evidence_ledger (plan_id TEXT PRIMARY KEY, patient_id INTEGER, generated_at TIMESTAMP, guideline_pack_ids TEXT)"))
        conn.execute(text("CREATE TABLE rehab_plans (id INTEGER PRIMARY KEY, created_at TIMESTAMP)"))
        conn.execute(text("INSERT INTO rehab_plans VALUES (1, '2026-10-01 10:00:00')"))
        conn.execute(text("INSERT INTO evidence_ledger VALUES (:p, 7, '2026-10-01 09:50:00', '[]')"), {"p": OWN})
        conn.execute(text("INSERT INTO evidence_ledger VALUES (:p, 7, '2026-10-01 10:20:00', '[]')"), {"p": NEWER})
        conn.execute(text("INSERT INTO evidence_ledger VALUES (:p, 8, '2026-10-01 09:55:00', '[]')"), {"p": OTHER_PATIENT})
    w = SqlPlanWriter.__new__(SqlPlanWriter)
    w._db = sessionmaker(bind=engine)()
    return w


def test_the_plans_own_ledger_row_is_attached(writer):
    raw = {"__meta": {"evidence_ledger_id": OWN}}
    assert str(writer._resolve_ledger_plan_id(plan_id=1, patient_id=7, ai_raw=raw)) == OWN


def test_a_plan_naming_no_ledger_row_signs_off_nothing(writer):
    assert writer._resolve_ledger_plan_id(plan_id=1, patient_id=7, ai_raw={"__meta": {}}) is None


def test_another_patients_ledger_row_is_never_attached(writer):
    raw = {"__meta": {"evidence_ledger_id": OTHER_PATIENT}}
    assert writer._resolve_ledger_plan_id(plan_id=1, patient_id=7, ai_raw=raw) is None
