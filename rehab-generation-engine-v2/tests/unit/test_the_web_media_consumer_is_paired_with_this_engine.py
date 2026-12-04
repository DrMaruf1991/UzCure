"""The web client and this engine's media contract ship together (lockstep).

This engine never records the Doctor's inspection from a byte read and serves a
media element only through a session-bound playback handle. A web client that
previews by downloading the whole object and then confirms (frontend d1879755,
exercise-video.tsx:233,246) is refused by design ("Open the demonstration
preview before confirming it"). This proof reads the web client under release
(MYREHAB_FRONTEND_JS_DIR, which the release gate sets to the exact frontend
tree, else the sibling checkout) and requires the consumer the contract needs.
Without a frontend tree it is not run and says so.
"""

from __future__ import annotations

import os
import pathlib
import re

import pytest

_SRC = pathlib.Path(
    os.getenv("MYREHAB_FRONTEND_JS_DIR")
    or pathlib.Path(__file__).resolve().parents[3] / "myrehab-frontend" / "apps" / "web" / "src"
)


def _code(relative: str) -> str:
    path = _SRC / relative
    if not (_SRC / "components" / "uz" / "exercise-video.tsx").is_file():
        pytest.skip(f"frontend source not available at {_SRC}; set MYREHAB_FRONTEND_JS_DIR")
    assert path.is_file(), f"the web client has no {relative}: it predates the playback-handle contract"
    text = path.read_text(encoding="utf-8")
    text = re.sub(r"/\*.*?\*/", "", text, flags=re.S)
    return re.sub(r"(?m)^\s*//.*$|(?<=[;{}),])\s*//.*$", "", text)


def test_the_web_client_streams_protected_media_through_playback_handles():
    library = _code("lib/media-playback.ts")
    assert 'replace(/\\/content$/, "/playback")' in library and 'method: "POST"' in library
    assert "/plans\\/media\\/playback\\/" in library or "plans/media/playback" in library


def test_the_doctor_viewer_records_inspection_explicitly_and_never_downloads_whole_objects():
    viewer = _code("components/uz/exercise-video.tsx")
    assert re.search(r"/media/\$\{encodeURIComponent\(preview\.asset_id\)\}/inspect`", viewer)
    assert "playbackHandle(" in viewer
    assert "setPlayback(handle.source)" in viewer and "setPlaybackSegment(handle.segment)" in viewer
    assert "segment={playbackSegment ??" in viewer
    assert "preview.segment.start_seconds" in viewer and "preview.segment.end_seconds" in viewer
    assert "createObjectURL" not in viewer and ".blob()" not in viewer
    assert "onPlaybackStarted" in viewer


def test_patient_and_caregiver_players_never_put_a_protected_address_in_video_src():
    for relative in ("components/uz/patient-plan.tsx", "components/uz/patient-today.tsx"):
        source = _code(relative)
        assert "managedMediaPath(" in source and "<ProtectedVideo" in source, relative
    source_rule = _code("lib/video-source.ts")
    assert "managedMediaPath" in source_rule, "a protected address must not count as directly playable"
