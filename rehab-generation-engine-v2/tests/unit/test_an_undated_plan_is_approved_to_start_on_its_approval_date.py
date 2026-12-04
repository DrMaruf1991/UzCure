"""PL-8, approval side: a plan approved without a doctor-set start date starts on the approval date.

Decided (ledger/decisions.md, PL-8): the approval date is the default, shown and
editable before and after approval; a doctor-set date always wins; the engine
never infers a start date from the case. The writer side is 6bd8b10
(tests/unit/test_an_undated_plan_starts_on_its_approval_date.py).

Root on the approval side: approval_use_case._blank_required_leaves listed
`plan_metadata.start_date` as required content, so ApprovePlanUseCase refused
every undated plan (start_date was NULL on 20/20 engine plans, R22) and the
default the writer applies could never be reached.
"""

from __future__ import annotations

import asyncio
from datetime import datetime, timezone

from app.core.clinic_time import clinic_date_of
from app.features.plan_generation.application.approval_use_case import (
    ApprovePlanUseCase,
    _blank_required_leaves,
)
from tests.unit.test_approval_binds_the_reviewed_revision_and_answers_media import (
    ACK,
    _decision,
    _plan,
    _CurrentRepo,
    _Writer,
)


def _undated() -> dict:
    plan = _plan(video_url="https://v/x.mp4")
    plan["plan_metadata"].pop("start_date")
    return plan


def test_a_blank_start_date_is_not_required_content():
    assert "plan_metadata.start_date" not in _blank_required_leaves(_undated())


def test_an_undated_plan_is_approved_to_start_on_the_approval_date():
    repo, writer = _CurrentRepo(_undated()), _Writer()
    out = asyncio.run(
        ApprovePlanUseCase(repo, writer).execute(_decision(repo, finding_dispositions=ACK, expected_edit_count=2))
    )
    assert out.status == "approved"
    today = clinic_date_of(datetime.now(timezone.utc)).isoformat()
    assert writer.written["plan_metadata"]["start_date"] == today
    # Shown after approval: the job's own copy carries the date, not an edit.
    assert repo.updated["plan_metadata"]["start_date"] == today
    assert repo.rec.edit_count == 2
    record = writer.written["__meta"]["start_date_default"]
    assert record == {"rule": "approval_date", "date": today, "doctor_id": 1}


def test_a_doctor_set_date_always_wins():
    repo, writer = _CurrentRepo(_plan(video_url="https://v/x.mp4")), _Writer()
    asyncio.run(
        ApprovePlanUseCase(repo, writer).execute(_decision(repo, finding_dispositions=ACK, expected_edit_count=2))
    )
    assert writer.written["plan_metadata"]["start_date"] == "2026-09-21"
    assert "start_date_default" not in writer.written["__meta"]


def test_the_review_screen_is_told_the_default_before_approval():
    from app.features.plan_generation.api.routes import _clinical_result_view

    view = _clinical_result_view(_undated())
    today = clinic_date_of(datetime.now(timezone.utc)).isoformat()
    assert view["start_date_default"] == {"rule": "approval_date", "date": today, "editable": True}
    assert "start_date_default" not in _clinical_result_view(_plan(video_url="https://v/x.mp4"))


def test_an_edit_echoing_the_default_back_never_stores_it():
    from app.features.plan_generation.application.approval_use_case import READ_PROJECTION_KEYS

    assert "start_date_default" in READ_PROJECTION_KEYS
    stale = {**_plan(video_url="https://v/x.mp4"), "start_date_default": {"rule": "approval_date"}}
    from app.features.plan_generation.api.routes import _clinical_result_view

    assert "start_date_default" not in _clinical_result_view(stale)
