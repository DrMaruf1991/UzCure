"""DC-2 / W6-b and DC-5 / OM-101: a completion notice carries no patient name and opens the job.

DC-2: the engine copied the patient's full name (encrypted on users) into the notice's title/body/
template params and from there into the coalesce queue and push payloads (21/27 live notices).
DC-5: the notice carried reference_type "plan_job" without its id (reference_id is an Integer column,
the job id a UUID), so build_deep_link fell back to "/patients/{id}": the doctor landed on the patient
record, not the plan to review. Real queue_completion_notices; the router's staging is recorded and
the router's own deep-link expression is applied to each event.
"""
from __future__ import annotations

import json

import pytest

from app.services import generation_notifications as gn
from app.services.notification_surfaces import build_deep_link
from app.services.notification_templates import render

NAME = "Zaynab Ruxsorova"


class _Query:
    def filter(self, *a, **k):
        return self

    def first(self):
        return None

    def order_by(self, *a, **k):
        return self

    def all(self):
        return []


class _Db:
    def query(self, *a, **k):
        return _Query()

    def add(self, row):
        pass


@pytest.fixture()
def staged(monkeypatch):
    events = []

    class _Router:
        def __init__(self, db):
            pass

        def stage(self, event, prepare_push=True):
            events.append(event)
            return {"errors": []}

    monkeypatch.setattr(gn, "UnifiedNotificationRouter", _Router)
    monkeypatch.setattr(gn, "recipient_delivery_scope", lambda db, user: __import__("contextlib").nullcontext())
    result = {
        "plan_metadata": {"patient_name": NAME, "patient_id": "5"},
        "__meta": {"escalation_level": "escalated", "escalation_reasons": [{"code": "acute_activation_review", "count": 1}]},
    }
    gn.queue_completion_notices(_Db(), job_id="6f1c2a7e-0000-4000-8000-000000000001", doctor_id=3, patient_id=5, result=result,
                              outcome="completed_four_language")
    return events


def test_no_notice_carries_the_patient_name(staged):
    # One notice per job (ROOT-LEDGER S3, 2026-10-11): an escalated job's notice is the review
    # notice alone. This used to assert TWO notices for one job - the defect staging showed
    # (12 notices for 6 jobs, staging-probes/S3-engine/before.txt).
    assert [event.event_type for event in staged] == ["plan_requires_review"]
    for event in staged:
        payload = json.dumps([event.title, event.body, event.template_params, event.metadata], ensure_ascii=False)
        assert NAME not in payload and "Zaynab" not in payload
        for lang in ("en", "ru", "uz", "uz-cyrl"):
            assert "Zaynab" not in "".join(render(event.template_key, lang, event.template_params))


def test_every_notice_opens_the_job_it_announces(staged):
    for event in staged:
        link = build_deep_link(
            event.reference_type, event.reference_id, event.patient_id,
            **({"reference_key": getattr(event, "reference_key", None)} if "reference_key" in build_deep_link.__code__.co_varnames else {}),
        )
        assert link == "/plans/jobs/6f1c2a7e-0000-4000-8000-000000000001", link
