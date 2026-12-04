"""NEVER-FAIL admission and configuration (owner 2026-10-04): never a refusal.

e11: a signed bundle that does not permit the case to go to the configured
provider holds the worker's claims (jobs wait `queued`) and alerts the operator
once; it is no longer a privacy BLOCK met after the job was claimed.
"""

from __future__ import annotations

import pytest

from app.features.plan_generation.infrastructure import configured_policy
from app.features.plan_generation.jobs import worker
from app.features.plan_generation.policy.bundle import bundle_from_payload
from tests.bench.candidate import BENCH_POLICY_PAYLOAD


def test_a_bundle_that_does_not_permit_the_provider_holds_every_claim(monkeypatch, caplog):
    bench_only = bundle_from_payload(BENCH_POLICY_PAYLOAD)  # privacy policy names the bench provider only
    monkeypatch.setattr(configured_policy, "load_configured_policy", lambda: bench_only)
    monkeypatch.setattr(configured_policy, "_ALERTED", set())
    with caplog.at_level("ERROR"):
        with pytest.raises(configured_policy.ProviderDispatchNotPermitted):
            configured_policy.require_generation_policy()
        assert worker._policy_allows_claims() is False
        with pytest.raises(configured_policy.ProviderDispatchNotPermitted):
            configured_policy.require_generation_policy()
    alerts = [r.getMessage() for r in caplog.records if "code=PROVIDER_DISPATCH_NOT_PERMITTED" in r.getMessage()]
    assert len(alerts) == 1 and "provider=openai" in alerts[0]


def test_the_configured_test_bundle_still_opens_the_claims():
    configured_policy.require_generation_policy()
    assert worker._policy_allows_claims() is True


def test_a_tenancy_violation_stays_a_stop_and_alerts_the_operator(caplog):
    """Security: the snapshot is refused and the operator is told. Since ROOT W-5
    (2026-10-11) the GENERATION stops too: the job ends failed/TENANCY_VIOLATION
    before any provider request (tests/features/plan_generation/jobs/
    test_an_unverifiable_snapshot_stops_the_job.py); NEVER-FAIL d32 is retired."""
    from app.features.plan_generation.domain.errors import TenancyViolation
    from app.features.plan_generation.infrastructure.patient_context_snapshot import (
        SNAPSHOT_SCHEMA,
        snapshot_sources,
    )

    swapped = {"schema_version": SNAPSHOT_SCHEMA, "subject": {"patient_id": 2, "clinic_id": 9, "doctor_id": 1}, "sources": []}
    with caplog.at_level("ERROR"):
        with pytest.raises(TenancyViolation):
            snapshot_sources(swapped, patient_id=1, clinic_id=1, doctor_id=1)
    alerts = [r.getMessage() for r in caplog.records if "code=TENANCY_VIOLATION" in r.getMessage()]
    assert alerts == [alerts[0]] and "reason=subject_mismatch" in alerts[0]
