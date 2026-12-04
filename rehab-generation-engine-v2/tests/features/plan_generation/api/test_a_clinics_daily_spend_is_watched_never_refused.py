"""A clinic's generation spend in any 24 hours is watched, never a refusal (RC-5, owner NEVER-FAIL).

There was no per-clinic daily spend threshold at all (DAILY_COST_BUDGET_USD only feeds a host warning job).
The clinic's recorded provider spend in the last 24 hours is measured against
PLAN_GENERATION_CLINIC_DAILY_BUDGET_USD; reaching it logs an operator alert and the generation still goes
through (owner 2026-10-04: "Nothing should be failed in rehab generation"). Through the real POST /jobs
handler and the real admission on SQLite.
"""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from fastapi import Response
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import app.models  # noqa: F401
from app.core.config import get_settings
from app.core.exception_handler import AppException
from app.db.database import Base
from app.features.plan_generation.api import routes
from app.features.plan_generation.api.schemas import GeneratePlanRequestDTO
from app.models.plan_generation_call import PlanGenerationCall
from app.models.plan_generation_episode import PlanGenerationEpisode
from app.models.plan_generation_event import PlanGenerationEvent
from app.models.plan_generation_job import PlanGenerationJob
from app.models.plan_generation_request_receipt import PlanGenerationRequestReceipt
from tests.support import create_sqlite_schema

CASE = (
    "Right knee replacement, day 5: seventy year old man, weight bearing as tolerated, "
    "pain four of ten, walking with a frame, cleared for early mobilisation."
)


