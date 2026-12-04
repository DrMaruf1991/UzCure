from types import SimpleNamespace

import pytest

from app.scripts.check_canonical_registry_integrity import inspect_registry


def fixture():
    row = SimpleNamespace(
        exercise_id="CANONICAL_1",
        is_active=True,
        approval_status="approved",
        display_name={"en": "Walking", "ru": "Ходьба", "uz-Latn": "Yurish", "uz-Cyrl": "Юриш"},
        video_url="https://assets.example.test/walking.mp4",
        video_status="verified",
    )
    return (
        [row],
        [{"ExerciseID": "CANONICAL_1"}],
        [{"ExerciseID": "CANONICAL_1", "BlobPath": "walking.mp4"}],
        "https://assets.example.test",
    )


def test_complete_catalogue_passes():
    assert inspect_registry(*fixture())["pass"]


def test_missing_exercise_is_not_hidden_by_an_equal_count_of_other_rows():
    rows, source, media, base = fixture()
    rows[0].exercise_id = "WRONG_ID"
    result = inspect_registry(rows, source, media, base)
    assert not result["pass"]
    assert {"missing_exercise", "orphan_video_mapping"} <= {e["kind"] for e in result["errors"]}


@pytest.mark.parametrize("language", ["en", "ru", "uz-Latn", "uz-Cyrl"])
def test_each_missing_translation_blocks_integrity(language):
    args = fixture()
    del args[0][0].display_name[language]
    assert not inspect_registry(*args)["pass"]


def test_wrong_exercise_video_mapping_fails_even_when_counts_match():
    args = fixture()
    args[0][0].video_url = "https://assets.example.test/other.mp4"
    assert not inspect_registry(*args)["pass"]


def test_unverified_video_cannot_pass_as_available():
    args = fixture()
    args[0][0].video_status = "placeholder"
    assert not inspect_registry(*args)["pass"]


def test_an_exercise_without_a_manifest_video_is_not_forced_to_have_one():
    rows, source, media, base = fixture()
    rows[0].video_url = None
    rows[0].video_status = "not_required"
    assert inspect_registry(rows, source, [], base)["pass"]


def test_duplicate_manifest_identity_fails():
    rows, source, media, base = fixture()
    assert not inspect_registry(rows, source + source, media, base)["pass"]


def test_additional_doctor_catalogue_rows_are_not_deleted_or_rejected():
    rows, source, media, base = fixture()
    rows.append(
        SimpleNamespace(exercise_id="DOCTOR_ADDITION", video_status="not_required", video_url=None)
    )
    assert inspect_registry(rows, source, media, base)["pass"]


def _named(exercise_id, name, specialty, level):
    row = fixture()[0][0]
    return SimpleNamespace(**{**vars(row), "exercise_id": exercise_id, "canonical_name": name,
                              "specialty": specialty, "safety_level": level})


def test_an_unreviewed_same_specialty_safety_conflict_fails_the_deploy():
    """RC-031: a conflict a raw writer slipped past the model's flush guard."""
    rows = [_named("CANONICAL_1", "Walking", "msk", "low"), _named("CANONICAL_2", "walking", "msk", "high")]
    base = fixture()
    result = inspect_registry(rows, base[1], base[2], base[3])
    kinds = [e["kind"] for e in result["errors"]]
    assert "registry_identity_conflict_unreviewed" in kinds
    assert result["identity_conflict_groups_withheld"] == 1 and result["identity_conflict_rows_withheld"] == 2


def test_the_reviewed_conflicts_awaiting_clinicians_are_counted_not_failed():
    rows = [_named("SPINE_DEAD_BUG_001", "Dead Bug Exercise", "msk", "low"),
            _named("SPINE_LBP_DEAD_BUG_001", "Dead Bug Exercise", "msk", "very_low")]
    result = inspect_registry(rows, [], [], fixture()[3])
    assert not [e for e in result["errors"] if e["kind"] == "registry_identity_conflict_unreviewed"]
    assert result["identity_conflict_rows_withheld"] == 2


def test_a_video_address_from_no_reviewed_source_fails_the_deploy():
    """2026-10-09: the admin seed wrote 233 addresses from the hardcoded video
    registry onto a copy of live staging; none was in the reviewed manifest."""
    rows, source, media, base = fixture()
    stray = SimpleNamespace(**{**vars(rows[0]), "exercise_id": "NOT_IN_MANIFEST_1",
                               "video_url": "https://assets.example.test/elsewhere.mp4",
                               "video_status": "placeholder", "video_content_review": None})
    result = inspect_registry([*rows, stray], source, media, base)
    assert {"kind": "video_address_without_reviewed_source", "id": "NOT_IN_MANIFEST_1"} in result["errors"]
    # The reviewed manifest row itself passes.
    assert not [e for e in inspect_registry(rows, source, media, base)["errors"]
                if e["kind"] == "video_address_without_reviewed_source"]
