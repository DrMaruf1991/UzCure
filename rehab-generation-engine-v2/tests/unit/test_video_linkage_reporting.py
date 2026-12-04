"""The video pipeline must state its own condition — and must not lie about success.

TWO DEFECTS THIS PINS, both found on 2026-07-25 by reading container logs rather
than by any test:

1. link_exercise_videos.py called ``refresh_cache()`` with no argument. The
   signature is ``refresh_cache(db)`` (db_exercise_registry.py:76), so it raised
   TypeError *after* db.commit() had already succeeded. The run linked all 1,014
   rows correctly and exited 1, and start.sh logged "video linkage FAILED" for a
   run that had worked. A false failure invites a re-run and hides that the data
   is already correct.

2. Nothing anywhere asserted how many videos were actually playable. The only
   evidence was a stack trace. get_stats()["videos_verified"] now makes it a
   number an uptime check can pin.
"""

import ast
import inspect
from pathlib import Path

import app.services.db_exercise_registry as reg


def _script_source() -> str:
    p = Path(reg.__file__).resolve().parents[1] / "scripts" / "link_exercise_videos.py"
    return p.read_text(encoding="utf-8")


def test_refresh_cache_requires_a_session():
    """Pins the signature the caller has to satisfy."""
    params = list(inspect.signature(reg.refresh_cache).parameters)
    assert params == ["db"], f"refresh_cache signature changed: {params}"


def test_linkage_script_passes_a_session_to_refresh_cache():
    """THE REGRESSION. A bare refresh_cache() call type-errors after the commit,
    turning a successful link of 1,014 rows into a reported failure."""
    tree = ast.parse(_script_source())
    calls = [
        n
        for n in ast.walk(tree)
        if isinstance(n, ast.Call)
        and isinstance(n.func, ast.Name)
        and n.func.id == "refresh_cache"
    ]
    assert calls, "link_exercise_videos.py no longer calls refresh_cache"
    for c in calls:
        assert c.args or c.keywords, (
            "refresh_cache() called with no session — raises TypeError AFTER the "
            "commit, so the run reports FAILED despite having succeeded"
        )


def test_stats_reports_videos_verified(monkeypatch):
    """The count must exist and must track has_video, not video_url."""
    monkeypatch.setattr(
        reg,
        "_exercise_cache",
        {
            "A": {"has_video": True, "specialty": "msk"},
            "B": {"has_video": False, "specialty": "msk"},
            # url present but gate closed -> must NOT count
            "C": {"has_video": False, "video_url": "https://x/y.mp4", "specialty": "msk"},
        },
        raising=False,
    )
    stats = reg.get_stats()
    assert stats["total"] == 3
    assert stats["videos_verified"] == 1


def test_videos_verified_is_zero_not_missing_on_empty_registry(monkeypatch):
    """A probe asserting on the key must not KeyError on a cold cache."""
    monkeypatch.setattr(reg, "_exercise_cache", {}, raising=False)
    stats = reg.get_stats()
    assert stats["total"] == 0
    assert stats["videos_verified"] == 0
