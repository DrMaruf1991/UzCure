"""The plan limit counts plans the patient uses or is about to use, never superseded ones (C7-5).

Real PostgreSQL, the product's approve/deliver/generate routes, no model call.

A delivery supersedes the previous version by clearing is_current_version; until R2
(2026-10-06) it left its status `delivered`, and since R2 it sets it `expired`
(rows superseded before R2 keep `delivered`). plan_limit_service counted by status
alone, so after two
deliveries every new Generate for the patient was refused 409
PLAN_LIMIT_EXCEEDED (MAX_PLANS_PER_PATIENT defaults to 2; fin-E4 P5).
"""

from __future__ import annotations

import os

import pytest
from tests.features.plan_generation.api.current_plan_fixture import review_fields
from sqlalchemy import text

from app.db.database import SessionLocal
from app.services.plan_limit_service import count_active_plans_for_patient
from tests.features.plan_generation.api.test_approval import (  # noqa: F401
    _disable_rate_limit,
    _seed_fk_targets,
    _seed_ledger_entry,
    _seed_current_job,
    _TEST_PATIENT_ID,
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
    from app.db.database import engine
    from tests.conftest import assert_safe_destructive_target

    assert_safe_destructive_target(engine)
    with engine.begin() as conn:
        conn.execute(text("UPDATE plan_generation_jobs SET plan_id = NULL"))
        for table in (
            "doctor_signoffs", "plan_activation_receipts", "plan_delivery_confirmation",
            "plan_visibility_rules", "daily_tasks", "plan_exercises", "rehab_phases",
            "patient_medications", "notifications",
        ):
            conn.execute(text(f"DELETE FROM {table}"))
        conn.execute(text("UPDATE plan_generation_episodes SET accepted_plan_id = NULL"))
        conn.execute(text("DELETE FROM rehab_plans"))
        # The ledger refuses DELETE (trg_immutable_ledger on the migrated schema);
        # a test database is emptied with TRUNCATE, which the trigger does not see.
        conn.execute(text("TRUNCATE evidence_ledger CASCADE"))


def _approved(client, db_session) -> int:
    _seed_ledger_entry(db_session)
    job_id = _seed_current_job(db_session)
    approve = client.post(f"/api/plans/jobs/{job_id}/approve", json={**review_fields(client, job_id), **{"expected_edit_count": 0}})
    assert approve.status_code == 201, approve.text
    return approve.json()["plan_id"]


def _delivered(client, db_session) -> int:
    plan_id = _approved(client, db_session)
    deliver = client.post(f"/api/plans/{plan_id}/deliver")
    assert deliver.status_code == 200, deliver.text
    return plan_id


def _count() -> int:
    with SessionLocal() as db:
        return count_active_plans_for_patient(db, _TEST_PATIENT_ID)


def test_a_third_generate_after_two_deliveries_is_admitted(client, db_session):
    first = _delivered(client, db_session)
    second = _delivered(client, db_session)
    states = {
        row.id: (row.status, row.is_current_version)
        for row in db_session.execute(text("SELECT id, status, is_current_version FROM rehab_plans"))
    }
    # R2: the replaced version is expired in the delivery transaction, never left executable.
    assert states == {first: ("expired", False), second: ("delivered", True)}
    assert _count() == 1
    third = post(client, "after-two-deliveries")
    assert third.status_code == 202, third.text


def test_an_approved_plan_overtaken_by_a_later_delivery_holds_no_slot(client, db_session):
    _approved(client, db_session)  # never delivered
    _delivered(client, db_session)
    assert _count() == 1
    assert post(client, "after-overtaken-approval").status_code == 202


def test_plans_waiting_for_delivery_still_count(client, db_session):
    # Two approved plans, neither delivered: both are about to be used, so the
    # limit binds exactly as before.
    _approved(client, db_session)
    _approved(client, db_session)
    assert _count() == 2
    # NEVER-FAIL (5756e0f, owner 2026-10-04): the limit no longer refuses Generate;
    # the plan writer keeps it at approval, where the doctor decides. The request is
    # accepted and queued. (This PostgreSQL-only test still expected 409; it had
    # never run on PostgreSQL until 2026-10-05.)
    accepted = post(client, "limit-reached")
    assert accepted.status_code == 202, accepted.text
    assert accepted.json()["status"] == "queued"
