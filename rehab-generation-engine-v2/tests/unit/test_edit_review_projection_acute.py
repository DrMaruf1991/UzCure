"""Doctor decisions consume the exact current authority projection."""
import asyncio
from copy import deepcopy

import pytest

from app.features.plan_generation.application import safety_review as sr
from app.features.plan_generation.application.approval_use_case import EditPlanUseCase
from app.features.plan_generation.domain.errors import JobNotApprovable
from tests.unit.test_generate_broadly_warn_precisely import _acute_plan, _EditRepo, _edit


@pytest.mark.parametrize("mode", ["permit", "missing_note", "no_current_review", "already_permitted"])
def test_acute_edit_uses_projected_review_and_preserves_its_authority(mode):
    repo = _EditRepo(_acute_plan())
    projection = deepcopy(repo.rec.result)
    projection['__meta']['artifact']['safety_review']['concerns'] = [{'rule_id':'projected-review'}]
    if mode == 'no_current_review':
        projection['__meta']['artifact']['safety_review']['state'] = 'DOCTOR_ATTENTION'
    prior = {'decision': sr.ACTIVATION_PERMITTED, 'note':'Existing assessment', 'doctor_id':99}
    if mode == 'already_permitted':
        from app.features.plan_generation.application.review_binding import plan_subject
        # As the server records it: bound to the plan it permitted (P4). The
        # edit below changes nothing in that plan, so the permission stands.
        prior['subject_fingerprint'] = plan_subject(projection)
        projection['__meta']['acute_review'] = deepcopy(prior)
    edited = deepcopy(projection)
    edited.pop('__meta')
    edited['plan_metadata'][sr.ACUTE_REVIEW_FLAG] = {'decision':sr.ACTIVATION_PERMITTED,
        'note': '' if mode == 'missing_note' else 'Clinician fixture assessment'}
    async def current_review(_):
        return projection
    usecase = EditPlanUseCase(repo, media_review_lookup=current_review)
    if mode in ('missing_note', 'no_current_review'):
        with pytest.raises(JobNotApprovable, match='note' if mode == 'missing_note' else 'no acute review'):
            asyncio.run(usecase.execute(_edit(edited, repo)))
        assert repo.updated is None
    else:
        asyncio.run(usecase.execute(_edit(edited, repo)))
        decision = repo.updated['__meta']['acute_review']
        if mode == 'already_permitted':
            assert decision == prior
        else:
            assert decision['doctor_id'] == 1
            assert decision['concerns'] == ['projected-review']
            assert decision['decision'] == sr.ACTIVATION_PERMITTED
        assert sr.ACUTE_REVIEW_FLAG not in repo.updated['plan_metadata']
