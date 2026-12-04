"""A waiting job states its cause as a code (job contract `wait`).

The step `waiting_for_ai_service` alone made the doctor's screen say the AI
service was busy while staging job 05d9d0e9 was held for source permission - a
cause no wait can heal, spending the one submission deadline. GET
/api/plans/jobs/{id} now carries the latest wait's code, what waiting can do
about it and the backoff, from the job's durable events. Codes only.
"""

from __future__ import annotations

import pytest

from app.features.plan_generation.jobs.ai_service_wait import WAIT_EVENT, WAIT_STEP, hold_class, wait_state


@pytest.mark.parametrize(
    ("code", "kind"),
    [
        ("SOURCE_PERMISSION_REQUIRED", "operator_hold"),
        ("PROVIDER_AUTH_FAILURE", "operator_hold"),
        ("PROVIDER_5XX", "transient"),
        ("PROVIDER_TIMEOUT", "transient"),
        ("UNEXPECTED_ERROR", "internal"),
    ],
)
def test_each_wait_code_states_what_waiting_can_do(code, kind):
    state = wait_state([(WAIT_EVENT, {"code": code, "wait": 1, "retry_at": "2026-10-09T03:14:38+00:00"})])
    assert state == {"code": code, "hold_class": kind, "heals_by_waiting": kind == "transient",
                     "waits": 1, "retry_at": "2026-10-09T03:14:38+00:00", "authority": None}
    assert hold_class(code) == kind


def test_no_wait_no_state():
    assert wait_state([]) is None
    assert wait_state([("claimed", {}), ("clinical_stage", {"stage": "prepare_case"})]) is None


def _add_wait(factory, job_id, code, n):
    from app.models.plan_generation_event import PlanGenerationEvent

    with factory() as db:
        db.add(PlanGenerationEvent(job_id=job_id, from_state="running", to_state="queued", event_type=WAIT_EVENT,
                                   meta={"code": code, "wait": n, "retry_at": f"2026-10-09T03:1{4 + n}:09+00:00",
                                         "stopped_at_step": "retrieve_evidence",
                                         "authority": {"refused_at": "retrieval_permissions.worker_source_use",
                                                       "source": "openfda/drug_label",
                                                       "reasons": ["NO_ACTIVE_GRANT", "free prose is dropped"]}}))
        db.commit()


def test_the_job_read_carries_the_permission_hold(monkeypatch):
    from tests.features.plan_generation.api import review_route_harness as harness

    client, factory = harness.build(monkeypatch)
    from datetime import datetime, timezone

    from app.models.plan_generation_job import PlanGenerationJob

    with factory() as db:
        db.add(PlanGenerationJob(id="held", doctor_id=harness.DOCTOR_ID, clinic_id=harness.CLINIC_ID,
                                 request_payload={"output_language": "uz-cyrl"}, request_hash="h-held",
                                 status="queued", progress_step=WAIT_STEP, attempt_count=2,
                                 created_at=datetime.now(timezone.utc)))
        db.commit()
    _add_wait(factory, "held", "SOURCE_PERMISSION_REQUIRED", 1)
    _add_wait(factory, "held", "SOURCE_PERMISSION_REQUIRED", 2)
    response = client.get("/api/plans/jobs/held")
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["progress_step"] == WAIT_STEP
    assert body["wait"] == {"code": "SOURCE_PERMISSION_REQUIRED", "hold_class": "operator_hold",
                            "heals_by_waiting": False, "waits": 2, "retry_at": "2026-10-09T03:16:09+00:00",
                            "authority": {"refused_at": "retrieval_permissions.worker_source_use",
                                          "source": "openfda/drug_label", "reasons": ["NO_ACTIVE_GRANT"]}}


def test_a_finished_job_carries_no_wait(monkeypatch):
    from tests.features.plan_generation.api import review_route_harness as harness

    client, factory = harness.build(monkeypatch)
    harness.add_job(factory, job_id="done", result=harness.plan())
    _add_wait(factory, "done", "PROVIDER_5XX", 1)
    body = client.get("/api/plans/jobs/done").json()
    assert body.get("wait") is None
