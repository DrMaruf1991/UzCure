"""Reproduce staging's stripped proposal metadata and idless draft bypass."""
import asyncio
from copy import deepcopy

import pytest

from app.features.plan_generation.api.routes import _clinical_result_view
from app.features.plan_generation.application.approval_use_case import (
    EditPlanUseCase, exercise_drafts_awaiting_doctor,
)
from app.features.plan_generation.domain.entities import GeneratedPlan
from tests.unit.test_a_refused_registry_exercise_is_a_doctor_draft_not_a_lost_plan import (
    _plan_with_drafts, _EditRepo, _edit,
)


def _stored_public_plan():
    original = _plan_with_drafts()
    typed = GeneratedPlan.model_validate(original)
    public = typed.to_api_dict()
    public['__meta'] = deepcopy(original['__meta'])
    public['__meta']['exercise_provenance'] = typed.exercise_provenance()
    return public


def test_doctor_serializer_keeps_proposal_constraints_but_not_operator_artifact():
    result = _stored_public_plan()
    artifact = result['__meta']['artifact']
    proposal = {'verified': False, 'verdict': 'SUPPORTED', 'original_path': 'phases.0.exercises.0',
                'authored_constraints': [{'support_state': 'UNSUPPORTED',
                                          'missing_support': ['Dose requires Doctor decision'],
                                          'clarification_request': 'Confirm the dose.'}]}
    artifact.update(doctor_review_proposals={'phases.0.exercises.0': proposal},
                    requires_verification_findings_review=True,
                    artifact_signature='operator-only-signature', statements=[{'text': 'operator-only-raw'}])
    view = _clinical_result_view(result)
    public = view['__meta']['artifact']
    assert public['doctor_review_proposals'] == artifact['doctor_review_proposals']
    assert public['requires_verification_findings_review'] is True
    assert 'artifact_signature' not in public and 'statements' not in public


def test_public_serialization_cannot_make_unconfirmed_drafts_disappear():
    result = _stored_public_plan()
    assert 'exercise_id' not in result['phases'][0]['exercises'][0]
    assert exercise_drafts_awaiting_doctor(result) == ['phases.0.exercises.0', 'phases.0.exercises.1']
    assert exercise_drafts_awaiting_doctor(_clinical_result_view(result)) == exercise_drafts_awaiting_doctor(result)


def test_doctor_confirmation_resolves_idless_public_draft():
    repo = _EditRepo(_stored_public_plan())
    edited = deepcopy(repo.rec.result)
    edited.pop('__meta')
    del edited['phases'][0]['exercises'][1]
    edited['plan_metadata']['confirmed_exercises'] = ['phases.0.exercises.0']
    asyncio.run(EditPlanUseCase(repo).execute(_edit(edited, repo)))
    assert repo.updated['__meta']['exercise_confirmations']['phases.0.exercises.0']['exercise_id'] == 'EX-1'
    assert exercise_drafts_awaiting_doctor(repo.updated) == []


def test_deleting_first_exercise_keeps_second_draft_pending_at_new_position():
    repo = _EditRepo(_stored_public_plan())
    edited = deepcopy(repo.rec.result)
    edited.pop('__meta')
    del edited['phases'][0]['exercises'][0]
    asyncio.run(EditPlanUseCase(repo).execute(_edit(edited, repo)))
    assert exercise_drafts_awaiting_doctor(repo.updated) == ['phases.0.exercises.0']
    view = _clinical_result_view(repo.updated)
    assert view['__meta']['artifact']['exercise_drafts']['phases.0.exercises.0']['registry_id'] == 'EX-2'


def test_delete_and_confirm_in_same_save_records_surviving_identity():
    repo = _EditRepo(_stored_public_plan())
    edited = deepcopy(repo.rec.result)
    edited.pop('__meta')
    del edited['phases'][0]['exercises'][0]
    edited['plan_metadata']['confirmed_exercises'] = ['phases.0.exercises.0']
    asyncio.run(EditPlanUseCase(repo).execute(_edit(edited, repo)))
    assert repo.updated['__meta']['exercise_confirmations']['phases.0.exercises.0']['exercise_id'] == 'EX-2'
    assert exercise_drafts_awaiting_doctor(repo.updated) == []


def test_unknown_identity_cannot_be_mistaken_for_removal():
    result = _stored_public_plan()
    result['__meta']['exercise_provenance'] = []
    assert exercise_drafts_awaiting_doctor(result) == ['phases.0.exercises.0', 'phases.0.exercises.1']


def test_confirmation_for_another_identity_does_not_clear_pending_draft():
    result = _stored_public_plan()
    result['__meta']['exercise_confirmations'] = {'phases.0.exercises.0': {'exercise_id': 'EX-2'}}
    assert exercise_drafts_awaiting_doctor(result) == ['phases.0.exercises.0', 'phases.0.exercises.1']


def test_explicit_different_registry_selection_resolves_original_question():
    result = _stored_public_plan()
    result['phases'][0]['exercises'] = [{'name': 'New canonical movement', 'exercise_id': 'OTHER-EX'}]
    assert exercise_drafts_awaiting_doctor(result) == []
