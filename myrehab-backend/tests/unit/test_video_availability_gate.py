"""Videos are withheld until a real host is configured.

Every entry in FULL_VIDEO_REGISTRY is a PLACEHOLDER — the files do not exist. The
default VIDEO_BASE_URL used to be https://videos.myrehab.uz, a host with no DNS
record, so the API asserted has_video=true for ~723 exercises and the seeder wrote
those dead URLs into exercise_library. In a clinical product that is worse than
having no videos: a doctor builds a plan believing a demonstration exists and the
patient is handed a broken link.

These tests pin the gate in BOTH directions — withheld when unconfigured, served
when configured — so neither half can regress silently.
"""

import pytest

import app.core.config as config_module
from app.services import video_registry as vr


def _set_host(monkeypatch, value: str) -> None:
    """Patch VIDEO_BASE_URL on the CURRENT settings object.

    Deliberately resolved through ``config_module.settings`` at call time rather
    than a module-level ``from app.core.config import settings``. Other tests
    (test_config_production_guard) reload the config module, which REBINDS
    ``app.core.config.settings`` to a new object — a reference captured at import
    would then be stale, and patching it would have no effect on
    ``videos_available()``, which re-imports on every call. That produced tests
    which passed alone and failed in a full run.
    """
    monkeypatch.setattr(config_module.settings, "VIDEO_BASE_URL", value, raising=False)


@pytest.fixture
def sample_exercise_id() -> str:
    assert vr.FULL_VIDEO_REGISTRY, "registry unexpectedly empty"
    return next(iter(vr.FULL_VIDEO_REGISTRY))


@pytest.fixture
def no_host(monkeypatch):
    _set_host(monkeypatch, "")


@pytest.fixture
def with_host(monkeypatch):
    _set_host(monkeypatch, "https://videos.example.com")


# ── withheld while no host is configured ──────────────────────────────────────


def test_unconfigured_is_the_default():
    """The shipped default must be 'no host', not a dead placeholder host."""
    assert config_module.Settings.model_fields["VIDEO_BASE_URL"].default == ""


def test_no_host_means_no_videos_available(no_host):
    assert vr.videos_available() is False


def test_no_host_withholds_urls(no_host, sample_exercise_id):
    assert vr.get_video_by_exercise_id(sample_exercise_id) is None
    assert vr.get_video_url(sample_exercise_id) is None
    assert vr.get_video_thumbnail(sample_exercise_id) is None
    assert vr.get_all_videos_for_exercise(sample_exercise_id) == []


def test_no_host_reports_has_video_false(no_host, sample_exercise_id):
    """Registry membership means 'planned', not 'playable'. Do not conflate them."""
    assert sample_exercise_id in vr.FULL_VIDEO_REGISTRY
    assert vr.has_video(sample_exercise_id) is False


def test_no_host_plan_linking_claims_nothing(no_host, sample_exercise_id):
    linked = vr.link_videos_to_plan([sample_exercise_id])[0]
    assert linked["has_video"] is False
    assert linked["video_url"] is None
    assert linked["thumbnail_url"] is None


def test_no_host_coverage_stats_are_honest(no_host):
    stats = vr.get_video_coverage_stats()
    assert stats["video_host_configured"] is False
    assert stats["total_videos"] == 0
    assert stats["exercises_with_video"] == 0
    assert stats["coverage_percent"] == 0
    # the manifest is still reported, just not as playable videos
    assert stats["videos_planned"] == len(vr.FULL_VIDEO_REGISTRY)


def test_registry_stats_response_preserves_video_provenance_contract():
    """The HTTP response model must not strip the fields the endpoint computes."""
    from app.schemas.responses import RegistryStatsResponse

    payload = {
        "total_exercises": 3,
        "total_videos": 0,
        "videos_planned": 2,
        "video_host_configured": False,
        "registries": {"cardiac": {"count": 3}},
        "version": "3.0.0",
    }
    serialized = RegistryStatsResponse.model_validate(payload).model_dump()
    for key, value in payload.items():
        assert serialized[key] == value


# ── served once a host is configured ──────────────────────────────────────────


def test_configured_host_restores_videos(with_host, sample_exercise_id):
    assert vr.videos_available() is True
    assert vr.has_video(sample_exercise_id) is True
    assert vr.get_video_by_exercise_id(sample_exercise_id) is not None


def test_configured_host_reports_coverage(with_host):
    stats = vr.get_video_coverage_stats()
    assert stats["video_host_configured"] is True
    assert stats["total_videos"] == len(vr.FULL_VIDEO_REGISTRY)


def test_whitespace_only_host_counts_as_unconfigured(monkeypatch):
    """A stray space in an app setting must not switch videos on."""
    _set_host(monkeypatch, "   ")
    assert vr.videos_available() is False


# ── the mapping itself must never be lost ─────────────────────────────────────


def test_registry_mapping_survives_both_states(no_host):
    """The gate withholds URLs; it must not empty the manifest.

    The registries record which exercise maps to which video path — that is the
    plan for what to record and where to upload it. Losing it would make the
    future rollout a re-derivation instead of a one-setting change.
    """
    assert len(vr.FULL_VIDEO_REGISTRY) > 0
