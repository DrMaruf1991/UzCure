"""Every surface that hands out a video URL must use the SAME gate.

REPRODUCED LIVE 2026-07-25, same exercise, two surfaces:

  GET /api/exercises/library/NEURO_BRAIN_LL_ANKLE_DF_SIT_001
      video_url carries the SAS  -> fetch HTTP 200, 6,131,224 bytes
  generated plan, same exercise
      video_url is the BARE blob -> fetch HTTP 409
      ...while the plan still reported has_video: true

ROOT: exercise_repo.py had its OWN copy of the gate --
``bool(row.video_url) and row.video_status == "verified"`` -- and returned
``row.video_url`` straight off the column, so _playable_video_url() never ran
and VIDEO_URL_QUERY was never appended.

A confident dead link is worse than no link: the doctor is told a video exists
and the patient gets a 409. That is PIPE-06 re-appearing on a second code path
purely because the rule had two implementations.

These tests pin the parity, and the last one fails if anyone reintroduces a
third hand-rolled copy of the gate.
"""

import re
from pathlib import Path


from app.models.exercise_library import ExerciseLibrary, _playable_video_url

BLOB = "https://acct.blob.core.windows.net/exercise-videos/0476_X/0476_X.mp4"
SAS = "sp=r&se=2027-01-01T00:00:00Z&spr=https&sig=abc%3D"


class _Row:
    """Minimal stand-in for the ORM row _to_registry_exercise() reads."""

    def __init__(self, url, status):
        self.video_url = url
        self.video_status = status


def _force_query(monkeypatch, value: str) -> None:
    """Pin VIDEO_URL_QUERY deterministically.

    NOT via monkeypatch.setenv: config.get_settings() builds a fresh Settings()
    on every call (config.py:1012), which also reads a .env file, so an
    env-only override is at the mercy of whatever else the suite has loaded.
    These tests failed in the full run and passed in isolation for exactly that
    reason. Patching the accessor removes the ambient dependency.
    """
    import app.core.config as cfg

    real = cfg.get_settings()

    class _Stub:
        def __getattr__(self, name):
            if name == "VIDEO_BASE_URL":
                # The SAS is appended only to a host we serve, so the shim must
                # say which host that is.
                return "https://acct.blob.core.windows.net"
            if name == "VIDEO_URL_QUERY":
                return value
            return getattr(real, name)

    monkeypatch.setattr(cfg, "get_settings", lambda: _Stub())


def test_plan_repo_and_to_dict_agree_when_sas_configured(monkeypatch):
    """Both surfaces use the ONE gate; neither hands a client the source address.

    REWRITTEN for V-SEC (staging probe: the public /media/exercise-videos/ source address
    answered 206 video/mp4 to an anonymous request). This used to require the library API
    to return the raw SAS-bearing source URL. The gate is still shared
    (`_playable_video_url`, which still appends the SAS for the server-side registration),
    but the library API now serves the authenticated review playback path for exactly the
    rows the gate admits, and the plan delivers the managed media path (V1)."""
    _force_query(monkeypatch, SAS)

    row = ExerciseLibrary(exercise_id="X", canonical_name="X", specialty="msk")
    row.video_url = BLOB
    row.video_status = "verified"
    from tests.media_review_helpers import review_fixture_row
    review_fixture_row(row)

    api_url = row.to_dict()["video_url"]
    repo_url = _playable_video_url(BLOB, "verified")

    assert "sig=" in repo_url, "the server-side source URL lacks the SAS -> 409 against a private container"
    assert api_url == "/api/registry/video-reviews/X/content", "the client receives the authenticated path"
    assert BLOB not in str(row.to_dict()), "the source address never reaches a client"
    row.video_status = "placeholder"
    assert row.to_dict()["video_url"] is None and _playable_video_url(BLOB, "placeholder") is None


def test_unverified_stays_withheld_on_both_surfaces(monkeypatch):
    _force_query(monkeypatch, SAS)
    assert _playable_video_url(BLOB, "placeholder") is None
    assert _playable_video_url(BLOB, "unavailable") is None


def test_exercise_repo_delegates_to_the_shared_helper():
    """Guard against a THIRD hand-rolled copy of the gate.

    The bug was not a typo -- it was the rule existing twice. Anyone reverting to
    a local `video_status == "verified"` comparison here reintroduces it.
    """
    src = (
        Path(__file__).resolve().parents[1]
        / ".."
        / "app"
        / "features"
        / "plan_generation"
        / "infrastructure"
        / "exercise_repo.py"
    )
    text = src.resolve().read_text(encoding="utf-8")

    assert "_playable_video_url(" in text, "exercise_repo must use the shared helper"

    # No local re-implementation of the gate outside a comment.
    code = "\n".join(
        line for line in text.splitlines() if not line.strip().startswith("#")
    )
    assert not re.search(r'video_status\s*==\s*[\'"]verified[\'"]', code), (
        "exercise_repo re-implements the verified-video gate; call "
        "_playable_video_url() instead so the SAS suffix cannot be skipped"
    )
    assert not re.search(r"video_url\s*=\s*row\.video_url", code), (
        "exercise_repo returns the raw column; it must return the helper's output"
    )
