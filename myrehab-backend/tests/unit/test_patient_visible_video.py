"""One patient, one exercise, one answer about its video.

`/patient/exercises` consulted ONLY the registry row, so a video the doctor had
attached to THIS patient's prescribed exercise (`plan_exercises.video_url`)
never appeared there — while the today-tasks feed, reading the plan row, did
show it. The same exercise, for the same patient, had a video on one screen and
no video on the other.

A recorded Doctor attachment outranks catalogue media. Registry URLs require
current content review and an existing prescribed URL; absence stays absence.

`video = null` remains a COMPLETE and valid exercise state. No test here may
fail merely because a video is absent.
"""

from __future__ import annotations

from functools import partial
from app.services.delivered_media_authority import patient_video

# These unit controls isolate rendering AFTER authority was established.
# Full owning-plan confirmation and denial controls are in
# test_opus_80db_media_boundary.py; a source label alone is not authority.
_patient_visible_video = partial(patient_video, doctor_confirmed=True)


class _PlanEx:
    def __init__(self, url=None):
        self.video_url = url
        self.video_source = "doctor_added"


class _Lib:
    def __init__(self, url=None, status=None):
        self.video_url = url
        self.video_status = status
        self.exercise_id = 'FIXTURE'
        self.canonical_name = 'Fixture exercise'
        self.display_name = {'en': 'Fixture exercise'}
        self.instructions = {'en': 'Fixture instructions'}
        self.video_content_sha256 = 'a' * 64
        from app.core.registry_media_authority import exercise_content_fingerprint
        self.video_content_review = {'status':'approved','reviewed_by':'fixture-doctor',
            'reviewed_at':'2026-10-01T10:00:00Z','video_url':url,'content_sha256':'a'*64,
            'exercise_fingerprint':exercise_content_fingerprint(self)}


def test_doctor_attached_media_reaches_the_patient():
    assert (
        _patient_visible_video(_PlanEx("https://cdn/doctor.mp4"), _Lib(None, None))
        == "https://cdn/doctor.mp4"
    )


def test_doctor_media_outranks_the_registry_asset():
    """It was chosen for THIS patient and THIS plan version."""
    assert (
        _patient_visible_video(
            _PlanEx("https://cdn/doctor.mp4"),
            _Lib("https://cdn/registry.mp4", "verified"),
        )
        == "https://cdn/doctor.mp4"
    )


def test_no_video_on_approved_plan_is_not_filled_from_registry():
    assert (
        _patient_visible_video(_PlanEx(None), _Lib("https://cdn/registry.mp4", "verified"))
        is None
    )


def test_a_placeholder_registry_url_is_never_offered_to_a_patient():
    assert _patient_visible_video(_PlanEx(None), _Lib("https://example.com/todo.mp4", "placeholder")) is None
    assert _patient_visible_video(_PlanEx(None), _Lib("https://cdn/x.mp4", "unavailable")) is None


def test_no_video_is_a_valid_state_not_a_failure():
    """The contract: `video = null` is a complete exercise, never an error."""
    assert _patient_visible_video(_PlanEx(None), _Lib(None, "not_required")) is None
    assert _patient_visible_video(None, None) is None


# ── The storage SAS must never leave our own container ────────────────────


def test_registry_media_gets_the_sas_suffix_so_a_private_container_plays(monkeypatch):
    """Documented live 2026-07-25 (exercise_repo.py:549): patient-facing reads
    returned the raw column, so the library API served 200 while the same asset
    inside a plan served 409 and still claimed has_video: true. Latent while
    VIDEO_URL_QUERY is empty; the moment a SAS is configured every patient
    video 403s."""
    import app.core.config as cfg

    class _S:
        # The SAS is only ever appended to a host WE serve, so the fake must
        # say which host that is. Unset means nothing is ours -- the fail-safe.
        VIDEO_BASE_URL = "https://blob"
        VIDEO_URL_QUERY = "sv=2024&sig=SECRET"

    monkeypatch.setattr(cfg, "get_settings", lambda: _S())
    row = _PlanEx("https://blob/registry.mp4"); row.video_source = "registry"
    out = _patient_visible_video(row, _Lib("https://blob/registry.mp4", "verified"))
    assert out == "https://blob/registry.mp4?sv=2024&sig=SECRET"


def test_the_sas_is_never_appended_to_a_doctor_supplied_external_url(monkeypatch):
    """The doctor's URL points at a host WE do not run. Appending our storage
    token would hand that token to whoever operates it."""
    import app.core.config as cfg

    class _S:
        # The SAS is only ever appended to a host WE serve, so the fake must
        # say which host that is. Unset means nothing is ours -- the fail-safe.
        VIDEO_BASE_URL = "https://blob"
        VIDEO_URL_QUERY = "sv=2024&sig=SECRET"

    monkeypatch.setattr(cfg, "get_settings", lambda: _S())
    out = _patient_visible_video(
        _PlanEx("https://some-external-host/clip.mp4"),
        _Lib("https://blob/registry.mp4", "verified"),
    )
    assert out == "https://some-external-host/clip.mp4"
    assert "SECRET" not in out


