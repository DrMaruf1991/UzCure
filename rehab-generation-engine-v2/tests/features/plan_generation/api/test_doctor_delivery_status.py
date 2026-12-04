"""A doctor can read delivery status for plans approved through the legacy
two-step routes (the mobile app), not only for approve-activate (program C7)."""

from __future__ import annotations

import os

import pytest
from tests.features.plan_generation.api.current_plan_fixture import review_fields

from tests.features.plan_generation.api.test_approval import (  # noqa: F401
    _cleanup_job,
    _disable_rate_limit,
    _seed_fk_targets,
    _seed_current_job,
    client,
    db_session,
)

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        "sqlite" in os.environ.get("DATABASE_URL", "sqlite:///").lower(),
        reason="Requires dedicated PostgreSQL",
    ),
]


def test_a_legacy_approval_shows_its_delivery_to_the_doctor(client, db_session):  # noqa: F811
    job_id = _seed_current_job(db_session)
    try:
        approved = client.post(f"/api/plans/jobs/{job_id}/approve", json={**review_fields(client, job_id), **{"expected_edit_count": 0}})
        assert approved.status_code == 201, approved.text
        assert client.get(f"/api/plans/jobs/{job_id}/activation").status_code == 404, (
            "approved but not delivered: nothing has reached the patient"
        )
        delivered = client.post(f"/api/plans/{approved.json()['plan_id']}/deliver")
        assert delivered.status_code == 200, delivered.text
        status = client.get(f"/api/plans/jobs/{job_id}/activation")
        assert status.status_code == 200, status.text
        assert status.json()["plan_id"] == approved.json()["plan_id"]
        assert status.json()["delivered_at"]
        assert status.json()["replayed"] is True
    finally:
        _cleanup_job(db_session, job_id)
