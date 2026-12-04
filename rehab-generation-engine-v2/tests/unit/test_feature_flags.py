"""Unit tests for feature_flags service."""

import pytest
from unittest.mock import MagicMock
import json


class TestRefreshFlagCache:
    """Test refresh_flag_cache function."""

    @pytest.fixture
    def mock_db(self):
        return MagicMock()

    def test_refreshes_cache_from_db(self, mock_db):
        """Should refresh cache with flags from DB."""
        from app.services.feature_flags import refresh_flag_cache

        flag1 = MagicMock()
        flag1.name = "flag_a"
        flag2 = MagicMock()
        flag2.name = "flag_b"

        mock_db.query.return_value.all.return_value = [flag1, flag2]

        refresh_flag_cache(mock_db)

        # Cache should be updated
        mock_db.query.assert_called_once()

    def test_handles_empty_flags(self, mock_db):
        """Should handle empty flags list."""
        from app.services.feature_flags import refresh_flag_cache

        mock_db.query.return_value.all.return_value = []

        # Should not raise
        refresh_flag_cache(mock_db)


class TestIsEnabled:
    """Test is_enabled function."""

    @pytest.fixture
    def mock_db(self):
        return MagicMock()

    def test_missing_flag_returns_false(self, mock_db):
        """Should return False for non-existent flag."""
        from app.services.feature_flags import is_enabled, _flag_cache, _flag_lock

        # Clear cache
        with _flag_lock:
            _flag_cache.clear()

        mock_db.query.return_value.filter.return_value.first.return_value = None

        result = is_enabled("nonexistent_flag", db=mock_db)

        assert result is False

    def test_disabled_flag_returns_false(self, mock_db):
        """Should return False for disabled flag."""
        from app.services.feature_flags import is_enabled, _flag_cache, _flag_lock

        mock_flag = MagicMock()
        mock_flag.name = "disabled_flag"
        mock_flag.enabled = False

        with _flag_lock:
            _flag_cache["disabled_flag"] = mock_flag

        result = is_enabled("disabled_flag")

        assert result is False

        # Cleanup
        with _flag_lock:
            _flag_cache.clear()

    def test_enabled_flag_returns_true(self, mock_db):
        """Should return True for enabled flag with 100% rollout."""
        from app.services.feature_flags import is_enabled, _flag_cache, _flag_lock

        mock_flag = MagicMock()
        mock_flag.name = "enabled_flag"
        mock_flag.enabled = True
        mock_flag.rollout_percentage = 100.0
        mock_flag.allowed_clinics = None
        mock_flag.allowed_users = None

        with _flag_lock:
            _flag_cache["enabled_flag"] = mock_flag

        result = is_enabled("enabled_flag")

        assert result is True

        with _flag_lock:
            _flag_cache.clear()

    def test_clinic_whitelist_allows_matching_clinic(self, mock_db):
        """Should allow clinic in whitelist."""
        from app.services.feature_flags import is_enabled, _flag_cache, _flag_lock

        mock_flag = MagicMock()
        mock_flag.name = "clinic_flag"
        mock_flag.enabled = True
        mock_flag.rollout_percentage = 100.0
        mock_flag.allowed_clinics = json.dumps([1, 2, 3])
        mock_flag.allowed_users = None

        with _flag_lock:
            _flag_cache["clinic_flag"] = mock_flag

        result = is_enabled("clinic_flag", clinic_id=2)

        assert result is True

        with _flag_lock:
            _flag_cache.clear()

    def test_clinic_whitelist_blocks_non_matching_clinic(self, mock_db):
        """Should block clinic not in whitelist."""
        from app.services.feature_flags import is_enabled, _flag_cache, _flag_lock

        mock_flag = MagicMock()
        mock_flag.name = "clinic_flag"
        mock_flag.enabled = True
        mock_flag.rollout_percentage = 100.0
        mock_flag.allowed_clinics = json.dumps([1, 2, 3])
        mock_flag.allowed_users = None

        with _flag_lock:
            _flag_cache["clinic_flag"] = mock_flag

        result = is_enabled("clinic_flag", clinic_id=99)

        assert result is False

        with _flag_lock:
            _flag_cache.clear()

    def test_user_whitelist_allows_matching_user(self, mock_db):
        """Should allow user in whitelist."""
        from app.services.feature_flags import is_enabled, _flag_cache, _flag_lock

        mock_flag = MagicMock()
        mock_flag.name = "user_flag"
        mock_flag.enabled = True
        mock_flag.rollout_percentage = 100.0
        mock_flag.allowed_clinics = None
        mock_flag.allowed_users = json.dumps([10, 20, 30])

        with _flag_lock:
            _flag_cache["user_flag"] = mock_flag

        result = is_enabled("user_flag", user_id=20)

        assert result is True

        with _flag_lock:
            _flag_cache.clear()

    def test_rollout_percentage_deterministic_for_same_user(self, mock_db):
        """Same user should always get same result for same flag."""
        from app.services.feature_flags import is_enabled, _flag_cache, _flag_lock

        mock_flag = MagicMock()
        mock_flag.name = "rollout_flag"
        mock_flag.enabled = True
        mock_flag.rollout_percentage = 50.0
        mock_flag.allowed_clinics = None
        mock_flag.allowed_users = None

        with _flag_lock:
            _flag_cache["rollout_flag"] = mock_flag

        # Same user should get consistent result
        results = [is_enabled("rollout_flag", user_id=12345) for _ in range(10)]

        assert all(r == results[0] for r in results)

        with _flag_lock:
            _flag_cache.clear()

    def test_rollout_deterministic_for_same_clinic_no_user(self, mock_db):
        """Clinic-scoped flags (checked with clinic_id and no user_id — e.g.
        rls_tenant_isolation) MUST be deterministic. Previously the no-user path
        fell back to random(), flipping tenant isolation on/off per call."""
        from app.services.feature_flags import is_enabled, _flag_cache, _flag_lock

        mock_flag = MagicMock()
        mock_flag.name = "rls_tenant_isolation"
        mock_flag.enabled = True
        mock_flag.rollout_percentage = 50.0
        mock_flag.allowed_clinics = None
        mock_flag.allowed_users = None
        with _flag_lock:
            _flag_cache["rls_tenant_isolation"] = mock_flag

        results = [is_enabled("rls_tenant_isolation", clinic_id=1) for _ in range(25)]
        assert all(r == results[0] for r in results), "clinic-scoped rollout must be stable"

        # A partial rollout must still split clinics roughly by percentage
        # (i.e. not all-on / all-off) — proves it's a real bucket, not a constant.
        enabled = sum(is_enabled("rls_tenant_isolation", clinic_id=c) for c in range(1, 201))
        assert 60 <= enabled <= 140, f"50% rollout over 200 clinics gave {enabled}"

        with _flag_lock:
            _flag_cache.clear()

    def test_rollout_boundaries_full_and_zero(self, mock_db):
        """0% never enables, 100% always enables — for a clinic-scoped check."""
        from app.services.feature_flags import is_enabled, _flag_cache, _flag_lock

        mock_flag = MagicMock()
        mock_flag.name = "canary_flag"
        mock_flag.enabled = True
        mock_flag.allowed_clinics = None
        mock_flag.allowed_users = None
        with _flag_lock:
            _flag_cache["canary_flag"] = mock_flag

        mock_flag.rollout_percentage = 0.0
        assert is_enabled("canary_flag", clinic_id=5) is False
        mock_flag.rollout_percentage = 100.0
        assert is_enabled("canary_flag", clinic_id=5) is True

        with _flag_lock:
            _flag_cache.clear()


