"""Replay the unsupported-author/supported-verifier shape measured in UZ case 3."""
import json
from copy import deepcopy

import pytest

from tests.bench import candidate_hooks
from tests.unit.test_october_policy_execution import run

# Verbatim typed constraints from roots-candidate-3/provider-transcript.json.
MISSING = ['Joriy yelka harakati cheklovlari',
           'Ushbu mashqning takrorlar soni va xavfsiz harakat chegarasi']
QUESTION = 'Yelka uchun ruxsat etilgan harakat chegarasi va mashq miqdorini belgilang.'


def test_refresh_keeps_constraints_separate_from_admitted_support():
    from app.features.plan_generation.application.candidate_pipeline import with_plan_leaf_claims
    plan = candidate_hooks.delivered_plan([None], language='en')
    path = 'phases.0.exercises.0'
    constraint = {'claim_path': path, 'support_state': 'UNSUPPORTED',
                  'missing_support': MISSING, 'clarification_request': QUESTION}
    first = with_plan_leaf_claims([], plan, authored_constraints=[constraint])
    refreshed = with_plan_leaf_claims(first, plan)
    row = next(row for row in refreshed if row['claim_path'] == path)
    assert row['authored_constraints'] == [constraint]
    assert row['support_state'] == 'UNSUPPORTED' and row['support'] == []


@pytest.mark.parametrize('remove_first', [False, True])
def test_author_constraints_remain_reviewable_when_verifier_supports_conditional_leaf(monkeypatch, remove_first):
    monkeypatch.setattr(candidate_hooks, 'AUTHORED_STATEMENT_COUNT', 12)
    path = 'phases.0.exercises.' + ('1' if remove_first else '0')
    seen = {}
    def author(req, value):
        value = candidate_hooks.author(req, value)
        if remove_first:
            first = value['plan']['phases'][0]['exercises'][0]
            second = deepcopy(first)
            second['notes'] = 'Distinct retained task, pending explicit Doctor parameters.'
            value['plan']['phases'][0]['exercises'] = [first, second]
        value['statements'] = [s for s in value['statements'] if s['claim_path'] != path]
        value['statements'].append({
            'claim_path': path, 'text': 'Conditional task; parameters are not established.',
            'provenance': {'channel': 'PATIENT_FACT', 'patient_fact_id': 'case_history'},
            'support_state': 'UNSUPPORTED', 'missing_support': MISSING,
            'clarification_request': QUESTION,
        })
        return value
    def verify(req, value):
        payload = json.loads(req.user_message)
        seen.update({r['claim_path']: r for r in payload['claims']})
        value = candidate_hooks.verify(req, value)
        for row in value['verdicts']:
            if row['claim_path'] == path:
                row.update(verdict='SUPPORTED', reason_codes=['SOURCE_RECOMMENDATION_ENTAILED'], repairable=False)
            elif remove_first and row['claim_path'] == 'phases.0.exercises.0':
                row.update(verdict='CONTRADICTED', reason_codes=['CONTRADICTED'], repairable=False)
        return value
    outcome, _, _ = run(hooks={'author_grounded_rehabilitation_plan': author,
                              'verify_complete_artifact': verify})
    assert outcome.disposition == 'PROCEED', outcome.findings
    assert outcome.physical_calls == 3 and not outcome.repair_used
    claim = seen[path]
    assert claim['support_state'] == 'UNSUPPORTED'
    constraint = claim['authored_constraints'][0]
    assert constraint['missing_support'] == MISSING
    assert constraint['clarification_request'] == QUESTION
    assert 'provenance' not in constraint  # an unadmitted citation never becomes support
    proposal = outcome.artifact['doctor_review_proposals']['phases.0.exercises.0']
    assert proposal['original_path'] == path
    assert proposal['verified'] is False and proposal['verdict'] == 'SUPPORTED'
    assert proposal['verdicts'] == ['SUPPORTED']
    assert set(proposal['reason_codes']) == {'SOURCE_RECOMMENDATION_ENTAILED', 'AUTHOR_CONSTRAINTS_UNRESOLVED'}
    assert proposal['authored_constraints'][0] == constraint
    findings = [f for f in outcome.findings if f.get('kind') == 'clinical_proposal_awaiting_doctor'
                and path in f.get('paths', [])]
    assert findings and QUESTION in findings[0]['detail']
    from app.features.plan_generation.application.candidate_runner import c4_findings
    from app.features.plan_generation.domain.findings import reconcile_dispositions
    result = {'__meta': {'artifact': outcome.artifact},
              'findings': [r.model_dump() for r in c4_findings(outcome.findings)]}
    # REWRITTEN 2026-10-11 (root G-A, owner rule: minimum safety layer): the
    # unresolved requirement reaches the doctor as an editable finding on the
    # retained content (gate editable_field), confirmed or edited by approving;
    # it was a required decision only through the plan-level flag that made
    # every finding one (staging hip 092c21f0: 21 blocking tasks).
    rows = [r for r in result['findings'] if r['code'] == 'CLINICAL_PROPOSAL_AWAITING_DOCTOR']
    assert rows and {r['gate'] for r in rows} == {'editable_field'}
    assert reconcile_dispositions(result, []) == []


