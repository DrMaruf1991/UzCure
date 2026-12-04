"""Production configuration must bind a policy to an explicitly approved hash."""
import copy
import json
from types import SimpleNamespace

import pytest

from app.features.plan_generation.jobs import worker
from app.features.plan_generation.policy.bundle import bundle_from_payload
from tests.bench.candidate import BENCH_POLICY_PAYLOAD


def configure(monkeypatch, payload, approved_hash='', environment='production'):
    import app.features.plan_generation.settings as settings
    monkeypatch.setenv('ENVIRONMENT', environment)
    # S1/ENV-1: signing is required by the declared class, not by the label.
    monkeypatch.setenv('DEPLOYMENT_CLASS', {'production': 'production', 'staging': 'staging'}.get(environment, 'test'))
    monkeypatch.setenv('WEBSITE_SLOT_NAME', 'Production')
    monkeypatch.setattr(settings, 'get_plan_v2_settings', lambda: SimpleNamespace(
        PLAN_V3_POLICY_BUNDLE=json.dumps(payload), PLAN_V3_APPROVED_POLICY_HASH=approved_hash))


def test_deployed_draft_cannot_be_loaded_as_approved_production_policy(monkeypatch):
    payload = copy.deepcopy(BENCH_POLICY_PAYLOAD)
    payload['approved_by'] = 'DRAFT for staging validation only - pending sign-off'
    payload['policy_version'] = 'uzcure-rehab-policy/2026-09-05-draft'
    configure(monkeypatch, payload)
    with pytest.raises(ValueError, match='approv'):
        worker._candidate_policy()


def test_policy_mutation_cannot_reuse_a_previous_approval(monkeypatch):
    original = copy.deepcopy(BENCH_POLICY_PAYLOAD)
    approved_hash = bundle_from_payload(original).policy_hash()
    changed = copy.deepcopy(original)
    changed['contradiction_policy']['default'] = 'PROCEED'
    assert bundle_from_payload(changed).policy_hash() != approved_hash
    configure(monkeypatch, changed, approved_hash)
    with pytest.raises(ValueError, match='hash'):
        worker._candidate_policy()


def test_exact_approved_policy_loads_without_changing_its_hash(monkeypatch):
    payload = copy.deepcopy(BENCH_POLICY_PAYLOAD)
    payload['approved_by'] = 'Example physician approval for unit test'
    approved_hash = bundle_from_payload(payload).policy_hash()
    configure(monkeypatch, payload, approved_hash)
    assert worker._candidate_policy().policy_hash() == approved_hash


def test_test_environment_can_validate_an_unapproved_bundle(monkeypatch):
    payload = copy.deepcopy(BENCH_POLICY_PAYLOAD)
    configure(monkeypatch, payload, environment='test')
    assert worker._candidate_policy().policy_hash() == bundle_from_payload(payload).policy_hash()


def test_matching_hash_does_not_override_explicit_draft_status(monkeypatch):
    payload = copy.deepcopy(BENCH_POLICY_PAYLOAD)
    payload['approved_by'] = 'DRAFT pending physician sign-off'
    configure(monkeypatch, payload, bundle_from_payload(payload).policy_hash())
    with pytest.raises(ValueError, match='unapproved'):
        worker._candidate_policy()


def test_future_effective_date_cannot_be_activated_early(monkeypatch):
    payload = copy.deepcopy(BENCH_POLICY_PAYLOAD)
    payload['approved_by'] = 'Example physician approval for unit test'
    payload['effective_date'] = '2099-01-01'
    configure(monkeypatch, payload, bundle_from_payload(payload).policy_hash())
    with pytest.raises(ValueError, match='not yet effective'):
        worker._candidate_policy()


def test_diagnostics_report_release_block_without_disclosing_policy_contents(monkeypatch):
    from app.features.plan_generation.infrastructure.configured_policy import generation_policy_condition

    configure(monkeypatch, copy.deepcopy(BENCH_POLICY_PAYLOAD))
    assert generation_policy_condition() == {'ok': False, 'status': 'approval_required'}
