"""L-3 regression test — get_exercise must lazy-load the cache when called
without an explicit db session, not return None."""

from unittest.mock import patch

from app.services import db_exercise_registry as reg


def _reset_registry_state():
    reg._exercise_cache = {}
    reg._cache_loaded = False
    reg._cache_loaded_at = None


def test_get_exercise_invokes_lazy_load_when_cache_empty_and_no_db():
    _reset_registry_state()

    with patch.object(reg, "_ensure_cache_loaded") as mock_ensure:

        def _fake_ensure():
            reg._exercise_cache = {"CR_FOO_001": {"exercise_id": "CR_FOO_001"}}
            reg._cache_loaded = True

        mock_ensure.side_effect = _fake_ensure

        result = reg.get_exercise("CR_FOO_001")

    assert mock_ensure.called, "L-3 regression: get_exercise did not lazy-load"
    assert result is not None
    assert result["exercise_id"] == "CR_FOO_001"


def test_get_exercise_uses_explicit_db_when_provided():
    _reset_registry_state()

    with (
        patch.object(reg, "_load_cache") as mock_load,
        patch.object(reg, "_ensure_cache_loaded") as mock_ensure,
    ):

        def _fake_load(db):
            reg._exercise_cache = {"CR_BAR_001": {"exercise_id": "CR_BAR_001"}}
            reg._cache_loaded = True

        mock_load.side_effect = _fake_load

        result = reg.get_exercise("CR_BAR_001", db="fake-session")

    mock_load.assert_called_once_with("fake-session")
    assert not mock_ensure.called, "explicit db path must not fall through to _ensure_cache_loaded"
    assert result is not None


def test_get_exercise_skips_load_when_cache_already_loaded():
    _reset_registry_state()
    reg._exercise_cache = {"CR_BAZ_001": {"exercise_id": "CR_BAZ_001"}}
    reg._cache_loaded = True
    # New contract: "already loaded" means loaded AND fresh (within TTL). Stamp
    # the load time so the cache is not considered stale.
    reg._cache_loaded_at = reg.time.monotonic()

    with (
        patch.object(reg, "_ensure_cache_loaded") as mock_ensure,
        patch.object(reg, "_load_cache") as mock_load,
    ):
        result = reg.get_exercise("CR_BAZ_001")

    assert result is not None
    assert not mock_ensure.called
    assert not mock_load.called
