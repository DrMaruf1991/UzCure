"""A patient's erasure reaches every usage row carrying their patient_id, whatever
its clinic_id (P2-T10 review, Important 1). The request's clinic policy (v1132)
hides a clinic_id NULL row, so the delete is a system write."""

from __future__ import annotations

import contextlib
import inspect
import logging
from types import SimpleNamespace

from sqlalchemy import create_engine, text
from sqlalchemy.exc import TimeoutError as PoolTimeout
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.db import rls_session
from app.models.llm_usage_log import LLMUsageLog
from app.models.patient import Patient
from app.models.user import User
from app.schemas.responses import GdprDeletionResponse
from tests.fixture_schema import create_tables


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
    """The patient's request session: every per-table delete succeeds."""

    def __init__(self):
        patient = SimpleNamespace(
            id=5, diagnosis="dx", user=SimpleNamespace(full_name="P", phone="1")
        )
        self._rows = {Patient: patient, User: SimpleNamespace(id=31, is_active=True)}

    def query(self, model):
        return _Query(self._rows.get(model))

    def begin_nested(self):
        return contextlib.nullcontext()

    def execute(self, *_):
        return SimpleNamespace(rowcount=0)

    def commit(self):
        pass


def _erase(monkeypatch, usage_step):
    from app.api.endpoints import gdpr

    monkeypatch.setattr(gdpr, "_erase_usage_rows", usage_step)
    monkeypatch.setattr(gdpr, "_erase_permission_rows", lambda *args: {})
    # Every per-table step succeeds (they are exercised on the real schema in
    # tests/migrations/test_erasure_real_schema.py).
    monkeypatch.setattr(gdpr, "_erase_patient_rows", lambda pid, uid: ({}, []))
    answer = gdpr.request_data_deletion(
        db=_RequestSession(), current_user=SimpleNamespace(id=31), clinic_id=1
    )
    return GdprDeletionResponse(**answer)


def test_a_failed_usage_erasure_is_reported_not_claimed_complete(monkeypatch, caplog):
    """The system session is a second pool connection. When the pool is
    exhausted its checkout times out, and the usage rows remain."""

    def _pool_exhausted(patient_id):
        raise PoolTimeout("QueuePool limit of size 5 overflow 10 reached (patient 5)")

    caplog.set_level(logging.WARNING, logger="app.api.endpoints.gdpr")
    answer = _erase(monkeypatch, _pool_exhausted)
    assert answer.status != "completed"
    assert answer.incomplete_steps == ["llm_usage_logs"]
    assert "llm_usage_logs" in answer.message
    assert "TimeoutError" in caplog.text and "QueuePool" not in caplog.text


def test_an_erasure_whose_every_step_ran_is_complete(monkeypatch):
    answer = _erase(monkeypatch, lambda patient_id: 2)
    assert answer.status == "completed" and answer.incomplete_steps == []


def test_the_usage_erasure_runs_outside_the_requests_tenant(monkeypatch):
    from app.api.endpoints import gdpr
    from app.db import database

    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    create_tables(engine, LLMUsageLog)
    with engine.begin() as c:
        c.execute(
            text(
                "INSERT INTO llm_usage_logs (provider, model, patient_id, clinic_id) VALUES "
                "('openai', 'm', 5, NULL), ('openai', 'm', 5, 3), ('openai', 'm', 6, NULL)"
            )
        )
    factory = sessionmaker(bind=engine)
    seen: list[tuple] = []

    def _session():
        seen.append((rls_session.get_current_clinic(), rls_session.get_web_scope()))
        return factory()

    monkeypatch.setattr(database, "SessionLocal", _session)
    clinic_token = rls_session.set_current_clinic(3)
    scope_token = rls_session.set_web_scope(True)
    try:
        assert gdpr._erase_usage_rows(5) == 2
        assert seen == [(None, False)], "a system session: no clinic, not web-scoped"
        assert rls_session.get_current_clinic() == 3, "the request's own tenant must survive"
        assert rls_session.get_web_scope() is True
    finally:
        rls_session.reset_web_scope(scope_token)
        rls_session.reset_current_clinic(clinic_token)
    with engine.connect() as c:
        assert c.execute(text("SELECT patient_id FROM llm_usage_logs")).scalars().all() == [6]
    # The erasure goes through it, never through the request's own session.
    source = inspect.getsource(gdpr.request_data_deletion)
    assert "_erase_usage_rows(pid)" in source and "FROM llm_usage_logs" not in source
