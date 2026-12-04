"""A newer submission that produced nothing never strands the patient's last good plan (C7-1).

Real PostgreSQL (the patient advisory lock and the guarded approval claim are
PostgreSQL behaviour), the product's own routes, no model call.

Live, patient 142: good plans 8920ff70 (episode 401) and aa5dd9c5 (406) were
superseded, and the open episode 410 held only the FAILED job df81cf0a, so no
plan for the patient could be approved. Every web Generate carries an
Idempotency-Key, which forces a fresh episode (request_receipts.py:313) that
supersedes the last one; approval refused every non-open episode
(approval_use_case.py:485-490, job_repo.claim_for_approval).
"""

from __future__ import annotations

import os

import pytest
from tests.features.plan_generation.api.current_plan_fixture import review_fields
from tests.features.plan_generation.contract.synthetic_presentations import current_presentations
from sqlalchemy import text

from app.db.database import SessionLocal
from app.models.plan_generation_episode import PlanGenerationEpisode
from app.models.plan_generation_job import PlanGenerationJob
from tests.features.plan_generation.api.test_approval import (  # noqa: F401
    _disable_rate_limit,
    _seed_fk_targets,
    _synthetic_plan,
    client,
    db_session,
)
from tests.features.plan_generation.api.test_generation_request_receipts import (  # noqa: F401
    _pg_truncate_between_tests,
    assigned,
    post,
)

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        "sqlite" in os.environ.get("DATABASE_URL", "sqlite:///"),
        reason="Requires dedicated PostgreSQL",
    ),
]


@pytest.fixture(autouse=True)
def _remove_written_plans(_pg_truncate_between_tests):  # noqa: F811 - torn down first
    yield
    if "sqlite" in os.environ.get("DATABASE_URL", "sqlite:///"):
        return
    from app.db.database import engine
    from tests.conftest import assert_safe_destructive_target

    assert_safe_destructive_target(engine)
    with engine.begin() as conn:
        conn.execute(text("UPDATE plan_generation_jobs SET plan_id = NULL"))
        for table in (
            "plan_activation_receipts", "plan_delivery_confirmation", "plan_visibility_rules",
            "daily_tasks", "plan_exercises", "rehab_phases", "patient_medications",
        ):
            conn.execute(text(f"DELETE FROM {table}"))
        conn.execute(text("UPDATE plan_generation_episodes SET accepted_plan_id = NULL"))
        conn.execute(text("DELETE FROM rehab_plans"))


def _submitted(client, key: str, *, status: str, error_code: str | None = None) -> PlanGenerationJob:
    """One Generate through the route, finished the way the worker finishes it."""
    response = post(client, key, case_history_text=post_text(key))
    assert response.status_code == 202, response.text
    job_id = response.json()["job_id"]
    with SessionLocal() as db:
        job = db.get(PlanGenerationJob, job_id)
        job.status = status
        job.progress_step = "done" if status == "succeeded" else "assess_patient_context"
        job.error_code = error_code
        if status == "succeeded":
            job.result_json = current_presentations(_synthetic_plan())
            job.edit_count = 0
        db.commit()
        db.refresh(job)
        return job


def post_text(key: str) -> str:
    # A different case per submission, so each is a new intent (not a replay).
    return (
        "Complete chronic stroke history, right arm weakness, no acute change. Walks with a "
        "cane indoors, lives with family, blood pressure controlled, goal is independent "
        f"dressing and safe community walking. Visit note {key}."
    )


def _record(client, job_id: str) -> dict:
    response = client.get(f"/api/plans/jobs/{job_id}")
    assert response.status_code == 200, response.text
    return response.json()


def _approve(client, job_id: str):
    return client.post(f"/api/plans/jobs/{job_id}/approve", json={**review_fields(client, job_id), **{"expected_edit_count": 0}})


def _episode(db_session, episode_id: int) -> PlanGenerationEpisode:
    db_session.expire_all()
    return db_session.get(PlanGenerationEpisode, episode_id)


