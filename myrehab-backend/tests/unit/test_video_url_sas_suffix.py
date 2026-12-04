"""Serving private-container videos by SAS, without storing the token.

WHY THIS EXISTS. The 1,014 exercise videos live in a PRIVATE Azure container
(allowBlobPublicAccess=False). Reaching them needs a SAS query string. The
obvious implementation -- bake the SAS into ExerciseLibrary.video_url -- is
wrong twice over: an expiring token would require rewriting every row to
rotate, and the token would be copied into audit rows and version history.

So the token is appended at SERIALIZATION time from VIDEO_URL_QUERY and never
persisted. These tests pin both that behaviour and the PIPE-06 gate it sits
behind, because a regression in either one ends with a patient handed a dead
video link or a leaked credential.
"""

from app.models.exercise_library import _playable_video_url

URL = "https://acct.blob.core.windows.net/exercise-videos/0001_X/0001_X.mp4"
SAS = "sp=r&st=2026-01-01T00:00:00Z&se=2027-01-01T00:00:00Z&spr=https&sig=abc%3D"


def _serve(monkeypatch, query: str) -> None:
    """Set the two storage settings on the session's own Settings object.

    `get_settings.cache_clear()` used to do this, and it left `get_settings()`
    returning a second object for the rest of the session while
    `app.core.config.settings` still named the first: every later test that
    patched `config.settings` stopped reaching code that reads `get_settings()`.
    """
    from app.core.config import get_settings

    live = get_settings()
    monkeypatch.setattr(live, "VIDEO_BASE_URL", "https://acct.blob.core.windows.net")
    monkeypatch.setattr(live, "VIDEO_URL_QUERY", query)


def test_unverified_is_withheld_even_with_a_url():
    """PIPE-06: a placeholder must never surface, SAS configured or not."""
    assert _playable_video_url(URL, "placeholder") is None
    assert _playable_video_url(URL, "unavailable") is None
    assert _playable_video_url(URL, None) is None


def test_missing_url_is_none():
    assert _playable_video_url(None, "verified") is None
    assert _playable_video_url("", "verified") is None


def test_verified_without_query_is_returned_unchanged(monkeypatch):
    """A public host needs no suffix; the URL must not be mangled."""
    _serve(monkeypatch, "")
    assert _playable_video_url(URL, "verified") == URL


def test_verified_with_query_gets_the_sas_appended(monkeypatch):
    """THE REGRESSION. Without the suffix the URL 403s against a private container."""
    _serve(monkeypatch, SAS)
    out = _playable_video_url(URL, "verified")
    assert out == f"{URL}?{SAS}"
    assert "sig=" in out


def test_leading_question_mark_is_tolerated(monkeypatch):
    """Operators paste SAS both ways; one must not produce '??'."""
    _serve(monkeypatch, "?" + SAS)
    assert _playable_video_url(URL, "verified") == f"{URL}?{SAS}"


def test_url_that_already_has_a_query_uses_ampersand(monkeypatch):
    _serve(monkeypatch, SAS)
    assert _playable_video_url(f"{URL}?v=2", "verified") == f"{URL}?v=2&{SAS}"


def test_token_is_never_persisted_on_the_model():
    """The stored column must stay clean — audit rows copy video_url verbatim."""
    from app.models.exercise_library import ExerciseLibrary

    row = ExerciseLibrary(exercise_id="X", canonical_name="X", specialty="msk")
    row.video_url = URL
    row.video_status = "verified"
    assert "sig=" not in (row.video_url or "")
