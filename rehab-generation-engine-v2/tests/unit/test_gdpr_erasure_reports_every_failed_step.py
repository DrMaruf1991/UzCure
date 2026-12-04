"""An erasure step that fails is reported, never swallowed (E4-3).

Before: four erasure DELETEs failed on every erasure (`uuid = integer` on
doctor_signoffs and plan_expiration, a missing column on mdt_meetings/mdt_notes),
the patient-table failures were logged at DEBUG, and the endpoint still answered
"completed" with `incomplete_steps: []`. Each step is now one named statement
whose failure lands in `incomplete_steps`.
"""

from __future__ import annotations

import contextlib
from types import SimpleNamespace

from sqlalchemy.exc import ProgrammingError

from app.models.patient import Patient
from app.models.user import User
from app.schemas.responses import GdprDeletionResponse


class _Query:
    def __init__(self, row):
        self._row = row

    def options(self, *_):
        return self

    def filter(self, *_):
        return self

    def first(self):
        return self._row

    def all(self):
        return []


class _RequestSession:
    def __init__(self):
        patient = SimpleNamespace(id=5, diagnosis="dx", user=SimpleNamespace(full_name="P", phone="1"))
        self._rows = {Patient: patient, User: SimpleNamespace(id=31, is_active=True)}

    def query(self, model):
        return _Query(self._rows.get(model))

    def commit(self):
        pass


class _SystemSession:
    """Every statement succeeds except those naming `broken`."""

    def __init__(self, broken: str):
        self.broken = broken
        self.statements: list[str] = []
        self.committed = False

    def __enter__(self):
        return self

    def __exit__(self, *_):
        return False

    def begin_nested(self):
        return contextlib.nullcontext()

    def execute(self, query, params=None):
        sql = str(query)
        self.statements.append(sql)
        if self.broken in sql:
            raise ProgrammingError(sql, params, Exception("column does not exist"))
        return SimpleNamespace(rowcount=1)

    def commit(self):
        self.committed = True


def _erase(monkeypatch, broken: str, *, permission_failure=False):
    from app.api.endpoints import gdpr
    from app.db import database

    system = _SystemSession(broken)
    monkeypatch.setattr(database, "SessionLocal", lambda: system)
    # This fixture models named DELETE statements, not PostgreSQL ownership,
    # RLS, advisory locks or permission-history triggers. Exercise the separate
    # permission service's endpoint contract explicitly; real database erasure
    # is covered by tests/migrations/test_permission_patient_erasure.py.
    permission_calls = []

    def erase_permissions(patient_id, user_id, clinic_id):
        permission_calls.append((patient_id, user_id, clinic_id))
        if permission_failure:
            raise RuntimeError("synthetic permission service failure")
        return {"source_permission_usage": 3}

    monkeypatch.setattr(gdpr, "_erase_permission_rows", erase_permissions)
    answer = gdpr.request_data_deletion(
        db=_RequestSession(), current_user=SimpleNamespace(id=31), clinic_id=1
    )
    assert permission_calls == [(5, 31, 1)]
    return GdprDeletionResponse(**answer), system


def test_a_failed_patient_table_step_makes_the_erasure_incomplete(monkeypatch):
    answer, system = _erase(monkeypatch, "DELETE FROM mdt_notes")
    assert answer.status == "incomplete"
    assert answer.incomplete_steps == ["mdt_notes"]
    assert "mdt_notes" in answer.message
    # The steps after the failure still ran, and the rest was committed.
    assert any("DELETE FROM rehab_plans" in s for s in system.statements)
    assert system.committed


def test_a_failed_ledger_pseudonymisation_is_reported(monkeypatch):
    answer, _ = _erase(monkeypatch, "UPDATE evidence_ledger")
    assert answer.status == "incomplete" and answer.incomplete_steps == ["evidence_ledger"]


def test_every_step_succeeding_is_complete(monkeypatch):
    answer, system = _erase(monkeypatch, "no statement contains this")
    assert answer.status == "completed" and answer.incomplete_steps == []
    joined = "\n".join(system.statements)
    # The generation's records are reached: events by cascade; call rows keep their
    # accounting and lose their payload (v1220 trigger, ROOT-LEDGER S6).
    assert "DELETE FROM plan_generation_jobs WHERE patient_id" in joined
    # Ledger-keyed tables are joined through the ledger UUID, never rehab_plans.id.
    for table in ("doctor_signoffs", "plan_expiration", "plan_item_evidence"):
        stmt = next(s for s in system.statements if table in s.split("WHERE")[0])
        assert "evidence_ledger" in stmt, stmt
    # The doctor's notifications about the patient are deleted too.
    assert "DELETE FROM notifications WHERE patient_id = :pid OR user_id = :uid" in joined


def test_a_failed_permission_service_is_reported_and_other_steps_continue(monkeypatch):
    answer, system = _erase(
        monkeypatch, "no statement contains this", permission_failure=True
    )
    assert answer.status == "incomplete"
    assert answer.incomplete_steps == ["source_permissions"]
    assert "source_permissions" in answer.message
    assert any("DELETE FROM rehab_plans" in stmt for stmt in system.statements)
    assert system.committed
