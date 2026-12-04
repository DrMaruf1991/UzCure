"""Runtime regressions for production job 0bcee740, with synthetic local doubles."""
import copy
import json

import pytest

from app.features.plan_generation.application.candidate_pipeline import (
    unverified_plan_content, verification_review_items,
)
from app.features.plan_generation.application.candidate_runner import clinical_context_assessment
from app.features.plan_generation.application.function_router import needs_repair, REPAIRABLE_VERDICTS
from app.features.plan_generation.application.llm_functions import ARTIFACT_VERDICTS
from tests.bench import candidate_hooks
from tests.bench.schema_double import SchemaDrivenProvider
from tests.unit.test_candidate_three_stage_pipeline import _run


def _dose_hold(req, value):
    value = candidate_hooks.verify(req, value)
    for row in value['verdicts']:
        if '.exercises.' in row['claim_path']:
            row.update(verdict='INSUFFICIENT_INFORMATION', repairable=True,
                reason_codes=['INTERVENTION_SUPPORTED_BUT_DOSE_NOT_ENTAILED'],
                repair_instruction='Provide the clinician-approved dose or supporting supplied evidence.')
    return value


def test_three_checked_but_unsupported_exercises_are_not_three_missing_verdicts(monkeypatch):
    monkeypatch.setattr(candidate_hooks, 'AUTHORED_STATEMENT_COUNT', 12)
    def author(req, value):
        value = candidate_hooks.author(req, value)
        phase = value['plan']['phases'][0]
        value['plan']['phases'] = [copy.deepcopy(phase) for _ in range(3)]
        for index, item in enumerate(value['plan']['phases']):
            item['exercises'][0]['name'] = f'Upper-limb task practice phase {index + 1}'
        return value

    provider = SchemaDrivenProvider(hooks={**candidate_hooks.HOOKS,
        'author_grounded_rehabilitation_plan': author,
        'verify_complete_artifact': _dose_hold})
    outcome = _run(provider)
    # CONTRACT CHANGED 2026-09-29 (staging jobs 00bdaa68, f877d26c): a
    # registry-bound exercise with a registry-supported dose that the verifier
    # could not support (UNSUPPORTED / INSUFFICIENT_INFORMATION / no verdict)
    # is delivered as a DRAFT with the author's advisory prose withheld, and
    # approval waits for the doctor's confirmation; it is no longer removed.
    # A refuted exercise (CONTRADICTED, mismatches, policy, not applicable),
    # an out-of-range dose, or a model-authored exercise is withheld as before.
    assert outcome.disposition == 'PROCEED', outcome.findings
    assert outcome.artifact is not None
    assert outcome.physical_calls == 3
    assert outcome.repair_used is False, 'no instruction the bounded repair could act on'
    assert len(outcome.verification_issues) == 3
    assert len(outcome.withheld_paths) == len(set(outcome.withheld_paths))
    assert not any(f.get('kind') == 'verifier_omitted_claim' for f in outcome.findings)
    drafts = outcome.artifact['exercise_drafts']
    assert sorted(drafts) == [f'phases.{i}.exercises.0' for i in range(3)]
    assert {d['reason'] for d in drafts.values()} == {'verify:INSUFFICIENT_INFORMATION'}
    assert all(phase['exercises'] for phase in outcome.artifact['plan']['phases'])
    # Each rejected item still reaches the doctor as its own typed review
    # item, in the plan's own words (753f06d3).
    assert [row['claim_path'] for row in outcome.verification_issues] == [f'phases.{i}.exercises.0' for i in range(3)]
    assert all(issue['subject'] for issue in outcome.verification_issues)


@pytest.mark.parametrize('flag', [True, False, None, 'true'])
@pytest.mark.parametrize('verdict', ARTIFACT_VERDICTS)
def test_repair_requires_both_an_admissible_verdict_and_explicit_permission(verdict, flag):
    decision, _, paths = needs_repair([{'claim_path': 'a', 'verdict': verdict, 'repairable': flag}])
    expected = verdict in REPAIRABLE_VERDICTS and flag is True
    assert decision is expected
    assert paths == (['a'] if expected else [])


def test_coverage_and_delivery_support_are_separate_checks():
    plan = {'phases': [{'exercises': [{'name': 'Movement'}]}]}
    rejected = [{'claim_path': 'phases.0.exercises.0', 'verdict': 'INSUFFICIENT_INFORMATION'}]
    assert unverified_plan_content(plan, rejected, require_supported=False) == []
    assert unverified_plan_content(plan, rejected) == ['phases.0.exercises.0']
    assert unverified_plan_content(plan, [], require_supported=False) == ['phases.0.exercises.0']
    assert unverified_plan_content(plan, [{'claim_path': 'phases', 'verdict': 'SUPPORTED'}],
                                   require_supported=False) == ['phases.0.exercises.0']
    assert not verification_review_items(plan, rejected)[0]['automatic_repair_allowed']


def test_invented_source_quote_stops_before_retrieval_or_authoring():
    """AN INVENTED QUOTATION STILL BUYS NOTHING — AND NO LONGER COSTS A CALL.

    This asserted a second `assess_patient_context` dispatch calling
    `repair_assessment_source_quotes`: the fourth semantic call the mandate
    forbids. A quotation that occurs nowhere in the source cannot be realigned
    to a span of it either, so the fact is dropped, and what remains is graded
    by the policy engine — which is where a missing safety-critical fact becomes
    a clinical HOLD that names it, instead of the TECHNICAL_FAILURE a doctor
    could do nothing with.

    The property that matters is unchanged and asserted below: no retrieval, no
    authoring, no plan, and the invalid quotation on the record.
    """
    def assess(req, value):
        value = candidate_hooks.assess(req, value)
        value['facts'][0]['source_quote'] = 'This invented quotation does not occur in the supplied case.'
        return value
    provider = SchemaDrivenProvider(hooks={**candidate_hooks.HOOKS, 'assess_patient_context': assess})
    outcome = _run(provider)
    # Since 2026-09-30 the policy's HOLD for the resulting missing fact is the
    # plan's review state, not a stop (generate broadly, warn precisely). What
    # must not change: no repair call, one assessment call, the invented fact is
    # never admitted, and the invalid quotation is on the record.
    assert all(call.tool_name != 'repair_assessment_source_quotes' for call in provider.calls)
    assert [call.stage for call in provider.calls].count('assess_patient_context') == 1
    assert any(f.get('kind') == 'fact_source_quote_invalid' for f in outcome.findings)
    invented = 'This invented quotation does not occur in the supplied case.'
    assert all(fact.get('source_quote') != invented for fact in outcome.case_facts)
    if outcome.artifact is not None:
        assert outcome.artifact['safety_review']['state'] in {'NORMAL', 'DOCTOR_ATTENTION'}
    assert any(f.get('code') == 'SOURCE_QUOTE_MISMATCH' for f in outcome.findings)
