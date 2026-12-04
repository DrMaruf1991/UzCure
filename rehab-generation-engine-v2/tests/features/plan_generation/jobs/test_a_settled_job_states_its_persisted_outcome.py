"""A settled job's typed outcome is written with its result and every reader reads it (ROOT-LEDGER S2).

Staging 2026-10-11 (staging-probes/S2-engine/before.txt): job 61560468b41448dea38344d831fa5dab,
a provider quota stop saved as a draft (`status=succeeded`, verdict technical_interruption), had an
unresolved "Rehabilitation plan ready for review" notice; `GET /plans/jobs` carried no outcome on
any of its 6 rows; the job read re-derived `technical_stop` from the encrypted result on every
poll, and the timing could report `objective_met` for a plan whose four languages were not ready.

EARLIEST BAD STATE: the fenced success write (job_repo.mark_succeeded) stored `succeeded` and no
statement of what the run reached; each reader guessed from status or result.
INVARIANT: the success write persists the typed outcome in the same UPDATE; the notice, the job
read, the job list, the timing and plan reuse read that column.
"""

from __future__ import annotations

import pytest

from app.features.plan_generation.application import doctor_draft as dd
# The persisted vocabulary (application/generation_outcome.TERMINAL_OUTCOMES), spelled out so
# this file runs, and fails, on a build that predates it.
COMPLETED_FOUR_LANGUAGE, DRAFT_INCOMPLETE, STOPPED_TECHNICAL = (
    "completed_four_language", "draft_incomplete", "stopped_technical")
from app.features.plan_generation.application.generation_timing import generation_timing
from app.features.plan_generation.infrastructure.job_repo import SqlJobRepo
from app.models.plan_generation_job import PlanGenerationJob
from tests.features.plan_generation.jobs.test_submission_deadline import seed


def _quota_stop():
    return {"verdict": "technical_interruption", "phases": [],
            "__meta": {"safety": {"doctor_draft": {"cause": dd.AI_REQUEST_FAILED}},
                       "artifact": {"delivery": dd.DOCTOR_DRAFT_DELIVERY}}}


def _plan(state):
    from tests.features.plan_generation.api.review_route_harness import plan

    body = plan(verdict="caution")
    body["__meta"]["generation_completion"] = {"state": state}
    return body


@pytest.fixture
def notices(monkeypatch):
    from app.services import generation_notifications

    seen = []
    monkeypatch.setattr(generation_notifications, "queue_completion_notices",
                        lambda db, **kwargs: seen.append(kwargs) or True)
    return seen


@pytest.mark.parametrize("result, expected", [
    (_quota_stop(), STOPPED_TECHNICAL),
    ({"verdict": "insufficient_information", "phases": [],
      "__meta": {"safety": {"doctor_draft": {"cause": dd.CLINICAL_QUESTION}}}}, DRAFT_INCOMPLETE),
])
async def test_the_success_write_persists_the_outcome_and_the_notice_reads_it(factory, now_utc, notices, result, expected):
    seed(factory, now_utc, status="running", expired=False)
    with factory() as db:
        assert await SqlJobRepo(db).mark_succeeded(job_id="deadline-job", worker_id="owner", result=result)
    with factory() as db:
        row = db.get(PlanGenerationJob, "deadline-job")
        assert (row.status, row.outcome) == ("succeeded", expected)
    assert [n["outcome"] for n in notices] == [expected]


async def test_the_job_read_and_list_return_the_column_not_a_rederivation(factory, now_utc, notices):
    from app.models.doctor_patient import DoctorPatient
    from tests.fixture_schema import create_tables

    with factory() as db:
        create_tables(db.get_bind(), [DoctorPatient.__table__])
    seed(factory, now_utc, status="running", expired=False)
    with factory() as db:
        assert await SqlJobRepo(db).mark_succeeded(job_id="deadline-job", worker_id="owner", result=_quota_stop())
    with factory() as db:
        record = await SqlJobRepo(db).get(job_id="deadline-job", doctor_id=7, clinic_id=11)
        items, _, _ = await SqlJobRepo(db).list_for_doctor(doctor_id=7, clinic_id=11)
    assert record.outcome == STOPPED_TECHNICAL
    assert [i.outcome for i in items] == [STOPPED_TECHNICAL]


