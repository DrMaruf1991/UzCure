"""Phase identifiers are not zero-based array positions."""

import copy

import pytest

from app.features.plan_generation.application.media_binding import rebind_positional_metadata
from app.features.plan_generation.infrastructure.plan_writer import _build_provenance_resolver


def fixture(numbers):
    return {
        "phases": [
            {
                "phase_number": number,
                "goal": f"Goal {index}",
                "exercises": [{"name": f"Movement {index}", "reps": index + 5}],
            }
            for index, number in enumerate(numbers)
        ],
        "__meta": {
            "exercise_provenance": [
                {
                    "phase_number": number,
                    "index": 0,
                    "name": f"Movement {index}",
                    "exercise_id": f"EX_{index}",
                }
                for index, number in enumerate(numbers)
            ]
        },
    }


def resolved(plan):
    resolver = _build_provenance_resolver(plan)
    return [
        resolver(phase.get("phase_number", index + 1), 0, phase["exercises"][0])
        for index, phase in enumerate(plan["phases"])
    ]


@pytest.mark.parametrize("numbers", [(1, 3), (3, 1), (2, 4)])
def test_nonsequential_phase_identity_survives_nonexercise_edit(numbers):
    original = fixture(numbers)
    edited = copy.deepcopy(original)
    edited["phases"][0]["goal"] = "Edited goal only"
    rebind_positional_metadata(original, edited)
    assert resolved(edited) == ["EX_0", "EX_1"]
    assert [phase["phase_number"] for phase in edited["phases"]] == list(numbers)
    assert edited["phases"][1] == original["phases"][1]


def test_sidecar_records_target_actual_phase_number_after_renumbering():
    original = fixture((1, 3))
    edited = copy.deepcopy(original)
    edited["phases"][0]["phase_number"] = 4
    edited["phases"][1]["phase_number"] = 7
    rebind_positional_metadata(original, edited)
    assert resolved(edited) == ["EX_0", "EX_1"]
    assert [entry["phase_number"] for entry in edited["__meta"]["exercise_provenance"]] == [4, 7]


@pytest.mark.parametrize("duplicate_at", ["original", "edited"])
def test_ambiguous_duplicate_phase_numbers_cannot_borrow_provenance(duplicate_at):
    original = fixture((1, 1) if duplicate_at == "original" else (1, 2))
    edited = copy.deepcopy(original)
    if duplicate_at == "edited":
        edited["phases"][1]["phase_number"] = 1
    rebind_positional_metadata(original, edited)
    assert edited["__meta"]["exercise_provenance"] == []
    assert resolved(edited) == ["", ""]


def test_legacy_missing_phase_numbers_retain_positional_identity():
    original = fixture((1, 2))
    for phase in original["phases"]:
        phase.pop("phase_number")
    edited = copy.deepcopy(original)
    rebind_positional_metadata(original, edited)
    assert resolved(edited) == ["EX_0", "EX_1"]


def bound_fixture():
    plan = fixture((1, 2))
    plan["__meta"]["safety"] = {"media_bindings": []}
    for index, phase in enumerate(plan["phases"]):
        url = f"https://catalog.example/{index}.mp4"
        phase["exercises"][0].update(video_url=url, has_video=True, media_state="available")
        plan["__meta"]["safety"]["media_bindings"].append(
            {
                "claim_path": f"phases.{index}.exercises.0",
                "registry_id": f"EX_{index}",
                "media_state": "BOUND",
                "video": url,
            }
        )
    return plan


@pytest.mark.parametrize("operation", ["cross_phase", "delete_first_phase"])
def test_global_unique_exact_survivor_keeps_identity_and_bound_video(operation):
    original = bound_fixture()
    edited = copy.deepcopy(original)
    if operation == "cross_phase":
        edited["phases"][0]["exercises"].append(edited["phases"][1]["exercises"].pop())
        edited["phases"][1]["exercises"].append({"name": "New movement", "reps": 3})
        target = "phases.0.exercises.1"
    else:
        edited["phases"].pop(0)
        target = "phases.0.exercises.0"
    rebind_positional_metadata(original, edited)
    resolver = _build_provenance_resolver(edited)
    row = edited["phases"][0]["exercises"][-1]
    assert (
        resolver(
            edited["phases"][0]["phase_number"], len(edited["phases"][0]["exercises"]) - 1, row
        )
        == "EX_1"
    )
    binding = next(
        item
        for item in edited["__meta"]["safety"]["media_bindings"]
        if item["claim_path"] == target
    )
    assert binding["media_state"] == "BOUND"
    assert binding["registry_id"] == "EX_1"
    assert row["video_url"] == binding["video"] == "https://catalog.example/1.mp4"