@pytest.mark.parametrize("constraint_field", ["clarification_request", "missing_support"])
def test_supported_author_still_carries_unresolved_requirements_to_doctor(monkeypatch, constraint_field):
    """Replay the supported-but-conditional statement shape captured in final RU case 2."""
    monkeypatch.setattr(candidate_hooks, "AUTHORED_STATEMENT_COUNT", 12)
    question = "Подтвердите разрешённую нагрузку, потребность в ортезах и пригодность подвесной системы."
    path = "phases.0.exercises.0"
    seen = {}
    def author(req, value):
        value = candidate_hooks.author(req, value)
        value["statements"] = [row for row in value["statements"] if row["claim_path"] != path]
        value["statements"].append({
            "claim_path": path, "text": "A supported recommendation still requires current parameters.",
            "provenance": {"channel": "PATIENT_FACT", "patient_fact_id": "case_history"},
            "support_state": "SUPPORTED",
            constraint_field: [question] if constraint_field == "missing_support" else question,
        })
        value["statements"].append(deepcopy(value["statements"][-1]))
        return value
    def verify(req, value):
        seen.update({row["claim_path"]: row for row in json.loads(req.user_message)["claims"]})
        return candidate_hooks.verify(req, value)
    outcome, _, _ = run(hooks={"author_grounded_rehabilitation_plan": author,
                              "verify_complete_artifact": verify})
    assert outcome.disposition == "PROCEED"
    assert outcome.physical_calls == 3 and not outcome.repair_used
    claim = seen[path]
    assert claim["support_state"] == "SUPPORTED", "An outstanding decision must not relabel admitted evidence"
    assert len(claim["authored_constraints"]) == 1, "Grouping duplicated support must not duplicate the outstanding decision"
    assert claim["authored_constraints"][0]["support_state"] == "SUPPORTED"
    assert question in json.dumps(claim["authored_constraints"], ensure_ascii=False)
    assert "provenance" not in claim["authored_constraints"][0]
    proposal = outcome.artifact["doctor_review_proposals"][path]
    assert proposal["verified"] is False
    assert proposal["verdict"] == "SUPPORTED"
    from app.features.plan_generation.application.candidate_runner import to_generation_outcome
    from app.features.plan_generation.jobs.worker import _outcome_to_result
    from app.features.plan_generation.api.routes import operator_free_result
    from app.features.plan_generation.domain.findings import reconcile_dispositions
    doctor = operator_free_result(_outcome_to_result(to_generation_outcome(outcome, "en")))
    assert question in json.dumps(doctor, ensure_ascii=False)
    assert doctor["__meta"]["artifact"]["doctor_review_proposals"][path]["authored_constraints"] == proposal["authored_constraints"]
    # REWRITTEN 2026-10-11 (root G-A, owner rule: minimum safety layer): the
    # unresolved requirement reaches the doctor as an editable finding on the
    # retained content (gate editable_field), confirmed or edited by approving;
    # it was a required decision only through the plan-level flag that made
    # every finding one (staging hip 092c21f0: 21 blocking tasks).
    rows = [r for r in doctor["findings"] if r["code"] == "CLINICAL_PROPOSAL_AWAITING_DOCTOR"]
    assert rows and {r["gate"] for r in rows} == {"editable_field"}
    assert reconcile_dispositions(doctor, []) == []