class TestSeedDefaultFlags:
    """Test seed_default_flags function."""

    @pytest.fixture
    def mock_db(self):
        return MagicMock()

    def test_creates_missing_flags(self, mock_db):
        """Should create flags that don't exist."""
        from app.services.feature_flags import seed_default_flags, DEFAULT_FLAGS

        mock_db.query.return_value.filter.return_value.first.return_value = None
        mock_db.query.return_value.all.return_value = []

        seed_default_flags(mock_db)

        # Should add each flag
        assert mock_db.add.call_count == len(DEFAULT_FLAGS)
        mock_db.commit.assert_called_once()

    def test_skips_existing_flags(self, mock_db):
        """Should skip flags that already exist."""
        from app.services.feature_flags import seed_default_flags

        # All flags already exist
        mock_db.query.return_value.filter.return_value.first.return_value = MagicMock()
        mock_db.query.return_value.all.return_value = []

        seed_default_flags(mock_db)

        # Should not add any flags
        assert mock_db.add.call_count == 0


class TestDefaultFlags:
    """Test DEFAULT_FLAGS constant."""

    def test_default_flags_has_required_fields(self):
        """Each default flag should have required fields."""
        from app.services.feature_flags import DEFAULT_FLAGS

        required_fields = ["name", "description", "enabled", "rollout_percentage"]

        for flag in DEFAULT_FLAGS:
            for field in required_fields:
                assert field in flag, f"Flag {flag.get('name')} missing {field}"

    def test_default_flags_names_unique(self):
        """Flag names should be unique."""
        from app.services.feature_flags import DEFAULT_FLAGS

        names = [f["name"] for f in DEFAULT_FLAGS]
        assert len(names) == len(set(names))

    def test_rollout_percentage_valid(self):
        """Rollout percentage should be 0-100."""
        from app.services.feature_flags import DEFAULT_FLAGS

        for flag in DEFAULT_FLAGS:
            pct = flag["rollout_percentage"]
            assert 0 <= pct <= 100, f"Flag {flag['name']} has invalid rollout: {pct}"

    def test_validator_v2_flag_is_seeded_enabled(self):
        from app.services.feature_flags import DEFAULT_FLAGS

        validator_flag = next(f for f in DEFAULT_FLAGS if f["name"] == "validator_v2")

        assert validator_flag["enabled"] is True
        assert validator_flag["rollout_percentage"] == 100.0
