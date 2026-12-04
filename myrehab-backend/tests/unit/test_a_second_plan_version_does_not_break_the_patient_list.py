"""A patient with a second plan still gets their plan list.

`rehab_plans.version_number` is a Float, and every new version adds 0.1
(`plan_writer._next_version`, `RehabPlan.create_new_version`), so a second
plan is 1.1. `PatientPlanItem.version_number` was `Optional[int]`, and
GET /api/plans/patient/{id} answered 500 for every patient with more than one
plan: Patient 360 said "We could not load the patient chart" (found by P3-T10's
local-stack spec). A whole version still leaves as an integer, so a client that
reads it as one sees no change.
"""

from __future__ import annotations

import json

from app.schemas.plan import PatientPlanItem


def test_a_fractional_version_is_accepted_and_kept():
    item = PatientPlanItem.model_validate({"plan_id": 7, "version_number": 1.1})
    assert item.version_number == 1.1
    assert json.loads(item.model_dump_json())["version_number"] == 1.1


def test_a_whole_version_still_leaves_as_an_integer():
    item = PatientPlanItem.model_validate({"plan_id": 7, "version_number": 1.0})
    assert json.loads(item.model_dump_json())["version_number"] == 1
    assert '"version_number":1,' in item.model_dump_json()
