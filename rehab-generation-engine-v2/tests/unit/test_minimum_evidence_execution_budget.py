"""Offline policy and deadline regressions; never invoke an external source."""
import importlib

from app.features.plan_generation.policy.execution_contract import ExecutionContract
from app.features.plan_generation.policy.bundle import bundle_from_payload
from tests.bench.candidate import BENCH_POLICY_PAYLOAD


def test_required_only_is_explicit_so_historical_policy_meaning_does_not_change():
    from copy import deepcopy
    assert not ExecutionContract.from_bundle(bundle_from_payload(BENCH_POLICY_PAYLOAD)).minimum_evidence
    payload = deepcopy(BENCH_POLICY_PAYLOAD)
    payload.setdefault('evidence_source_requirements', {})['external_search_mode'] = 'required_only'
    assert ExecutionContract.from_bundle(bundle_from_payload(payload)).minimum_evidence


def test_evidence_cannot_consume_author_and_verifier_time():
    module = importlib.import_module('app.features.plan_generation.application.dispatch_budget')
    function = getattr(module, 'evidence_time_budget', None)
    actual = function(configured=60, batches=3, remaining=40) if function else 60 * 3
    assert actual <= 15


def test_evidence_batch_count_cannot_multiply_total_source_allowance():
    module = importlib.import_module('app.features.plan_generation.application.dispatch_budget')
    function = getattr(module, 'evidence_time_budget', None)
    from app.features.plan_generation.application.dispatch_budget import STAGE_RESERVE_SECONDS
    # Enough left after the author and verifier reserves that only the batch rule can bind.
    remaining = STAGE_RESERVE_SECONDS["evidence_retrieval"] + 60
    actual = function(configured=10, batches=3, remaining=remaining) if function else 10 * 3
    assert actual == 10


def test_required_only_tells_the_assessor_a_gap_is_disclosed_never_a_reason_to_relax_a_need():
    from tests.unit.test_repair_gate_does_not_hold_on_bookkeeping import _pipeline
    from tests.bench.schema_double import SchemaDrivenProvider
    pipeline = _pipeline(SchemaDrivenProvider())
    pipeline._execution = ExecutionContract(minimum_evidence=True)
    prompt = pipeline._assessment_prompt()
    assert 'remain blocking' not in prompt
    assert 'disclosed to the doctor as an evidence gap' in prompt
    assert 'Never mark a need optional merely to permit authorship' in prompt