def test_changed_cross_phase_survivor_reopens_old_bound_url_without_guessing_identity():
    original = bound_fixture()
    edited = copy.deepcopy(original)
    moved = edited["phases"][1]["exercises"].pop()
    moved.update(name="Changed movement", reps=12)
    edited["phases"][0]["exercises"].append(moved)
    edited["phases"][1]["exercises"].append({"name": "Other movement", "reps": 3})
    rebind_positional_metadata(original, edited)
    assert _build_provenance_resolver(edited)(1, 1, moved) == ""
    assert moved["video_url"] == ""
    question = next(
        item
        for item in edited["__meta"]["safety"]["media_bindings"]
        if item["claim_path"] == "phases.0.exercises.1"
    )
    assert question["media_state"] == "DOCTOR_MAY_ADD"
    assert question["repreview_url"] == "https://catalog.example/1.mp4"
    assert not question.get("registry_id")


def test_conflicting_identical_exercises_across_old_phases_have_no_guessed_registry():
    original = bound_fixture()
    original["phases"][1]["exercises"][0].update(name="Movement 0", reps=5)
    original["__meta"]["exercise_provenance"][1]["name"] = "Movement 0"
    edited = copy.deepcopy(original)
    edited["phases"].pop(0)
    rebind_positional_metadata(original, edited)
    assert resolved(edited) == [""]
    row = edited["phases"][0]["exercises"][0]
    assert row["video_url"] == ""
    question = edited["__meta"]["safety"]["media_bindings"][0]
    assert question["media_state"] == "DOCTOR_MAY_ADD"
    assert question["repreview_url"] == "https://catalog.example/1.mp4"


def test_new_cross_phase_duplicate_copies_both_require_media_review():
    original = bound_fixture()
    edited = copy.deepcopy(original)
    edited["phases"][1]["exercises"].append(copy.deepcopy(edited["phases"][0]["exercises"][0]))
    rebind_positional_metadata(original, edited)
    resolver = _build_provenance_resolver(edited)
    assert resolver(1, 0, edited["phases"][0]["exercises"][0]) == ""
    assert resolver(2, 0, edited["phases"][1]["exercises"][0]) == "EX_1"
    assert resolver(2, 1, edited["phases"][1]["exercises"][1]) == ""
    pending = [
        item
        for item in edited["__meta"]["safety"]["media_bindings"]
        if item["media_state"] == "DOCTOR_MAY_ADD"
    ]
    assert {item["claim_path"] for item in pending} == {
        "phases.0.exercises.0",
        "phases.1.exercises.1",
    }
    assert {item["repreview_url"] for item in pending} == {"https://catalog.example/0.mp4"}


def repeated_movement_fixture():
    plan = bound_fixture()
    for phase, entry in zip(plan["phases"], plan["__meta"]["exercise_provenance"]):
        phase["exercises"][0]["name"] = "Quad sets"
        entry["name"] = "Quad sets"
    return plan


def test_progressed_same_name_movement_keeps_identity_when_only_one_phase_dose_changes():
    original = repeated_movement_fixture()
    edited = copy.deepcopy(original)
    edited["phases"][0]["exercises"][0]["reps"] = 12
    rebind_positional_metadata(original, edited)
    assert resolved(edited) == ["EX_0", "EX_1"]
    assert [item["media_state"] for item in edited["__meta"]["safety"]["media_bindings"]] == [
        "BOUND",
        "BOUND",
    ]
    assert edited["phases"][0]["exercises"][0]["video_url"] == "https://catalog.example/0.mp4"


def test_deleted_first_and_moved_edited_second_same_name_has_no_guessed_identity():
    original = repeated_movement_fixture()
    edited = copy.deepcopy(original)
    moved = edited["phases"][1]["exercises"].pop()
    moved["reps"] = 12
    edited["phases"][0]["exercises"] = [moved]
    edited["phases"][1]["exercises"] = [{"name": "Other movement", "reps": 3}]
    rebind_positional_metadata(original, edited)
    assert resolved(edited) == ["", ""]
    assert not moved.get("video_url")


def spread_question_before_bound_fixture():
    original = bound_fixture()
    original["phases"][0]["exercises"][0].update(
        video_url="", has_video=False, media_state="unavailable"
    )
    original["__meta"]["safety"]["media_bindings"][0].update(
        media_state="DOCTOR_MAY_ADD", video=None
    )
    edited = copy.deepcopy(original)
    edited["phases"][0]["exercises"] = [
        {"name": "Uncertain new movement", "reps": 12, "video_url": "https://catalog.example/1.mp4"}
    ]
    edited["phases"][1]["exercises"] = [{"name": "Other movement", "reps": 3}]
    rebind_positional_metadata(original, edited)
    return edited


def test_uncertain_question_does_not_copy_an_unproven_registry_id():
    edited = spread_question_before_bound_fixture()
    assert all(
        not item.get("registry_id") and not item.get("video")
        for item in edited["__meta"]["safety"]["media_bindings"]
    )


def test_existing_spread_question_keeps_the_actual_dropped_bound_repreview_url():
    edited = spread_question_before_bound_fixture()
    pending = next(
        item
        for item in edited["__meta"]["safety"]["media_bindings"]
        if item["claim_path"] == "phases.0.exercises.0"
    )
    assert pending.get("repreview_url") == "https://catalog.example/1.mp4"
    assert not edited["phases"][0]["exercises"][0].get("video_url")
