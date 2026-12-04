"""Two identical safety alerts are two findings the doctor decides on (C8-8).

A finding's id was the hash of its words, so two rows with the same words had
one id. The review screen sends one disposition per row it shows; approval
refused that as "More than one disposition", and a single disposition silently
answered both rows. Driven through GET /jobs/{id} (the ids the screen shows)
and POST /jobs/{id}/approve.
"""

from __future__ import annotations

import pytest
from tests.features.plan_generation.api.current_plan_fixture import review_fields
from tests.features.plan_generation.api.current_plan_fixture import current_plan

from tests.features.plan_generation.api import review_route_harness as harness

ALERT = {"alert": "Stop if the knee swells", "detail": "New swelling ends the session."}


@pytest.fixture
def api(monkeypatch):
    return harness.build(monkeypatch)


def _job_with_duplicates(factory) -> None:
    harness.add_job(
        factory,
        job_id="dup-job",
        result=current_plan(safety_alerts=[dict(ALERT), dict(ALERT)]),
    )


def test_each_identical_row_has_its_own_id(api):
    client, factory = api
    _job_with_duplicates(factory)
    job = client.get("/api/plans/jobs/dup-job").json()
    ids = [row["finding_id"] for row in job["result"]["safety_alerts"]]
    assert len(ids) == 2 and len(set(ids)) == 2
    # The first occurrence keeps the id its words always had.
    from app.features.plan_generation.domain.findings import finding_id

    assert ids[0] == finding_id(ALERT["alert"], ALERT["detail"])
    # Stable across reads.
    again = client.get("/api/plans/jobs/dup-job").json()
    assert [row["finding_id"] for row in again["result"]["safety_alerts"]] == ids


def test_one_disposition_per_shown_row_approves_and_records_both(api):
    client, factory = api
    _job_with_duplicates(factory)
    job = client.get("/api/plans/jobs/dup-job").json()
    ids = [row["finding_id"] for row in job["result"]["safety_alerts"]]
    response = client.post(
        "/api/plans/jobs/dup-job/approve",
        json={**review_fields(client, 'dup-job'), **{
            "expected_edit_count": 0,
            "finding_dispositions": [
                {"finding_id": ids[0], "disposition": "acknowledged", "note": "first"},
                {"finding_id": ids[1], "disposition": "amended", "note": "second"},
            ],
        }},
    )
    assert response.status_code == 201, response.text
    record = harness.RecordingPlanWriter.written[-1]["__meta"]["finding_dispositions"]
    assert [(r["finding_id"], r["disposition"], r["note"]) for r in record] == [
        (ids[0], "acknowledged", "first"),
        (ids[1], "amended", "second"),
    ]


def test_one_disposition_no_longer_answers_both_rows(api):
    client, factory = api
    _job_with_duplicates(factory)
    job = client.get("/api/plans/jobs/dup-job").json()
    first = job["result"]["safety_alerts"][0]["finding_id"]
    response = client.post(
        "/api/plans/jobs/dup-job/approve",
        json={**review_fields(client, 'dup-job'), **{
            "expected_edit_count": 0,
            "finding_dispositions": [{"finding_id": first, "disposition": "acknowledged"}],
        }},
    )
    # A safety alert's decision is optional (minimum safety layer, owner
    # 2026-10-07): the plan is approved, and the record holds the one row the
    # doctor decided - never the identical row beside it.
    assert response.status_code == 201, response.text
    record = harness.RecordingPlanWriter.written[-1]["__meta"]["finding_dispositions"]
    assert [r["finding_id"] for r in record] == [first]
