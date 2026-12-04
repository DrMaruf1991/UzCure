"""Explicit synthetic review authority for positive media contract fixtures."""

from app.core.registry_media_authority import exercise_content_fingerprint


def review_fixture_row(row):
    row.video_content_sha256 = "a" * 64
    row.video_content_review = {
        "status": "approved",
        "reviewed_by": "test-fixture-reviewer",
        "reviewed_at": "2026-10-01T10:00:00Z",
        "video_url": row.video_url,
        "content_sha256": row.video_content_sha256,
        "exercise_fingerprint": exercise_content_fingerprint(row),
    }
    return row
