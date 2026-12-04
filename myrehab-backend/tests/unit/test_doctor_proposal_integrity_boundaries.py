"""A soft verdict cannot launder an existing technical-integrity failure."""
import pytest

from app.features.plan_generation.application.llm_functions import ARTIFACT_VERDICTS
from tests.bench import candidate_hooks
from tests.unit.test_october_policy_execution import run

SOFT = {'SUPPORTED', 'NOT_APPLICABLE', 'UNSUPPORTED', 'INSUFFICIENT_INFORMATION'}


@pytest.mark.parametrize('hard_code', sorted(set(ARTIFACT_VERDICTS) - SOFT))
def test_soft_status_with_hard_integrity_reason_is_not_a_doctor_proposal(monkeypatch, hard_code):
    monkeypatch.setattr(candidate_hooks, 'AUTHORED_STATEMENT_COUNT', 12)
    path = 'phases.0.exercises.0'
    def verify(req, value):
        value = candidate_hooks.verify(req, value)
        for row in value['verdicts']:
            if row['claim_path'] == path:
                row.update(verdict='NOT_APPLICABLE', repairable=False, reason_codes=[hard_code])
        return value
    outcome, _, _ = run(hooks={'verify_complete_artifact': verify})
    assert path in outcome.withheld_paths
    assert not any(row.get('original_path', key) == path for key, row in
                   (outcome.artifact or {}).get('doctor_review_proposals', {}).items())


def test_soft_status_does_not_restore_wrong_script_prose(monkeypatch):
    monkeypatch.setattr(candidate_hooks, 'AUTHORED_STATEMENT_COUNT', 12)
    path = 'phases.0.goal'
    def author(req, value):
        value = candidate_hooks.author(req, value)
        value['plan']['phases'][0]['goal'] = 'Восстановить самостоятельную ходьбу и повседневную активность.'
        return value
    def verify(req, value):
        value = candidate_hooks.verify(req, value)
        for row in value['verdicts']:
            if row['claim_path'] == path:
                row.update(verdict='NOT_APPLICABLE', repairable=False, reason_codes=['UNESTABLISHED'])
        return value
    outcome, _, _ = run(hooks={'author_grounded_rehabilitation_plan': author,
                              'verify_complete_artifact': verify})
    assert path in outcome.withheld_paths
    assert path not in (outcome.artifact or {}).get('doctor_review_proposals', {})


def test_retained_proposal_cannot_skip_explicit_doctor_decision(monkeypatch):
    from app.features.plan_generation.application.candidate_runner import c4_findings
    from app.features.plan_generation.domain.findings import DispositionsIncomplete, reconcile_dispositions
    monkeypatch.setattr(candidate_hooks, 'AUTHORED_STATEMENT_COUNT', 12)
    def verify(req, value):
        value = candidate_hooks.verify(req, value)
        for row in value['verdicts']:
            if row['claim_path'] == 'phases.0.goal':
                row.update(verdict='NOT_APPLICABLE', repairable=False,
                           reason_codes=['POPULATION_UNESTABLISHED'])
        return value
    outcome, _, _ = run(hooks={'verify_complete_artifact': verify})
    assert outcome.artifact['doctor_review_proposals']
    result = {'__meta': {'artifact': outcome.artifact},
              'findings': [row.model_dump() for row in c4_findings(outcome.findings)]}
    with pytest.raises(DispositionsIncomplete):
        reconcile_dispositions(result, [])
