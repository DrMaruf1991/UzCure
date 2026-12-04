"""A physical reservation/outcome changes the status representation independently."""

import pytest

from app.features.plan_generation.api import routes

from app.models.plan_generation_call import PlanGenerationCall
from app.models.plan_generation_job import PlanGenerationJob
from tests.features.plan_generation.api.test_poll_condition import add_calls
from tests.features.plan_generation.api.test_poll_is_cheap import api as _api_fixture

api = _api_fixture


@pytest.mark.parametrize("change", ["reservation", "outcome"])
def test_actual_route_does_not_304_a_changed_durable_call_ledger(api, change):
    client, _, factory = api
    add_calls(factory, 1)
    before = client.get("/api/plans/jobs/poll-job")
    assert before.status_code == 200
    with factory() as db:
        prior_job_version = db.get(PlanGenerationJob, "poll-job").updated_at
        if change == "reservation":
            db.add(
                PlanGenerationCall(
                    job_id="poll-job",
                    stage="author_grounded_rehabilitation_plan",
                    attempt_no=1,
                    prompt_sha="another-reservation",
                    outcome="pending",
                )
            )
        else:
            row = db.query(PlanGenerationCall).filter_by(job_id="poll-job").one()
            row.outcome = "completed"
            row.input_tokens = 10
            row.output_tokens = 5
        db.commit()
        assert db.get(PlanGenerationJob, "poll-job").updated_at == prior_job_version
    after = client.get(
        "/api/plans/jobs/poll-job", headers={"If-None-Match": before.headers["ETag"]}
    )
    assert after.status_code == 200, "The call ledger changed without changing the job row"
    assert after.headers["ETag"] != before.headers["ETag"]


@pytest.mark.parametrize("change", ["ledger", "job"])
def test_200_validator_names_body_snapshot_when_state_changes_after_early_fingerprint(
    api, monkeypatch, change
):
    client, _, factory = api
    add_calls(factory, 1)
    before = client.get("/api/plans/jobs/poll-job")
    original = routes.SqlJobRepo.poll_fingerprint

    async def racing_fingerprint(self, **kwargs):
        fingerprint = await original(self, **kwargs)
        with factory() as db:
            if change == "ledger":
                db.query(PlanGenerationCall).filter_by(
                    job_id="poll-job"
                ).one().outcome = "completed"
            else:
                db.get(PlanGenerationJob, "poll-job").progress_step = "retrieve_evidence"
            db.commit()
        return fingerprint

    monkeypatch.setattr(routes.SqlJobRepo, "poll_fingerprint", racing_fingerprint)
    changed = client.get("/api/plans/jobs/poll-job")
    assert changed.status_code == 200
    assert changed.headers["ETag"] != before.headers["ETag"]
    monkeypatch.setattr(routes.SqlJobRepo, "poll_fingerprint", original)
    same = client.get(
        "/api/plans/jobs/poll-job", headers={"If-None-Match": changed.headers["ETag"]}
    )
    assert same.status_code == 304


def test_inconsistent_body_count_does_not_cache_unknown_condition_after_race_settles(
    api, monkeypatch
):
    client, _, factory = api
    add_calls(factory, 1)
    original = routes.stage_timeline_rows

    def racing_ledger(db, **kwargs):
        with factory() as session:
            session.add(
                PlanGenerationCall(
                    job_id="poll-job",
                    stage="author_grounded_rehabilitation_plan",
                    attempt_no=1,
                    prompt_sha="reservation-between-reads",
                    outcome="pending",
                )
            )
            session.commit()
        return original(db, **kwargs)

    monkeypatch.setattr(routes, "stage_timeline_rows", racing_ledger)
    raced = client.get("/api/plans/jobs/poll-job")
    assert raced.json()["condition"]["snapshot_state"] == "unknown"
    monkeypatch.setattr(routes, "stage_timeline_rows", original)
    fresh = client.get("/api/plans/jobs/poll-job", headers={"If-None-Match": raced.headers["ETag"]})
    assert fresh.status_code == 200
    assert fresh.json()["condition"]["snapshot_state"] == "observed"
    assert fresh.json()["condition"]["reserved_calls"] == 2
