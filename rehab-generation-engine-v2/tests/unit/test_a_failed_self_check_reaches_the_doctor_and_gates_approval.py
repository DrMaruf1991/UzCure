"""A plan that declares itself non-compliant says so where the doctor reads (C6-1).

`_outcome_to_result` computed `__meta.self_check`, and on failure appended
`plan_self_check_failed` to `__meta.escalation_reasons` only. The API and the
job list read the TOP-LEVEL `escalation_level` / `escalation_reasons`
(`api/routes.py` job views, `job_repo` list projection), which stayed
"routine" and empty, and approval never looked at the self-check at all. The
escalation therefore reached nobody (audit probe C6-1).

Now the top-level fields carry it, and approval waits for the doctor's recorded
review of the failed self-check, by the same edit-flag pattern as every other
review gate. The plan itself is still delivered: a meta-check never withholds
clinical content.
"""

from __future__ import annotations

import asyncio
from copy import deepcopy

from app.features.plan_generation.application.approval_use_case import (
    SELF_CHECK_REVIEW_FLAG,
    EditPlanUseCase,
    self_check_awaiting_doctor,
)
from app.features.plan_generation.jobs import worker
from tests.unit.test_a_plan_without_exercises_is_never_approved import _complete
from tests.unit.test_approval_binds_the_reviewed_revision_and_answers_media import _CurrentRepo, _Writer
from tests.unit.test_generate_broadly_warn_precisely import _CurrentEditRepo, _edit
from tests.unit.test_source_preparation_review_gate import _approve, _withheld_plan


FAILED = {"ok": False, "violations": [{"code": "language_inconsistent", "detail": ["x"]}], "checked": ["language"]}


def test_a_failed_self_check_is_on_the_fields_the_api_reads(monkeypatch):
    from tests.features.plan_generation.jobs.test_worker import _good_outcome

    monkeypatch.setattr(worker, "_self_check", lambda meta: deepcopy(FAILED))
    result = worker._outcome_to_result(_good_outcome())
    codes = [r.get("code") for r in result["escalation_reasons"]]
    assert "plan_self_check_failed" in codes
    assert result["escalation_level"] != "routine"
    assert result["escalation_reasons"] == result["__meta"]["escalation_reasons"]
    assert result["escalation_level"] == result["__meta"]["escalation_level"]


def test_a_passing_self_check_adds_nothing(monkeypatch):
    from tests.features.plan_generation.jobs.test_worker import _good_outcome

    result = worker._outcome_to_result(_good_outcome())
    assert "plan_self_check_failed" not in [r.get("code") for r in result["escalation_reasons"]]


def _failed_plan() -> dict:
    # The schema-complete plan the source-preparation gate tests edit, with
    # only this gate's condition: no withheld source text, a failed self-check.
    plan = _withheld_plan()
    plan["__meta"]["safety"].pop("source_preparation_notices")
    plan["__meta"]["self_check"] = deepcopy(FAILED)
    return plan


def test_a_failed_self_check_is_engine_telemetry_never_an_approval_gate():
    """REWRITTEN 2026-10-11 (root G-B, owner rule: self-check -> engine-side
    telemetry, never a doctor task). The plan's failed self-check stays on the
    record and in the doctor's read; approval no longer refuses with
    SELF_CHECK_UNREVIEWED (it refused staging hip 092c21f0, tka 8b29f360 and
    stroke bdd24020, where the 'failure' was the engine comparing the English
    master with the requested locale - root L2)."""
    repo, writer = _CurrentRepo(_failed_plan()), _Writer()
    assert self_check_awaiting_doctor(repo.rec.result) == ["language_inconsistent"]
    assert _approve(repo, writer).status == "approved"
    assert repo.rec.result["__meta"]["self_check"]["ok"] is False


def test_the_doctors_review_is_recorded_and_then_approval_proceeds():
    repo, writer = _CurrentEditRepo(_failed_plan()), _Writer()
    edited = deepcopy(repo.rec.result)
    edited.pop("__meta")
    edited["plan_metadata"][SELF_CHECK_REVIEW_FLAG] = True
    out = asyncio.run(EditPlanUseCase(repo).execute(_edit(edited, repo)))
    stored = repo.updated
    review = stored["__meta"]["self_check_review"]
    assert review["state"] == "REVIEWED" and review["revision"] == out.edit_count
    assert review["violations"] == ["language_inconsistent"]
    assert SELF_CHECK_REVIEW_FLAG not in stored["plan_metadata"]
    assert stored["__meta"]["self_check"]["ok"] is False, "the server's record is untouched"
    assert self_check_awaiting_doctor(stored) == []
    assert _approve(repo, writer).status == "approved"


def test_a_client_cannot_mark_the_review_by_writing_meta():
    repo = _CurrentEditRepo(_failed_plan())
    edited = deepcopy(repo.rec.result)
    edited["__meta"]["self_check_review"] = {"state": "REVIEWED"}
    asyncio.run(EditPlanUseCase(repo).execute(_edit(edited, repo)))
    assert self_check_awaiting_doctor(repo.updated) == ["language_inconsistent"]


def test_a_plan_whose_self_check_passed_is_not_gated():
    assert self_check_awaiting_doctor(_complete()) == []
