"""HX F-G09/F-G12/H2-2.4 (delivery half): the patient's delivery notice is written
in the delivery's own transaction, so it is never lost.

Root: api/routes.deliver_plan -> _after_plan_delivery (routes.py:1953-2004 before
this wave) sent plan_delivered / plan_revised / drug_interaction_warning AFTER
plan_writer._mark_delivered_sync had committed the delivery, in a separate
commit whose failure was swallowed, and skipped it on every replay. A process
that stopped, or a notice write that failed, between the two commits delivered
the plan with no notice and no path left to send one: a retry is a replay.

The notices are now staged (notification_router.notify, own_transaction=False)
inside _mark_delivered_sync before its commit: delivered and noticed together,
or neither.
"""

from __future__ import annotations

import inspect

from app.features.plan_generation.api import routes
from app.features.plan_generation.infrastructure import plan_writer as pw


def _recording_notify(monkeypatch):
    from app.services import notification_router

    calls: list[tuple[str, dict]] = []

    def notify(db, event_type, **kw):
        calls.append((event_type, kw))
        return {}

    monkeypatch.setattr(notification_router, "notify", notify)
    return calls


def test_the_route_sends_no_notice_after_the_commit():
    # The route has no post-commit step at all any more: its last one provisioned the
    # generic medication teach-back quiz (F-05, removed). Nothing is sent after the commit.
    assert not hasattr(routes, "_after_plan_delivery")
    for handler in (routes.deliver_plan, routes.approve_activate_plan_job):
        source = inspect.getsource(handler)
        assert "notify(" not in source and "provision_for_patient" not in source


def test_the_writer_stages_the_notices_in_the_delivery_transaction(monkeypatch):
    calls = _recording_notify(monkeypatch)
    writer = pw.SqlPlanWriter.__new__(pw.SqlPlanWriter)
    writer._db = object()
    ai_raw = {"drug_interactions": [{"title": "Warfarin + aspirin", "severity": "Block"},
                                    {"title": "Paracetamol", "severity": "OK"}]}
    writer._stage_delivery_notices(plan_id=5, patient_id=42, is_revision=False, ai_raw=ai_raw)
    assert [c[0] for c in calls] == ["plan_delivered", "drug_interaction_warning"]
    assert all(kw["own_transaction"] is False for _, kw in calls)
    assert calls[0][1]["reference_id"] == 5 and calls[0][1]["patient_id"] == 42
    assert calls[1][1]["template_params"] == {"drugs": "Warfarin + aspirin"}

    calls.clear()
    writer._stage_delivery_notices(plan_id=6, patient_id=42, is_revision=True, ai_raw={})
    assert [c[0] for c in calls] == ["plan_revised"]


def test_the_notices_are_staged_before_the_delivery_commits():
    source = inspect.getsource(pw.SqlPlanWriter._mark_delivered_sync)
    staged = source.index("self._stage_delivery_notices(")
    assert staged < source.index("self._finish_write()")