def test_a_registry_video_on_the_plan_row_still_gets_its_sas(monkeypatch):
    """THE REGRESSION.

    `plan_writer._lookup_video` copies the RAW `exercise_library.video_url` onto
    `plan_exercises.video_url` at approval and stamps `video_source =
    "registry"` beside it. This function inferred "doctor-added" from mere
    presence, so on every delivered plan the registry's own asset was returned
    bypassing `_playable_video_url` -- and therefore without its SAS.

    Latent only while VIDEO_URL_QUERY is empty. The moment a SAS is configured
    on a private container, every registry video on a delivered plan 403s while
    `has_video` still says it exists -- the PIPE-06 failure this module
    documents as fixed, reappearing on the delivered-plan path.
    """
    import app.core.config as cfg

    class _S:
        # The SAS is only ever appended to a host WE serve, so the fake must
        # say which host that is. Unset means nothing is ours -- the fail-safe.
        VIDEO_BASE_URL = "https://blob"
        VIDEO_URL_QUERY = "sv=2024&sig=SECRET"

    monkeypatch.setattr(cfg, "get_settings", lambda: _S())
    row = _PlanEx("https://blob/registry.mp4")
    row.video_source = "registry"
    out = _patient_visible_video(row, _Lib("https://blob/registry.mp4", "verified"))
    assert "SECRET" in out, "a registry asset on the plan row must carry its SAS"


def test_a_legacy_row_requires_current_registry_review(monkeypatch):
    """Rows predating `video_source` must not be guessed by presence alone."""
    import app.core.config as cfg

    class _S:
        # The SAS is only ever appended to a host WE serve, so the fake must
        # say which host that is. Unset means nothing is ours -- the fail-safe.
        VIDEO_BASE_URL = "https://blob"
        VIDEO_URL_QUERY = "sv=2024&sig=SECRET"

    monkeypatch.setattr(cfg, "get_settings", lambda: _S())

    ours = _PlanEx("https://blob/registry.mp4"); ours.video_source = None
    assert "SECRET" in _patient_visible_video(ours, _Lib("https://blob/registry.mp4", "verified"))

    theirs = _PlanEx("https://some-external-host/clip.mp4"); theirs.video_source = None
    out = _patient_visible_video(theirs, _Lib("https://blob/registry.mp4", "verified"))
    assert out is None


def test_the_token_is_never_given_to_a_host_we_do_not_run(monkeypatch):
    """THE FAIL-SAFE, corrected.

    My first version compared the plan row's URL against the REGISTRY ROW's
    URL and called a match "a host we serve" -- true only if the registry row is
    itself ours. `POST/PUT /admin/registry/exercises` accepts `video_url` with
    NO host validation, so a registry row can legitimately hold a third-party
    URL, and a probe showed a registry-sourced YouTube link receiving our
    storage token.

    The question is not "does it match the other row" but "is it ours", and only
    VIDEO_BASE_URL can answer that.
    """
    import app.core.config as cfg

    class _S:
        VIDEO_BASE_URL = "https://blob"
        VIDEO_URL_QUERY = "sv=2024&sig=SECRET"

    monkeypatch.setattr(cfg, "get_settings", lambda: _S())

    # A registry row whose own media lives on someone else's host.
    out = _patient_visible_video(
        _PlanEx("https://www.youtube.com/watch?v=abc123"),
        _Lib("https://www.youtube.com/watch?v=abc123", "verified"),
    )
    assert "SECRET" not in out, "our storage token was handed to a third party"


def test_own_host_without_library_authority_is_withheld(monkeypatch):
    """Knowing our host directly is strictly better than comparing two rows:
    a registry URL on the plan row is signed even when the library row is gone.
    """
    import app.core.config as cfg

    class _S:
        VIDEO_BASE_URL = "https://blob"
        VIDEO_URL_QUERY = "sv=2024&sig=SECRET"

    monkeypatch.setattr(cfg, "get_settings", lambda: _S())
    row = _PlanEx("https://blob/registry.mp4"); row.video_source = "registry"
    assert _patient_visible_video(row, None) is None


def test_with_no_host_configured_nothing_is_signed(monkeypatch):
    """Unset VIDEO_BASE_URL means nothing is ours. A video without its SAS is
    broken; our credential given away is a leak. The second is far worse."""
    import app.core.config as cfg

    class _S:
        VIDEO_BASE_URL = ""
        VIDEO_URL_QUERY = "sv=2024&sig=SECRET"

    monkeypatch.setattr(cfg, "get_settings", lambda: _S())
    out = _patient_visible_video(_PlanEx("https://blob/registry.mp4"), None)
    assert "SECRET" not in out


def test_doctor_added_media_is_still_returned_verbatim(monkeypatch):
    import app.core.config as cfg

    class _S:
        # The SAS is only ever appended to a host WE serve, so the fake must
        # say which host that is. Unset means nothing is ours -- the fail-safe.
        VIDEO_BASE_URL = "https://blob"
        VIDEO_URL_QUERY = "sv=2024&sig=SECRET"

    monkeypatch.setattr(cfg, "get_settings", lambda: _S())
    row = _PlanEx("https://blob/doctor-uploaded.mp4")
    row.video_source = "doctor_added"
    out = _patient_visible_video(row, _Lib("https://blob/registry.mp4", "verified"))
    assert out == "https://blob/doctor-uploaded.mp4"
    assert "SECRET" not in out
