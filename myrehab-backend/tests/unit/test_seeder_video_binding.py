"""Gating hides unverified registry videos.

2026-10-09: the seeder no longer writes video identity at all (one source:
the reviewed manifest); see tests/unit/test_seed_never_writes_video_identity.py.
The original header follows.

Seeder binds registry videos, and gating hides unverified ones.

Root defect: db_seeder read the video URL from the wrong dict key
(`vid.get("url")` — never present) so all 724 registry videos were dropped and
every row was seeded `video_status="unavailable"`. These tests pin, using the
REAL registry shapes, that:
  * the correct keys (`video_url`, `thumbnail_url`) are read;
  * the live video registry actually matches a large slice of the exercise ids
    (so the fix has real effect, not a no-op);
  * `ExerciseLibrary.to_dict()` withholds a video_url until it is verified — a
    placeholder URL (asset not uploaded) must never surface as playable.
"""

from __future__ import annotations

from app.models.exercise_library import ExerciseLibrary


def _row(status: str, url: str | None = "https://videos.myrehab.uz/a.mp4"):
    return ExerciseLibrary(
        exercise_id="X",
        canonical_name="X",
        video_url=url,
        thumbnail_url="https://videos.myrehab.uz/a.jpg",
        video_status=status,
    )


def test_to_dict_withholds_until_verified():
    for status in ("placeholder", "pending", "unavailable"):
        d = _row(status).to_dict()
        assert d["video_url"] is None, f"{status} leaked a url"
        assert d["has_video"] is False
        # status stays visible so admin tooling knows a placeholder exists
        assert d["video_status"] == status


def test_to_dict_surfaces_verified():
    """V-SEC (engine 59e38eb): a verified, reviewed video is surfaced as the AUTHENTICATED review
    playback route, never the raw storage address (staging served /media/exercise-videos/ with no
    login: 206 video/mp4). No raw media URL appears anywhere in the dict."""
    import json

    from tests.media_review_helpers import review_fixture_row
    d = review_fixture_row(_row("verified")).to_dict()
    assert d["video_url"] == "/api/registry/video-reviews/X/content"
    assert d["has_video"] is True
    serialized = json.dumps(d, default=str)
    assert "videos.myrehab.uz/a.mp4" not in serialized
    assert "/media/exercise-videos/" not in serialized


def test_to_dict_verified_without_url_is_not_has_video():
    d = _row("verified", url=None).to_dict()
    assert d["has_video"] is False
    assert d["video_url"] is None