@pytest.fixture
def db(monkeypatch):
    engine = create_engine(
        "sqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    create_sqlite_schema(engine)
    session = sessionmaker(bind=engine)()

    async def snapshot(*_, **__):
        return {}

    monkeypatch.setattr(routes, "assemble_patient360_snapshot", snapshot)
    monkeypatch.setattr(routes, "assert_patient_access", lambda *args: None)
    monkeypatch.setattr(routes, "_assert_within_plan_limit", lambda *args: None)
    monkeypatch.setattr(routes, "schedule_job", lambda job_id, payload: None)
    yield session
    session.close()
    engine.dispose()


def generate(db, *, patient_id=1, clinic_id=1, case=CASE):
    response = Response()
    response.status_code = None
    body = GeneratePlanRequestDTO(patient_id=patient_id, case_history_text=case, output_language="en")
    return asyncio.run(
        routes.enqueue_plan_job(
            request=None,
            body=body,
            response=response,
            idempotency_key=None,
            db=db,
            current_user=SimpleNamespace(id=7, role="doctor"),
            clinic_id=clinic_id,
        )
    )


def spent(db, *, clinic_id, usd, ago=timedelta(hours=1), job_id=None):
    job_id = job_id or f"paid-{clinic_id}-{usd}-{int(ago.total_seconds())}"
    db.add(
        PlanGenerationJob(
            id=job_id, doctor_id=7, clinic_id=clinic_id, patient_id=None,
            request_payload={}, request_hash=job_id, status="succeeded",
        )
    )
    db.add(
        PlanGenerationCall(
            job_id=job_id, stage="author_grounded_rehabilitation_plan", outcome="completed",
            estimated_cost_usd=usd, started_at=datetime.now(timezone.utc) - ago,
        )
    )
    db.commit()


def test_a_clinic_over_its_daily_budget_still_gets_its_plan_and_raises_an_alert(db, caplog):
    """Owner decision NEVER-FAIL: a spend threshold never refuses a patient's plan; it alerts (RC-5)."""
    assert get_settings().PLAN_GENERATION_CLINIC_DAILY_BUDGET_USD == 50.0  # the shipped default
    spent(db, clinic_id=1, usd=30)
    spent(db, clinic_id=1, usd=21)
    with caplog.at_level("WARNING"):
        accepted = generate(db)
    assert accepted.status == "queued" and not accepted.joined
    assert db.query(PlanGenerationJob).filter(PlanGenerationJob.patient_id == 1).count() == 1
    alerts = [r for r in caplog.records if "plan_generation_clinic_daily_budget_reached" in r.getMessage()]
    assert len(alerts) == 1 and "clinic_id=1" in alerts[0].getMessage()


def test_under_the_budget_no_alert_is_raised(db, caplog):
    spent(db, clinic_id=1, usd=10)
    with caplog.at_level("WARNING"):
        generate(db)
    assert not [r for r in caplog.records if "daily_budget_reached" in r.getMessage()]


def test_spend_older_than_a_day_and_other_clinics_spend_do_not_count(db):
    spent(db, clinic_id=1, usd=60, ago=timedelta(hours=25))
    spent(db, clinic_id=2, usd=60)
    spent(db, clinic_id=1, usd=10)
    accepted = generate(db)
    assert accepted.status == "queued" and not accepted.joined


def test_a_join_buys_nothing_and_is_never_refused(db):
    first = generate(db)
    spent(db, clinic_id=1, usd=80)
    joined = generate(db, case=CASE + " Pain now six of ten.")
    assert joined.joined and joined.job_id == first.job_id


def _member(db, *, user_id, clinic_id, role, active=True):
    from app.models.doctor_clinic_membership import DoctorClinicMembership
    from app.models.user import User

    db.add(User(id=user_id, role=role, is_active=True))
    db.flush()
    db.add(DoctorClinicMembership(doctor_user_id=user_id, clinic_id=clinic_id,
                                  status="active" if active else "left"))
    db.commit()


def _budget_notices(db):
    from app.models.notification import Notification

    return (
        db.query(Notification.user_id, Notification.template_key, Notification.template_params)
        .filter(Notification.notification_type == "generation_daily_budget_reached")
        .order_by(Notification.user_id)
        .all()
    )


def test_reaching_the_budget_notifies_the_clinics_administrators_once_a_day(db, caplog):
    """Decision RC-5: 'reaching it raises a 4-language alert to the clinic's administrators and an
    operator log'. Until 2026-10-05 the administrators' alert had no sender (only a WARNING line,
    which log alerting does not key on). Only this clinic's active administrators are told, once."""
    from tests.support import ensure_referenced_rows

    ensure_referenced_rows(db, clinic_id=1)
    ensure_referenced_rows(db, clinic_id=2)
    _member(db, user_id=501, clinic_id=1, role="clinic_admin")
    _member(db, user_id=502, clinic_id=1, role="clinic_admin")
    _member(db, user_id=503, clinic_id=1, role="clinic_admin", active=False)
    _member(db, user_id=504, clinic_id=1, role="doctor")
    _member(db, user_id=505, clinic_id=2, role="clinic_admin")
    spent(db, clinic_id=1, usd=55)
    with caplog.at_level("ERROR"):
        first = generate(db, patient_id=1)
    assert first.status == "queued"
    alerts = [r.getMessage() for r in caplog.records if "plan_generation_operator_alert" in r.getMessage()]
    assert any("code=GENERATION_DAILY_BUDGET_REACHED" in a and "clinic_id=1" in a for a in alerts), alerts
    notices = _budget_notices(db)
    assert [n.user_id for n in notices] == [501, 502]
    assert all(n.template_key == "generation_daily_budget_reached" for n in notices)
    assert notices[0].template_params["budget_usd"] == "50.00"
    # A second generation the same day is accepted and adds no second notice.
    second = generate(db, patient_id=2)
    assert second.status == "queued" and not second.joined
    assert [n.user_id for n in _budget_notices(db)] == [501, 502]


def test_under_the_budget_no_administrator_is_notified(db):
    from tests.support import ensure_referenced_rows

    ensure_referenced_rows(db, clinic_id=1)
    _member(db, user_id=501, clinic_id=1, role="clinic_admin")
    spent(db, clinic_id=1, usd=10)
    generate(db)
    assert _budget_notices(db) == []


def test_the_administrators_notice_reads_in_four_languages():
    from app.services.notification_templates import render

    rendered = {lang: render("generation_daily_budget_reached", lang, {"budget_usd": "50.00"})
                for lang in ("en", "ru", "uz", "uz-Cyrl")}
    assert len({title for title, _ in rendered.values()}) == 4
    assert all("50.00" in body and "{" not in body for _, body in rendered.values()), rendered


def test_the_administrators_alert_is_stated_in_four_languages():
    from app.core.messages import MessageKey, get_message

    texts = {lang: get_message(MessageKey.GENERATION_DAILY_BUDGET_REACHED, lang) for lang in ("en", "ru", "uz", "uz-Cyrl")}
    assert len(set(texts.values())) == 4, texts
