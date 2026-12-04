"""The reviewer's player never receives the raw static alias (P3 queue/review projection root).

Frozen causal REDs (work/astra-post-e952-validation/tests/unit/test_p3_native_gateway_red.py,
XML work/astra-p3-native-gateway-red.xml) ported unchanged in substance: the
review queue item and the authenticated review route returned the stored
address -- anonymously servable by the static media alias -- as playback, with
no managed object or source authority. Synthetic rows only.
"""

from __future__ import annotations

from datetime import datetime, timezone

from app.core.registry_media_authority import exercise_content_fingerprint, registry_media_review
from app.models.exercise_library import ExerciseLibrary
from app.services.registry_video_review import queue_item
from tests.api.test_registry_video_review_api import BASE, MEDIA, world as world_fixture

world = world_fixture
URL = "https://staging.uzcure.com/media/exercise-videos/P3/P3.mp4"


def row(*, reviewed=False, managed=None):
    item = ExerciseLibrary(
        exercise_id="P3", canonical_name="Synthetic P3 movement",
        display_name={"en": "Synthetic P3 movement"},
        instructions={"en": "Synthetic test instruction."},
        specialty="msk", body_region="KNEE", category="mobility",
        applicable_conditions=["synthetic"], video_status="verified",
        video_url=URL, video_content_sha256="a" * 64,
        is_active=True, version=1, video_managed_object_id=managed,
    )
    if reviewed:
        item.video_content_review = {
            "status": "approved", "reviewed_by": "synthetic-doctor",
            "reviewed_at": datetime(2026, 10, 8, tzinfo=timezone.utc).isoformat(),
            "content_sha256": item.video_content_sha256, "video_url": URL,
            "exercise_fingerprint": exercise_content_fingerprint(item),
        }
        assert registry_media_review(item) is not None
    return item


def test_review_projection_never_supplies_unguarded_raw_playback():
    projected = queue_item(row())
    assert projected["playback_url"] != URL, (
        "No managed object or source authority exists, but review playback is raw URL"
    )
    assert URL not in str(projected)
    assert projected["playback_url"] is None and projected["playback_state"] == "storage_unavailable"


def test_actual_review_http_cannot_publish_raw_playback_without_authority(world):
    response = world.client.get(f"{BASE}/NEURO_A_001")
    assert response.status_code == 200
    body = response.json()
    assert not (body.get("playback_url") or "").startswith(
        "https://staging.uzcure.com/media/exercise-videos/"
    ), "Actual authenticated HTTP route publishes raw media without any source-grant tables"
    assert MEDIA not in response.text


def test_an_admitted_managed_object_is_offered_only_as_the_managed_review_endpoint():
    object_id = "33333333-3333-4333-8333-333333333333"
    projected = queue_item(row(reviewed=True, managed=object_id), "https://api.uzcure.test")
    managed = "https://api.uzcure.test/api/registry/video-reviews/P3/content"
    assert projected["playback_url"] == managed and projected["video_url"] == managed
    assert projected["playback_state"] == "managed"
    assert URL not in str(projected) and object_id not in str(projected)
    # The relative endpoint when no verified API origin is known.
    assert queue_item(row(managed=object_id))["playback_url"] == "/api/registry/video-reviews/P3/content"


def test_the_review_content_route_states_why_there_is_nothing_to_play(world):
    """Engine 6025f83 reads the clinic's own registration (RLS, v1208) under the
    verified catalogue principal, so authority is decided BEFORE storage: this SQLite
    world's reviewer has no clinic membership and is refused as an authority matter
    (403 source_authority_unavailable), never told whether an object exists and never
    given the raw alias. A verified ACTIVE member with nothing registered gets
    404 storage_unavailable: tests/api/test_native_media_lifecycle_pg.py
    ::test_registration_without_a_grant_is_refused_and_nothing_plays (PostgreSQL)."""
    response = world.client.get(f"{BASE}/NEURO_A_001/content")
    assert response.status_code == 403
    assert "source_authority_unavailable" in response.text
    assert MEDIA not in response.text
    head = world.client.head(f"{BASE}/NEURO_A_001/content")
    assert head.status_code == 403
    assert MEDIA not in head.headers.get("location", "")