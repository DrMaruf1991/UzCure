"""The Patient read may only augment the exact approved persisted slot."""

from copy import deepcopy
from types import SimpleNamespace

import pytest

from app.api.endpoints.plans import _approved_exercise_extensions


def _subject():
    plan = SimpleNamespace(id=9, clinic_id=4, is_approved=True)
    row = SimpleNamespace(
        plan_id=9,
        clinic_id=4,
        phase_number=7,
        sort_order=701,
        exercise_name="Repeated name",
        exercise_id="RIGHT_002",
    )
    raw = {
        "phases": [
            {
                "phase_number": 2,
                "exercises": [{"name": "Repeated name", "monitoring": "Other phase"}],
            },
            {
                "phase_number": 7,
                "exercises": [
                    {"name": "Repeated name", "monitoring": "First identity"},
                    {
                        "name": "Repeated name",
                        "exercise_id": "RIGHT_002",
                        "monitoring": "Second identity",
                        "rest_seconds": 0,
                        "regression": "",
                        "notes": None,
                        "video_url": "https://unapproved.invalid/video",
                        "sets": 99,
                        "__meta": {"private": True},
                    },
                ],
            },
        ]
    }
    return plan, row, raw


def test_nonsequential_phase_same_name_uses_exact_ordinal_and_preserves_empty_zero():
    plan, row, raw = _subject()
    assert _approved_exercise_extensions(plan, row, raw) == {
        "monitoring": "Second identity",
        "rest_seconds": 0,
        "regression": "",
        "notes": None,
    }


@pytest.mark.parametrize(
    "change", ["plan", "clinic", "approval", "name", "id", "ordinal", "no_phase", "duplicate_phase"]
)
def test_inconsistent_raw_identity_never_borrows_another_movements_prescription(change):
    plan, row, raw = _subject()
    if change == "plan":
        row.plan_id = 10
    elif change == "clinic":
        row.clinic_id = 5
    elif change == "approval":
        plan.is_approved = False
    elif change == "name":
        row.exercise_name = "Renamed"
    elif change == "id":
        row.exercise_id = "OTHER_999"
    elif change == "ordinal":
        row.sort_order = 0
    elif change == "no_phase":
        row.phase_number = None
    elif change == "duplicate_phase":
        raw["phases"].append(deepcopy(raw["phases"][1]))
    assert _approved_exercise_extensions(plan, row, raw) == {}
