"""N7: the in-memory (L1) evidence cache must apply the same max-age gate as the database row.

A row read from the database just inside EVIDENCE_CACHE_MAX_AGE_DAYS was kept in the 30-minute L1 cache and
served from there without the age check, so a stale row could ground a plan after its maximum age.
"""
from datetime import datetime, timedelta, timezone

from app.services import cached_evidence_store as store
from app.features.plan_generation.infrastructure.retrieval_permissions import PlanSourceUse
from app.features.plan_generation.domain.source_permissions import UsageContext


def _no_source_use():
    def unexpected_session():
        raise AssertionError("No source material may be used by this cache metadata test")
    return PlanSourceUse(UsageContext(clinic_id=1, patient_id=1, job_id="synthetic", plan_revision=0), unexpected_session)


class _NoDb:
    def query(self, *_args, **_kwargs):
        raise AssertionError("an L1 hit or a stale L1 entry must not need this test's database")


def _put(key_condition: str, refreshed: datetime) -> str:
    key = store._make_lookup_key(key_condition, "rehabilitation")
    with store._l1_lock:
        store._l1_cache[key] = {"condition": key_condition, "results": [{"pmid": "1"}],
                                "refreshed_at": str(refreshed)}
    return key


def test_a_stale_in_memory_entry_is_not_served(monkeypatch):
    from app.core.config import settings

    monkeypatch.setattr(settings, "EVIDENCE_CACHE_MAX_AGE_DAYS", 30, raising=False)
    key = _put("l1 stale probe", datetime.now(timezone.utc) - timedelta(days=31))

    class _EmptyDb:
        def query(self, *_a, **_k):
            class Q:
                def populate_existing(self):
                    return self

                def filter(self, *_a, **_k):
                    return self

                def first(self):
                    return None
            return Q()

    assert store.get_cached_evidence(_EmptyDb(), "l1 stale probe", permission_use=_no_source_use()) is None
    with store._l1_lock:
        assert key not in store._l1_cache


def test_a_fresh_in_memory_entry_requires_current_revocation_metadata(monkeypatch):
    from app.core.config import settings

    monkeypatch.setattr(settings, "EVIDENCE_CACHE_MAX_AGE_DAYS", 30, raising=False)
    _put("l1 fresh probe", datetime.now(timezone.utc) - timedelta(days=1))
    import pytest
    with pytest.raises(RuntimeError, match="database read unavailable"):
        store.get_cached_evidence(_NoDb(), "l1 fresh probe", permission_use=_no_source_use())
