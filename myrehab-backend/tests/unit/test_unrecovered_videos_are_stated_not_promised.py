"""An asset that does not exist is stated as unrecovered, never promised.

Live on staging, 30 Sep 2026: the shipped manifest mapped 1,014 videos; 55 of
its paths answered HTTP 404 on https://staging.uzcure.com/media/exercise-videos
(control 206), and the database correctly held those 55 as `unavailable` with
no URL. `inspect_registry` compared the manifest with the database, so the
deploy gate reported 55 `video_mapping_mismatch` on every staging rollout and
was bypassed by hand each time: a gate that is always red protects nothing.

The 55 now live in `exercise_video_unrecovered.csv` with the evidence. The gate
stays strict in both directions: an unrecovered asset marked playable fails,
and an exercise listed as both mapped and unrecovered fails.
"""

from types import SimpleNamespace

from app.scripts.check_canonical_registry_integrity import inspect_registry


def _rows():
    mapped = SimpleNamespace(
        exercise_id="MAPPED_1", is_active=True, approval_status="approved",
        display_name={"en": "Walking", "ru": "Ходьба", "uz-Latn": "Yurish", "uz-Cyrl": "Юриш"},
        video_url="https://assets.example.test/walking.mp4", video_status="verified",
    )
    lost = SimpleNamespace(
        exercise_id="LOST_1", is_active=True, approval_status="approved",
        display_name={"en": "Breathing", "ru": "Дыхание", "uz-Latn": "Nafas", "uz-Cyrl": "Нафас"},
        video_url=None, video_status="unavailable",
    )
    return [mapped, lost]


SOURCE = [{"ExerciseID": "MAPPED_1"}, {"ExerciseID": "LOST_1"}]
MEDIA = [{"ExerciseID": "MAPPED_1", "BlobPath": "walking.mp4"}]
LOST = [{"ExerciseID": "LOST_1", "BlobPath": "breathing.mp4"}]
BASE = "https://assets.example.test"


def test_the_honest_state_passes():
    result = inspect_registry(_rows(), SOURCE, MEDIA, BASE, unrecovered_rows=LOST)
    assert result["pass"], result["errors"]
    assert result["unrecovered_video_assets"] == 1


def test_an_unrecovered_asset_marked_playable_fails():
    rows = _rows()
    rows[1].video_url = "https://assets.example.test/breathing.mp4"
    rows[1].video_status = "verified"
    result = inspect_registry(rows, SOURCE, MEDIA, BASE, unrecovered_rows=LOST)
    assert {"kind": "unrecovered_video_marked_playable", "id": "LOST_1"} in result["errors"]


def test_an_exercise_cannot_be_both_mapped_and_unrecovered():
    result = inspect_registry(
        _rows(), SOURCE, MEDIA, BASE, unrecovered_rows=LOST + [{"ExerciseID": "MAPPED_1", "BlobPath": "x.mp4"}]
    )
    assert {"kind": "video_both_mapped_and_unrecovered", "id": "MAPPED_1"} in result["errors"]


def test_the_shipped_files_are_disjoint_and_cover_the_original_manifest():
    import csv
    from pathlib import Path

    root = Path(__file__).resolve().parents[2] / "data" / "registry-import"
    with (root / "exercise_video_manifest.csv").open(encoding="utf-8-sig", newline="") as f:
        mapped = {r["ExerciseID"] for r in csv.DictReader(f)}
    with (root / "exercise_video_unrecovered.csv").open(encoding="utf-8-sig", newline="") as f:
        lost = list(csv.DictReader(f))
    lost_ids = {r["ExerciseID"] for r in lost}
    assert len(mapped) == 959 and len(lost_ids) == 55
    assert not mapped & lost_ids
    assert all(r["Evidence"].strip() for r in lost)
