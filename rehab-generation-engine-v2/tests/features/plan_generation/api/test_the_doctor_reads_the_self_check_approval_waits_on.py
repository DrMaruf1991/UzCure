"""The doctor can read the self-check that approval waits on (gap 5, v2-api-contract).

Before: approval refuses a plan whose `__meta.self_check` failed until the doctor
records a review (approval_use_case.self_check_awaiting_doctor), but every doctor
read dropped `__meta.self_check` (api/routes._META_GENERATION_RECORD, popped in
_meta_for_doctor). The screen could not show which check failed or where, only
the count in the `plan_self_check_failed` escalation.

After: the read carries a doctor-safe projection, `__meta.self_check` =
{ok, checked, violations: [{code, paths, words}], awaiting_doctor: [codes]}, with no
operator diagnostic prose (`detail`). `awaiting_doctor` is exactly what approval
refuses with (details.violations of reason SELF_CHECK_UNREVIEWED).
"""

from __future__ import annotations

import pytest

from tests.features.plan_generation.api import review_route_harness as harness
from tests.features.plan_generation.api.current_plan_fixture import review_fields

DIAGNOSTIC = ["wrong-script fields: phases.0.goal", "mixed-script words: амaliy"]


def _failed_self_check_plan():
    body = harness.plan()
    body["__meta"]["self_check"] = {
        "ok": False,
        "violations": [{"code": "language_inconsistent", "detail": DIAGNOSTIC}],
        "checked": ["language"],
    }
    body["__meta"]["language"] = {
        "field_script_mismatches": ["phases.0.goal"],
        "field_language_mismatches": ["phases.0.exercises.0.name"],
        "foreign_prose_words": [],
        "mixed_script_words": ["амaliy"],
        "consistent": False,
        "mismatches": DIAGNOSTIC,
    }
    return body


@pytest.fixture
def api(monkeypatch):
    client, factory = harness.build(monkeypatch)
    from tests.features.plan_generation.contract.synthetic_presentations import current_presentations
    harness.add_job(factory, job_id="checked", result=current_presentations(_failed_self_check_plan()))
    return client


def _read(client):
    return client.get("/api/plans/jobs/checked").json()


def _approve(client, job):
    return client.post(
        "/api/plans/jobs/checked/approve",
        json={"expected_edit_count": job["edit_count"], "finding_dispositions": harness.dispositions_for(job),
              **review_fields(client, "checked")},
    )


def test_the_doctor_reads_which_self_check_failed_and_where(api):
    projection = _read(api)["result"]["__meta"]["self_check"]
    assert projection == {
        "ok": False,
        "checked": ["language"],
        "violations": [
            {
                "code": "language_inconsistent",
                "paths": ["phases.0.goal", "phases.0.exercises.0.name"],
                "words": ["амaliy"],
            }
        ],
        "awaiting_doctor": ["language_inconsistent"],
    }


def test_the_read_carries_no_operator_diagnostic(api):
    text = str(_read(api)["result"]["__meta"]["self_check"])
    assert "wrong-script fields" not in text and "detail" not in text


def test_a_failed_self_check_is_engine_telemetry_never_an_approval_gate(api):
    """REWRITTEN 2026-10-11 (root G-B, owner rule: engine process states are
    never doctor tasks). The self-check judges the ENGINE's own output; it
    refused 3 of 4 staging plans (092c21f0, 8b29f360, bdd24020) as
    SELF_CHECK_UNREVIEWED. The read still states what failed and where; the
    decision queue carries no self-check task and approval proceeds."""
    job = _read(api)
    assert job["result"]["__meta"]["self_check"]["violations"]
    assert not [item for item in job["review"]["decision_queue"] if "SELF_CHECK" in item["code"]]
    response = _approve(api, job)
    assert response.status_code == 201, response.text


def test_once_reviewed_the_read_awaits_nothing_and_approval_proceeds(api):
    job = _read(api)
    edited = dict(job["result"])
    edited["plan_metadata"] = {**edited["plan_metadata"], "self_check_reviewed": True}
    saved = api.post("/api/plans/jobs/checked/edit", json={"edited_result": edited, "expected_edit_count": job["edit_count"],
                                                           **review_fields(api, "checked", editing=True)})
    assert saved.status_code == 200, saved.text
    job = _read(api)
    projection = job["result"]["__meta"]["self_check"]
    assert projection["awaiting_doctor"] == []
    # The finding stays visible after the review: it is the record, not the gate.
    assert [v["code"] for v in projection["violations"]] == ["language_inconsistent"]
    approved = _approve(api, job)
    assert approved.status_code == 201, approved.text


def test_a_passing_self_check_reads_as_passing():
    from app.features.plan_generation.api.routes import operator_free_result

    body = harness.plan()
    body["__meta"]["self_check"] = {"ok": True, "violations": [], "checked": ["language"]}
    assert operator_free_result(body)["__meta"]["self_check"] == {
        "ok": True, "checked": ["language"], "violations": [], "awaiting_doctor": [],
    }
