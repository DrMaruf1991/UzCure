"""Exercise the shipped staging policy, not a test-only execution override."""
import asyncio
import json
from pathlib import Path

import pytest

from app.features.plan_generation.application.candidate_pipeline import CandidatePipeline
from app.features.plan_generation.policy.bundle import bundle_from_payload
from tests.bench import candidate_hooks
from tests.bench.fixtures import BenchEvidence, BenchExerciseRepo
from tests.bench.schema_double import SchemaDrivenProvider
from tests.unit.test_candidate_three_stage_pipeline import CASE
from tests.never_fail_support import no_authored_content


def policy_payload():
    return json.loads((Path(__file__).resolve().parents[2] /
        'policy_bundles/uzcure-rehab-policy-2026-10-03.staging.json').read_text(encoding='utf-8'))


def test_staging_policy_changes_routing_without_claiming_clinical_approval():
    payload = policy_payload()
    assert 'staging' in payload['policy_version']
    assert 'draft' in payload['approved_by'].lower()
    assert payload['evidence_source_requirements']['evidence_need_contract'] == 'typed-v1'
    assert payload['evidence_source_requirements']['external_search_mode'] == 'required_only'
    assert payload['evidence_source_requirements']['allow_empty_external_pack'] is False
    assert payload['delivery_signoff_requirements']['logical_llm_calls'] == 3
    bundle_from_payload(payload)


def test_staging_policy_preserves_existing_clinical_and_delivery_rules():
    previous = json.loads((Path(__file__).resolve().parents[2] /
        'policy_bundles/uzcure-rehab-policy-2026-10-02.candidate.json').read_text(encoding='utf-8'))
    current = policy_payload()
    current['evidence_source_requirements'].pop('evidence_need_contract')
    for key in ('policy_version', 'effective_date', 'approved_by'):
        previous.pop(key)
        current.pop(key)
    assert current == previous


def test_staging_experiment_cannot_become_production_approval_by_hashing_it(monkeypatch):
    from types import SimpleNamespace
    from app.features.plan_generation import settings
    from app.features.plan_generation.infrastructure.configured_policy import load_configured_policy
    from app.features.plan_generation.policy.bundle import PolicyBundleError
    payload = policy_payload()
    monkeypatch.setenv('ENVIRONMENT', 'production')
    monkeypatch.setenv('DEPLOYMENT_CLASS', 'production')  # S1/ENV-1: the class decides
    monkeypatch.setattr(settings, 'get_plan_v2_settings', lambda: SimpleNamespace(
        PLAN_V3_POLICY_BUNDLE=payload,
        PLAN_V3_APPROVED_POLICY_HASH=bundle_from_payload(payload).policy_hash(),
    ))
    with pytest.raises(PolicyBundleError, match='unapproved bundle'):
        load_configured_policy()


@pytest.mark.parametrize('language', ['en', 'ru', 'uz', 'uz-cyrl'])
@pytest.mark.parametrize('state,queries,calls', [
    ('SUPPORTED', 0, 3), ('PATIENT_FACT_MISSING', 0, 3),
    ('INTERNAL_ASSET_GAP', 0, 3), ('CONFLICTING_SUPPORT', 0, 3),
    ('CLINICAL_EVIDENCE_GAP', 2, 3), ('TECHNICAL_FAILURE', 0, 1),
])
def test_actual_staging_policy_routes_only_knowledge_gaps(language, state, queries, calls, monkeypatch):
    monkeypatch.setattr(candidate_hooks, 'AUTHORED_STATEMENT_COUNT', 3)
    def assess(req, value):
        value = candidate_hooks.assess(req, value)
        for query in value['evidence_queries']:
            query.update(status='REQUIRED', need_state=state)
        return value
    provider = SchemaDrivenProvider(hooks={**candidate_hooks.HOOKS, 'assess_patient_context': assess})
    evidence = BenchEvidence()
    pipe = CandidatePipeline(llm=provider, evidence_retriever=evidence,
        exercise_repo=BenchExerciseRepo(), policy=bundle_from_payload(policy_payload()), provider_name='openai')
    out = asyncio.run(pipe.run(case_text=CASE, target_language=language, source_ids=['src-1', 'src-2']))
    assert len(evidence.retrievals) == queries
    assert len(provider.calls) == calls
    if state == 'TECHNICAL_FAILURE':
        assert out.disposition == 'TECHNICAL_FAILURE'
        assert no_authored_content(out.artifact)
    else:
        assert out.disposition == 'PROCEED', out.findings
        assert len(out.logical_stages) == 3
        assert out.artifact['recommendation_coverage']['language'] == language
        assert out.artifact['policy_version'] == policy_payload()['policy_version']
