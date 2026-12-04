"""MEDIA_REVIEW_CHANGED refuses a change to a video approval would PUBLISH,
never the stripping of an address no patient could ever receive.

Candidate04 (2026-10-09, instrumented server run): the binding recorded the
doctor's "accept without video" answer, while the body re-materialized from the
clinical master still held the unconfirmed address. The gate compared every raw
address with the projection, which always strips an unconfirmed one, and so
refused the plan on every attempt.
"""
from copy import deepcopy

from app.features.plan_generation.application.media_binding import (
    exercise_fingerprint, project_media_authority, published_media_change,
)

URL = "https://example.org/demo.mp4"


def plan(url=URL, confirmed=False):
    exercise = {"name": "Ankle pumps", "video_url": url}
    result = {"phases": [{"exercises": [exercise]}], "__meta": {"safety": {"media_bindings": [
        {"claim_path": "phases.0.exercises.0", "media_state": "DOCTOR_MAY_ADD", "accepted_without_video": True}]}}}
    if confirmed:
        result["__meta"]["confirmed_media"] = {"phases.0.exercises.0": {
            "asset_id": "asset-1", "url": url, "exercise_fingerprint": exercise_fingerprint(exercise)}}
    return result


def test_an_unconfirmed_address_is_not_a_review_change():
    result = plan()
    before, after = published_media_change(result, project_media_authority(result, {}))
    assert before == after == {}


def test_a_confirmed_video_kept_by_the_projection_is_no_change():
    result = plan(confirmed=True)
    before, after = published_media_change(result, project_media_authority(result, {}))
    assert before == after == {"phases.0.exercises.0": URL}


def test_a_published_video_the_projection_drops_is_a_change():
    result = plan(confirmed=True)
    projected = deepcopy(result)
    projected["phases"][0]["exercises"][0]["video_url"] = ""
    before, after = published_media_change(result, projected)
    assert before != after


def test_a_published_video_the_projection_replaces_is_a_change():
    result = plan(confirmed=True)
    projected = deepcopy(result)
    projected["phases"][0]["exercises"][0]["video_url"] = "https://example.org/other.mp4"
    before, after = published_media_change(result, projected)
    assert before != after
