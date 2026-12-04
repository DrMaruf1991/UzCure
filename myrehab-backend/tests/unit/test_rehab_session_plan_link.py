import inspect
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from pydantic import ValidationError

from app.api.endpoints.gdpr import request_data_deletion
from app.api.endpoints.rehab_sessions import SessionOut, StartSessionRequest, start_session
from app.models.patient import Patient
from app.models.rehab_plan import RehabPlan
from app.models.rehab_session import RehabSession


class _Query:
    def __init__(self, db, model):
        self.db = db
        self.model = model

    def filter(self, *criteria):
        return self

    def order_by(self, *criteria):
        return self

    def first(self):
        if self.model is Patient:
            return self.db.patient
        if self.model is RehabSession:
            return None
        if self.model is RehabPlan:
            return self.db.plan
        raise AssertionError(f"unexpected query model: {self.model}")


class _Db:
    def __init__(self, *, plan):
        self.patient = SimpleNamespace(id=5, user_id=41, clinic_id=7)
        self.plan = plan
        self.added = None

    def query(self, model):
        return _Query(self, model)

    def add(self, row):
        self.added = row

    def commit(self):
        return None

    def rollback(self):
        return None

    def refresh(self, row):
        row.id = 101


def test_start_request_requires_a_positive_plan_id():
    with pytest.raises(ValidationError):
        StartSessionRequest.model_validate({})
    with pytest.raises(ValidationError):
        StartSessionRequest.model_validate({"plan_id": 0})


def test_persisted_session_lineage_cannot_be_nullified():
    plan_column = RehabSession.__table__.c.plan_id
    plan_fk = next(iter(plan_column.foreign_keys))

    assert plan_column.nullable is False
    assert plan_fk.ondelete == "RESTRICT"


def test_session_response_rejects_missing_plan_lineage():
    with pytest.raises(ValidationError):
        SessionOut.model_validate(
            {
                "id": 1,
                "state": "completed",
                "plan_id": None,
                "started_at": "2026-07-25T00:00:00Z",
                "ended_at": "2026-07-25T00:10:00Z",
                "paused_seconds": 0,
                "active_seconds": 600,
                "stop_reason": None,
            }
        )


def test_gdpr_erases_sessions_before_deleting_their_plans():
    source = inspect.getsource(request_data_deletion)
    session_delete = 'DELETE FROM rehab_sessions WHERE patient_id = :pid'
    plan_delete = 'DELETE FROM rehab_plans WHERE patient_id = :pid'

    assert session_delete in source
    assert source.index(session_delete) < source.index(plan_delete)


def test_start_rejects_a_plan_that_is_not_the_patients_current_approved_plan():
    db = _Db(plan=None)

    with pytest.raises(HTTPException) as exc:
        start_session(
            StartSessionRequest(plan_id=999),
            db=db,
            current_user=SimpleNamespace(id=41),
        )

    assert exc.value.status_code == 404
    assert db.added is None
