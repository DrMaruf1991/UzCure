"""A source grant refusal can be disclosed; server authority failures cannot."""
from types import SimpleNamespace
from app.features.plan_generation.application.evidence_gaps import classify_source_failure, source_gap_row
from app.features.plan_generation.infrastructure.source_permission_repo import PermissionAuthorityError, SourceUseRefused

def test_only_a_source_decision_is_a_permission_gap():
    denied = SourceUseRefused('denied', reasons=('NO_ACTIVE_GRANT',), source='pubmed/eutils-search')
    failure = classify_source_failure(denied)
    assert failure['reason'] == 'permission_required'
    query = SimpleNamespace(query_id='q1', domain='rehabilitation', safety_domain='', drugs=(), intervention='patient-specific question', condition='')
    row = source_gap_row(query, failure, stage='question')
    assert row['query_id'] == 'q1' and row['reason'] == 'permission_required'
    assert row['permission']['reasons'] == ['NO_ACTIVE_GRANT']

def test_missing_context_and_lost_claim_are_not_empty_evidence():
    for reason in ('WORKER_CONTEXT_REQUIRED', 'WORKER_CLAIM_LOST', 'LINEAGE_MISMATCH'):
        error = PermissionAuthorityError('authority invalid', reasons=(reason,), source='pubmed/eutils-search')
        assert classify_source_failure(error) is None
    assert classify_source_failure(RuntimeError('unexpected failure')) is None
