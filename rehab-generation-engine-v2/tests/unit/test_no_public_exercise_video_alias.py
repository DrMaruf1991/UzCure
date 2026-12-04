"""ROOT V-SEC: exercise videos were anonymously downloadable at the public /media/exercise-videos/ alias.

Staging (probe V-SEC, 2026-10-11): an anonymous range request (no cookie, no auth)
for three reviewed rows' video_url answered 206 video/mp4 with the bytes: nginx
20-staging.conf served /srv/web/media/exercise-videos/ to anyone, and the engine
handed that alias to clients (exercise_library.to_dict `video_url`, shared-video
candidates' `source_url`).

Invariants:
  * the edge closes the alias on staging (host-integration patch; production
    untouched) - a demonstration is delivered only through the API's
    authenticated, authorized media routes;
  * no engine response gives a client a /media/exercise-videos/ address: the
    registry row serializes its authenticated review playback path, media
    responses pass client_safe_media, and no published review fixture holds one.
"""

from __future__ import annotations

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
ALIAS = "/media/exercise-videos/"
PATCH = ROOT / "host-integration" / "v-sec-staging-media-alias-closed.nginx.diff"


def _reviewed_row():
    from datetime import datetime, timezone

    from app.core.registry_media_authority import exercise_content_fingerprint
    from app.models.exercise_library import ExerciseLibrary

    url = "https://staging.uzcure.com/media/exercise-videos/0116_HIP_FX_WALKING_001/0116_HIP_FX_WALKING_001.mp4"
    row = ExerciseLibrary(
        exercise_id="HIP_FX_WALKING_001", canonical_name="Supervised walking", display_name={"en": "Walking"},
        instructions={"en": "Walk."}, specialty="msk", video_status="verified", video_url=url,
        video_content_sha256="a" * 64, is_active=True, approval_status="approved", version=5,
    )
    row.video_content_review = {
        "status": "approved", "reviewed_by": "owner", "reviewed_at": datetime(2026, 10, 9, tzinfo=timezone.utc).isoformat(),
        "content_sha256": "a" * 64, "video_url": url, "exercise_fingerprint": exercise_content_fingerprint(row),
    }
    return row


def test_a_registry_row_serializes_its_authenticated_playback_path_never_the_public_alias():
    data = _reviewed_row().to_dict()
    assert ALIAS not in json.dumps(data)
    assert data["video_url"] == "/api/registry/video-reviews/HIP_FX_WALKING_001/content"
    assert data["has_video"] is True


def test_media_responses_drop_any_raw_source_address():
    from app.features.plan_generation.api.media_routes import client_safe_media

    leaked = {"candidates": [{"source_url": "https://staging.uzcure.com" + ALIAS + "a.mp4",
                              "video_url": "/api/plans/jobs/j/media/m/content"}]}
    safe = client_safe_media(leaked)
    assert ALIAS not in json.dumps(safe)
    assert safe["candidates"][0]["video_url"] == "/api/plans/jobs/j/media/m/content"


def test_no_published_review_fixture_carries_the_public_alias():
    offenders = [p.name for p in (ROOT / "contract").rglob("*.json") if ALIAS in p.read_text(encoding="utf-8")]
    assert offenders == []


def test_the_staging_edge_patch_closes_the_alias_and_leaves_production_alone():
    text = PATCH.read_text(encoding="utf-8")
    assert "deploy/hetzner/nginx/sites/20-staging.conf" in text and "10-prod.conf" not in text.split("@@")[0]
    added = [line[1:] for line in text.splitlines() if line.startswith("+") and not line.startswith("+++")]
    removed = [line[1:] for line in text.splitlines() if line.startswith("-") and not line.startswith("---")]
    assert "        return 404;" in added
    assert any("alias /srv/web/media/exercise-videos/;" in line for line in removed)
    assert not any(line.strip().startswith("alias ") for line in added)
