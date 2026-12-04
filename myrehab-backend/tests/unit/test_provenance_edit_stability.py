"""Registry provenance must survive a doctor EDIT (delete / reorder an exercise).

ROOT bug: `to_api_dict()` strips exercise_id from the public phases, so the real
registry id is carried in a `__meta.exercise_provenance` sidecar keyed by
(phase_number, INDEX). A composer edit that deletes or reorders a mid-list
exercise shifts the surviving indices, so an index-only lookup at approve binds
each surviving exercise to the WRONG original id — a wrong persisted exercise_id
and, for an exercise with no backfilled video, a wrong registry video.

Exact content is reserved before unique-name edit matching. Rebound positions
are authoritative, including deliberately unresolved holes; legacy unique-name
lookup cannot steal another surviving exercise's identity.
"""

from __future__ import annotations

import copy
import pytest

from app.features.plan_generation.domain.entities import GeneratedPlan
from app.features.plan_generation.infrastructure.plan_writer import _build_provenance_resolver
from app.features.plan_generation.application.media_binding import rebind_positional_metadata


def _plan_with_three_registry_exercises() -> GeneratedPlan:
    return GeneratedPlan.model_validate(
        {
            "plan_metadata": {
                "patient_name": "X",
                "patient_id": "1",
                "diagnosis_short": "d",
                "start_date": "2026-07-16",
                "reward_day": "S",
                "post_discharge_cap_weeks": 4,
                "post_discharge_note": "n",
            },
            "verdict": "proceed",
            "decision": "proceed",
            "output_language": "en",
            "phases": [
                {
                    "phase_number": 1,
                    "phase_name": "P1",
                    "duration": "1w",
                    "goal": "g",
                    "exercises": [
                        {"name": "Quad sets", "exercise_id": "EX_A"},
                        {"name": "Heel slides", "exercise_id": "EX_B"},
                        {"name": "Straight leg raise", "exercise_id": "EX_C"},
                    ],
                }
            ],
            "diet_plan": {},
            "actions": {"approve_button": "a", "edit_button": "e", "reject_button": "r"},
        }
    )


def test_provenance_survives_mid_list_delete():
    """Doctor deletes the FIRST exercise; the two survivors must keep THEIR OWN
    registry ids (EX_B, EX_C) — not the index-shifted EX_A, EX_B."""
    plan = _plan_with_three_registry_exercises()
    result_json = {"__meta": {"exercise_provenance": plan.exercise_provenance()}}

    resolve = _build_provenance_resolver(result_json)
    # Edited public phases after deleting "Quad sets" (exercise_id already stripped
    # from the public shape, exactly as the composer round-trips it):
    edited = [{"name": "Heel slides"}, {"name": "Straight leg raise"}]
    assert resolve(1, 0, edited[0]) == "EX_B"
    assert resolve(1, 1, edited[1]) == "EX_C"


def test_provenance_survives_reorder():
    """Doctor reorders the exercises; each keeps its own id regardless of position."""
    plan = _plan_with_three_registry_exercises()
    result_json = {"__meta": {"exercise_provenance": plan.exercise_provenance()}}
    resolve = _build_provenance_resolver(result_json)
    # Reversed order:
    assert resolve(1, 0, {"name": "Straight leg raise"}) == "EX_C"
    assert resolve(1, 1, {"name": "Heel slides"}) == "EX_B"
    assert resolve(1, 2, {"name": "Quad sets"}) == "EX_A"


def test_appended_exercise_has_no_provenance_and_falls_through_to_invented():
    """A doctor-added (invented) exercise not in the sidecar resolves to '' so no
    borrowed registry video / contraindications are attached — the SAFE direction."""
    plan = _plan_with_three_registry_exercises()
    result_json = {"__meta": {"exercise_provenance": plan.exercise_provenance()}}
    resolve = _build_provenance_resolver(result_json)
    assert resolve(1, 3, {"name": "Doctor-added new exercise"}) == ""


def test_duplicate_names_consume_in_order():
    """Two same-name exercises map to distinct sidecar entries in order (not both
    to the first)."""
    result_json = {
        "__meta": {
            "exercise_provenance": [
                {"phase_number": 1, "index": 0, "name": "Bridge", "exercise_id": "EX_1"},
                {"phase_number": 1, "index": 1, "name": "Bridge", "exercise_id": "EX_2"},
            ]
        }
    }
    resolve = _build_provenance_resolver(result_json)
    assert resolve(1, 0, {"name": "Bridge"}) == "EX_1"
    assert resolve(1, 1, {"name": "Bridge"}) == "EX_2"


