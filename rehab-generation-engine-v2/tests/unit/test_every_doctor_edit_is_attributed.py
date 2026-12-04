"""Every doctor edit is attributed: who, when, which revision, and exactly what changed.

THE GAP (2026-09-26). `EditPlanUseCase` replaced the whole stored plan and
moved `edit_count`; the model's first draft is kept once (`original_result`),
but nothing recorded what each later edit changed, who made it or when. Two
doctors editing one draft, or one doctor editing it five times, left one
anonymous result. A reviewer could not answer "who removed this item, and
what did it say?".

The history is the SERVER's record, computed from the stored plan and the
submitted one, and kept in `__meta` (restored from storage on every edit, so a
client can neither forge nor erase it). A client-sent history is ignored.
"""

from __future__ import annotations

import asyncio
from copy import deepcopy

from app.features.plan_generation.application.approval_use_case import EditPlanUseCase
from app.features.plan_generation.domain import ApprovalDecision, ApprovalDecisionKind
from tests.features.plan_generation.api.current_plan_fixture import edit_fields
from tests.features.plan_generation.contract.synthetic_presentations import current_presentations
from tests.unit.test_candidate_delivery_path_edit import _Jobs, _plan


def _edit(stored, edited, *, doctor_id=9, doctor_name="Dr Test"):
    """As production edits: the stored plan has its English master and current
    presentations, and the edit names the English view and that master."""
    jobs = _Jobs(current_presentations(stored))
    asyncio.run(
        EditPlanUseCase(jobs).execute(
            ApprovalDecision(
                job_id="job-1",
                doctor_id=doctor_id,
                doctor_name=doctor_name,
                clinic_id=3,
                kind=ApprovalDecisionKind.EDIT,
                edited_result=edited,
                expected_edit_count=0,
                **edit_fields(jobs._job.result),
            )
        )
    )
    return jobs.written


def _stored():
    plan = _plan(
        uncertainty=["Discharge summary unavailable", "Bone density unknown", "Home layout unknown"],
    )
    plan["__meta"] = {"safety": {"pipeline": "three-layer"}}
    return plan


def _changes(written):
    history = written["__meta"]["edit_history"]
    assert len(history) == 1, history
    return history[0]


def test_an_edit_records_who_when_and_which_revision():
    stored = _stored()
    edited = deepcopy(stored)
    edited["uncertainty"][0] = "Discharge summary received and reviewed."
    entry = _changes(_edit(stored, edited))
    assert entry["doctor_id"] == 9
    assert entry["doctor_name"] == "Dr Test"
    assert entry["revision"] == 1
    assert entry["at"]


def test_a_changed_value_is_recorded_with_what_it_replaced():
    stored = _stored()
    edited = deepcopy(stored)
    edited["phases"][0]["exercises"][0]["sets"] = 4
    entry = _changes(_edit(stored, edited))
    assert {
        "op": "change",
        "path": "phases.0.exercises.0.sets",
        "before": stored["phases"][0]["exercises"][0]["sets"],
        "after": 4,
    } in entry["changes"], entry["changes"]


def test_a_deleted_item_is_recorded_as_one_removal_not_a_cascade_of_shifts():
    stored = _stored()
    edited = deepcopy(stored)
    del edited["uncertainty"][0]
    entry = _changes(_edit(stored, edited))
    assert entry["changes"] == [
        {"op": "remove", "path": "uncertainty.0", "before": "Discharge summary unavailable"}
    ], entry["changes"]


def test_an_added_item_is_recorded_as_one_addition():
    stored = _stored()
    edited = deepcopy(stored)
    edited["uncertainty"].append("Haemoglobin trend unknown")
    entry = _changes(_edit(stored, edited))
    assert entry["changes"] == [
        {"op": "add", "path": "uncertainty.3", "after": "Haemoglobin trend unknown"}
    ], entry["changes"]


def test_history_accumulates_and_a_client_cannot_forge_or_erase_it():
    stored = _stored()
    stored["__meta"]["edit_history"] = [
        {"revision": 1, "doctor_id": 5, "doctor_name": "Dr Earlier", "at": "2026-09-25T10:00:00+00:00",
         "changes": [{"op": "change", "path": "uncertainty.0", "before": "a", "after": "b"}]}
    ]
    edited = deepcopy(stored)
    edited["__meta"]["edit_history"] = []  # a client trying to erase it
    edited["uncertainty"][1] = "Bone density measured"
    written = _edit(stored, edited)
    history = written["__meta"]["edit_history"]
    assert [row["doctor_name"] for row in history] == ["Dr Earlier", "Dr Test"]


def test_the_servers_own_record_is_not_reported_as_a_doctor_change():
    stored = _stored()
    edited = deepcopy(stored)
    edited["__meta"] = {"anything": "the client sent"}
    edited["reassessment"] = [*stored["reassessment"], "Repeat the Berg Balance Scale at week 4"]
    entry = _changes(_edit(stored, edited))
    assert all(not change["path"].startswith("__meta") for change in entry["changes"])
    assert entry["changes"] == [
        {
            "op": "add",
            "path": f"reassessment.{len(stored['reassessment'])}",
            "after": "Repeat the Berg Balance Scale at week 4",
        }
    ]


def test_long_values_are_clipped_so_history_cannot_grow_without_bound():
    stored = _stored()
    edited = deepcopy(stored)
    edited["uncertainty"][0] = "x" * 5000
    change = _changes(_edit(stored, edited))["changes"][0]
    assert len(change["after"]) <= 1000