def test_a_failed_newer_submission_leaves_the_earlier_plan_approvable(client, db_session):
    good = _submitted(client, "good-plan", status="succeeded")
    failed = _submitted(
        client, "newer-failed", status="failed", error_code="CANDIDATE_TECHNICAL_FAILURE"
    )
    assert failed.episode_id != good.episode_id
    # The DB keeps the truth of what happened...
    assert _episode(db_session, good.episode_id).status == "superseded"
    # ...and the job record says the good plan's episode still answers.
    assert _record(client, good.id)["episode_status"] == "open"

    approved = _approve(client, good.id)
    assert approved.status_code == 201, approved.text
    accepted = _episode(db_session, good.episode_id)
    assert accepted.status == "accepted" and accepted.accepted_plan_id == approved.json()["plan_id"]
    closed = _episode(db_session, failed.episode_id)
    assert closed.status == "cancelled" and str(good.episode_id) in closed.closure_note


def test_only_the_latest_good_plan_is_approvable(client, db_session):
    older = _submitted(client, "older-good", status="succeeded")
    newer = _submitted(client, "newer-good", status="succeeded")
    _submitted(client, "newest-failed", status="failed", error_code="PROVIDER_TIMEOUT")
    assert _record(client, older.id)["episode_status"] == "superseded"
    refused = _approve(client, older.id)
    assert refused.status_code == 409, refused.text
    assert _record(client, newer.id)["episode_status"] == "open"
    assert _approve(client, newer.id).status_code == 201


def test_a_newer_plan_awaiting_review_still_supersedes(client, db_session):
    older = _submitted(client, "plan-one", status="succeeded")
    _submitted(client, "plan-two", status="succeeded")
    assert _record(client, older.id)["episode_status"] == "superseded"
    assert _approve(client, older.id).status_code == 409


def test_a_newer_generation_still_running_supersedes(client, db_session):
    older = _submitted(client, "before-running", status="succeeded")
    _submitted(client, "still-running", status="running")
    assert _record(client, older.id)["episode_status"] == "superseded"
    assert _approve(client, older.id).status_code == 409


def test_a_newer_hold_for_clinician_input_still_supersedes(client, db_session):
    older = _submitted(client, "before-hold", status="succeeded")
    _submitted(client, "held", status="needs_clinician_input")
    assert _approve(client, older.id).status_code == 409


def test_a_cancelled_newer_submission_also_leaves_the_plan_approvable(client, db_session):
    good = _submitted(client, "kept", status="succeeded")
    _submitted(client, "cancelled-newer", status="cancelled")
    assert _approve(client, good.id).status_code == 201


def test_after_the_reinstated_approval_a_new_generate_opens_a_fresh_episode(client, db_session):
    good = _submitted(client, "approved-later", status="succeeded")
    _submitted(client, "lost", status="failed", error_code="PROVIDER_TIMEOUT")
    assert _approve(client, good.id).status_code == 201
    fresh = _submitted(client, "after-approval", status="queued")
    with SessionLocal() as db:
        open_episodes = (
            db.query(PlanGenerationEpisode)
            .filter(PlanGenerationEpisode.patient_id == good.patient_id,
                    PlanGenerationEpisode.status == "open")
            .all()
        )
    assert [e.id for e in open_episodes] == [fresh.episode_id]


# ---- E4-6: a plan that can never be approved accepts no edit -----------------


def _edit(client, job_id: str):
    edited = _synthetic_plan()
    edited["plan_metadata"]["diagnosis_short"] = "Edited diagnosis"
    return client.post(
        f"/api/plans/jobs/{job_id}/edit",
        json={**review_fields(client, job_id, editing=True), **{"edited_result": edited, "expected_edit_count": 0}},
    )


def test_a_superseded_plan_refuses_an_edit(client, db_session):
    older = _submitted(client, "edit-older", status="succeeded")
    _submitted(client, "edit-newer", status="succeeded")
    refused = _edit(client, older.id)
    assert refused.status_code == 409, refused.text
    assert "superseded" in refused.text
    db_session.expire_all()
    assert int(db_session.get(PlanGenerationJob, older.id).edit_count or 0) == 0


def test_a_plan_behind_a_failed_newer_submission_can_still_be_edited(client, db_session):
    good = _submitted(client, "edit-kept", status="succeeded")
    _submitted(client, "edit-failed", status="failed", error_code="PROVIDER_TIMEOUT")
    edited = _edit(client, good.id)
    assert edited.status_code == 200, edited.text
    assert edited.json()["edit_count"] == 1
