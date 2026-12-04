"""Live hip case: FX_GAIT_RETRAIN_001 existed but vanished before verification."""
import pytest

from app.features.plan_generation.application.candidate_pipeline import CandidatePipeline


@pytest.mark.parametrize('identifier', [
    'FX_GAIT_RETRAIN_001', 'PT_BALANCE_01', 'X_01',
    '8d1f452e-7557-4520-83ec-f2ef25c96307', 'HIP_FX_WALKING_001',
])
def test_structured_registry_identity_is_opaque_and_survives_translation(identifier, monkeypatch):
    pipe = CandidatePipeline.__new__(CandidatePipeline)
    monkeypatch.setattr(pipe, '_candidate_row', lambda candidate, target_language='en': candidate)
    candidates = [
        {'registry_id': identifier, 'name': 'Canonical exercise name'},
        {'registry_id': 'HIP_OTHER_001', 'name': 'Other canonical exercise'},
        {'registry_id': 'UNUSED_EXERCISE_001', 'name': 'Not prescribed'},
    ]
    plan = {'phases': [{'exercises': [
        {'exercise_id': identifier, 'name': 'Синиқдан кейин юриш қадамини қайта ўргатиш'},
        {'exercise_id': 'HIP_OTHER_001', 'name': 'Бошқа машқ'},
    ]}]}
    kept, omitted = pipe._verifier_candidates(candidates, plan)
    assert [row['registry_id'] for row in kept] == [identifier, 'HIP_OTHER_001']
    assert omitted == 1


def test_structured_evidence_and_verdict_source_lists_are_retained():
    cited = CandidatePipeline._cited_identifiers({
        'evidence_ids': ['local-guideline:rehab-v2'],
        'source_ids': ['FX_GAIT_RETRAIN_001'],
        'nested': {'pmid': '36070134'},
    })
    assert {'local-guideline:rehab-v2', 'fx_gait_retrain_001', '36070134'} <= cited
