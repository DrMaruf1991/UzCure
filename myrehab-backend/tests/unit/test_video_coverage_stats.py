"""Regression: get_video_coverage_stats() returned a NEGATIVE count/percent.

Root cause: exercises_with_video was computed as
    total_videos - len(missing)
i.e. (count of video entries) - (count of exercises with NO video). These are
two unrelated quantities; with 723 videos and 750 missing it yields -27 and a
coverage of -1.8%. The correct "exercises that have a video" is
    total_exercises - len(missing).
"""

from app.services.video_registry import get_video_coverage_stats


def test_video_coverage_is_non_negative_and_consistent():
    s = get_video_coverage_stats()
    total = s["total_exercises"]
    with_video = s["exercises_with_video"]
    missing = len(s["missing_videos"])

    # Never negative, never more than the exercise universe.
    assert 0 <= with_video <= total, (with_video, total)
    # with_video + missing must partition the exercise universe exactly.
    assert with_video + missing == total, (with_video, missing, total)
    # Percentage is a real 0..100 value consistent with the count.
    assert 0.0 <= s["coverage_percent"] <= 100.0
    if total:
        assert round(with_video / total * 100, 1) == s["coverage_percent"]
