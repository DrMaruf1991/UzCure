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


def test_retained_proposal_is_editable_content_the_doctor_sees(monkeypatch):
    """REWRITTEN 2026-10-11 (root G-A, owner rule: minimum safety layer). A
    proposal verification did not accept, retained for the doctor, is plan
    content the doctor edits or confirms by approving - like a draft exercise
    (G-B) - not a patient-safety risk named in the case. It reaches the doctor
    as an `editable_field` finding at its delivered path; it was a required
    decision only through the plan-level flag that made every finding one."""
    from app.features.plan_generation.application.candidate_runner import c4_findings
    from app.features.plan_generation.domain.findings import reconcile_dispositions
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
    proposals = [r for r in result['findings'] if r['code'] == 'CLINICAL_PROPOSAL_AWAITING_DOCTOR']
    assert proposals and {r['gate'] for r in proposals} == {'editable_field'}
    assert reconcile_dispositions(result, []) == []
