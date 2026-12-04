"""Configuration readiness is separate from serving and measured clinical capability."""

import pytest


@pytest.mark.parametrize(
    "failed", ["database", "provider_credentials", "clinical_policy", "dispatcher", "queue"]
)
def test_each_required_dependency_blocks_admission_readiness(failed):
    from app.features.plan_generation.infrastructure.generation_readiness import (
        readiness_from_checks,
    )

    checks = dict(
        database=True, provider_credentials=True, clinical_policy=True, dispatcher=True, queue=True
    )
    checks[failed] = False
    result = readiness_from_checks(checks)
    assert result["status"] == "BLOCKED"
    assert not result["generation_admission_ready"]
    assert not result["end_to_end_generation_verified"]


def test_unknown_worker_is_not_a_positive_readiness_result():
    from app.features.plan_generation.infrastructure.generation_readiness import (
        readiness_from_checks,
    )

    checks = dict(
        database=True, provider_credentials=True, clinical_policy=True, dispatcher=None, queue=True
    )
    assert readiness_from_checks(checks)["status"] == "UNKNOWN"


def test_configured_dependencies_do_not_claim_live_or_four_language_success():
    from app.features.plan_generation.infrastructure.generation_readiness import (
        readiness_from_checks,
    )

    checks = dict(
        database=True, provider_credentials=True, clinical_policy=True, dispatcher=True, queue=True
    )
    result = readiness_from_checks(checks)
    assert result["status"] == "CONFIGURATION_READY" and result["generation_admission_ready"]
    assert not result["end_to_end_generation_verified"]
    assert result["unverified"] == [
        "provider_reachability",
        "external_evidence_reachability",
        "clinical_output",
        "four_language_equivalence",
    ]


def test_collection_never_constructs_provider_or_exposes_configuration_error(monkeypatch):
    from app.features.plan_generation.infrastructure import generation_readiness as module

    monkeypatch.setattr(
        module,
        "_provider_configured",
        lambda: (_ for _ in ()).throw(RuntimeError("SECRET_SENTINEL")),
    )
    monkeypatch.setattr(module, "_policy_conditions", lambda: (False, False))
    result = module.generation_configuration_readiness(
        db_available=True, worker_running=True, queue_responding=True
    )
    assert result["checks"]["provider_credentials"] is None
    assert "SECRET_SENTINEL" not in str(result)
    assert result["status"] == "BLOCKED"


def test_policy_condition_refuses_configured_but_dispatch_disallowed_bundle(monkeypatch):
    from types import SimpleNamespace
    from app.features.plan_generation.infrastructure import configured_policy as module

    bundle = SimpleNamespace(policy_version="configured", policy_hash=lambda: "a" * 64)
    monkeypatch.setattr(module, "load_configured_policy", lambda: bundle)

    def refused():
        raise module.ProviderDispatchNotPermitted("SECRET_POLICY_DETAILS")

    monkeypatch.setattr(module, "require_generation_policy", refused)
    result = module.generation_policy_condition()
    assert result == {"ok": False, "status": "approval_required"}