def test_rebound_same_name_exercises_keep_their_distinct_registry_ids():
    original = {
        "phases": [
            {
                "phase_number": 1,
                "exercises": [
                    {"name": "Bridge", "reps": 5},
                    {"name": "Bridge", "reps": 10},
                ],
            }
        ],
        "__meta": {
            "exercise_provenance": [
                {"phase_number": 1, "index": 0, "name": "Bridge", "exercise_id": "EX_1"},
                {"phase_number": 1, "index": 1, "name": "Bridge", "exercise_id": "EX_2"},
            ]
        },
    }
    edited = copy.deepcopy(original)
    edited["phases"][0]["exercises"].reverse()
    rebind_positional_metadata(original, edited)
    resolve = _build_provenance_resolver(edited)
    assert [
        resolve(1, index, row) for index, row in enumerate(edited["phases"][0]["exercises"])
    ] == ["EX_2", "EX_1"]


def test_renamed_exercise_cannot_borrow_named_provenance_by_old_position():
    result = {
        "__meta": {
            "exercise_provenance": [
                {"phase_number": 1, "index": 0, "name": "Bridge", "exercise_id": "EX_1"},
            ]
        }
    }
    assert _build_provenance_resolver(result)(1, 0, {"name": "Different movement"}) == ""


def test_legacy_nameless_provenance_keeps_its_position_contract():
    result = {
        "__meta": {
            "exercise_provenance": [
                {"phase_number": 1, "index": 0, "exercise_id": "EX_1"},
            ]
        }
    }
    assert _build_provenance_resolver(result)(1, 0, {"name": "Legacy movement"}) == "EX_1"


def test_registry_identity_is_consumed_once_across_index_and_name_paths():
    result = {
        "__meta": {
            "exercise_provenance": [
                {"phase_number": 1, "index": 0, "name": "Bridge", "exercise_id": "EX_1"},
            ]
        }
    }
    resolve = _build_provenance_resolver(result)
    assert resolve(1, 0, {"name": "Bridge"}) == "EX_1"
    assert resolve(1, 1, {"name": "Bridge"}) == ""


@pytest.mark.parametrize(
    "operation,expected",
    [("edit_first", ["", "EX_2"]), ("delete_first", ["EX_2"]), ("delete_second", ["EX_1"])],
)
def test_same_name_changed_or_deleted_row_never_steals_survivor_identity(operation, expected):
    original = {
        "phases": [
            {
                "phase_number": 1,
                "exercises": [{"name": "Bridge", "reps": 5}, {"name": "Bridge", "reps": 10}],
            }
        ],
        "__meta": {
            "exercise_provenance": [
                {"phase_number": 1, "index": 0, "name": "Bridge", "exercise_id": "EX_1"},
                {"phase_number": 1, "index": 1, "name": "Bridge", "exercise_id": "EX_2"},
            ]
        },
    }
    edited = copy.deepcopy(original)
    rows = edited["phases"][0]["exercises"]
    if operation == "edit_first":
        rows[0]["reps"] = 7
    else:
        rows.pop(0 if operation == "delete_first" else 1)
    rebind_positional_metadata(original, edited)
    resolve = _build_provenance_resolver(edited)
    assert [resolve(1, i, row) for i, row in enumerate(rows)] == expected


def test_ambiguous_changed_registry_video_requires_review_instead_of_relabeling_doctor_added():
    original = {
        "phases": [
            {
                "phase_number": 1,
                "exercises": [
                    {"name": "Bridge", "reps": 5, "video_url": "https://catalog.example/a.mp4"},
                    {"name": "Bridge", "reps": 10, "video_url": "https://catalog.example/b.mp4"},
                ],
            }
        ],
        "__meta": {
            "exercise_provenance": [
                {"phase_number": 1, "index": i, "name": "Bridge", "exercise_id": f"EX_{i + 1}"}
                for i in range(2)
            ],
            "safety": {
                "media_bindings": [
                    {
                        "claim_path": f"phases.0.exercises.{i}",
                        "media_state": "BOUND",
                        "registry_id": f"EX_{i + 1}",
                        "video": f"https://catalog.example/{letter}.mp4",
                    }
                    for i, letter in enumerate(["a", "b"])
                ]
            },
        },
    }
    edited = copy.deepcopy(original)
    edited["phases"][0]["exercises"][0]["reps"] = 7
    rebind_positional_metadata(original, edited)
    first, second = edited["phases"][0]["exercises"]
    assert not first.get("video_url")
    assert second["video_url"] == "https://catalog.example/b.mp4"
    questions = edited["__meta"]["safety"]["media_bindings"]
    pending = next(row for row in questions if row["claim_path"] == "phases.0.exercises.0")
    assert pending["media_state"] == "DOCTOR_MAY_ADD"
    assert pending["repreview_url"] == "https://catalog.example/a.mp4"
    assert not pending.get("registry_id")