def test_the_list_dto_and_the_job_read_carry_the_outcome_field():
    from app.features.plan_generation.api.schemas import JobListItemDTO, JobStatusResponse

    assert "outcome" in JobListItemDTO.model_fields
    assert JobListItemDTO(job_id="j", status="succeeded", created_at="x", outcome=STOPPED_TECHNICAL).outcome == STOPPED_TECHNICAL
    assert "outcome" in JobStatusResponse.model_fields


@pytest.mark.parametrize("outcome, met", [(COMPLETED_FOUR_LANGUAGE, True), (DRAFT_INCOMPLETE, False), (STOPPED_TECHNICAL, False)])
def test_the_objective_is_met_only_by_a_completed_four_language_plan(outcome, met):
    from datetime import datetime, timedelta, timezone

    t0 = datetime(2026, 10, 11, 8, 0, tzinfo=timezone.utc)
    events = [
        {"id": 1, "event_type": "enqueued", "from_state": "created", "to_state": "queued", "at": t0},
        {"id": 2, "event_type": "claimed", "from_state": "queued", "to_state": "running", "at": t0 + timedelta(seconds=1)},
        {"id": 3, "event_type": "result_persisted", "from_state": "running", "to_state": "succeeded", "at": t0 + timedelta(seconds=100)},
    ]
    timing = generation_timing(created_at=t0, completed_at=t0 + timedelta(seconds=100), status="succeeded",
                               events=events, manual_retry_event="manual_retry",
                               machine_generation_complete=outcome == COMPLETED_FOUR_LANGUAGE, outcome=outcome)
    assert timing["objective_met"] is met
    assert timing["objective_met"] is (timing["four_language_slo_met"] is True)


async def test_an_identical_generate_reuses_its_plan_but_never_a_technical_stop(factory, now_utc, notices, monkeypatch):
    """REWRITTEN. As test_an_identical_generate_reuses_only_a_completed_plan it pinned 79d4fce's rule
    (reuse only completed_four_language). Staging reached no four-language plan (0/4), so every
    identical submit would have bought a second generation, against HX C-C4 (coordinator bisect;
    tests/features/plan_generation/api/test_identical_input_returns_its_plan.py, 5 failures). An
    incomplete draft is this input's plan; only a technical stop runs again."""
    from app.features.plan_generation.infrastructure import request_receipts as rr

    monkeypatch.setattr(rr, "_built_by_todays_engine", lambda db, result: True)
    seed(factory, now_utc, status="running", expired=False)
    with factory() as db:
        row = db.get(PlanGenerationJob, "deadline-job")
        row.patient_id = 5
        db.commit()
        assert await SqlJobRepo(db).mark_succeeded(job_id="deadline-job", worker_id="owner", result=_plan("incomplete"))
    with factory() as db:
        assert db.get(PlanGenerationJob, "deadline-job").outcome == DRAFT_INCOMPLETE
        assert rr._plan_from_same_input(db, doctor_id=7, clinic_id=11, patient_id=5, request_hash="deadline-hash") == (
            "deadline-job", "succeeded")
        db.get(PlanGenerationJob, "deadline-job").outcome = COMPLETED_FOUR_LANGUAGE
        db.commit()
        assert rr._plan_from_same_input(db, doctor_id=7, clinic_id=11, patient_id=5, request_hash="deadline-hash") == (
            "deadline-job", "succeeded")
        db.get(PlanGenerationJob, "deadline-job").outcome = STOPPED_TECHNICAL
        db.commit()
        assert rr._plan_from_same_input(db, doctor_id=7, clinic_id=11, patient_id=5, request_hash="deadline-hash") is None
