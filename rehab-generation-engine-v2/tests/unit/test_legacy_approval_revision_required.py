"""A positional media or safety decision must identify the reviewed revision."""
import asyncio

import pytest

from app.features.plan_generation.application.approval_use_case import ApprovePlanUseCase
from app.features.plan_generation.domain import JobNotApprovable
from app.features.plan_generation.domain.findings import annotate_findings
from tests.unit.test_approval_binds_the_reviewed_revision_and_answers_media import (
    _CurrentRepo, _Writer, _decision, _plan,
)


@pytest.mark.parametrize('kind', ['media', 'finding'])
def test_revisionless_specific_review_decision_is_refused_before_claim_or_write(kind):
    plan = _plan(video_url='https://v/x.mp4') if kind == 'finding' else _plan()
    if kind == 'finding':
        plan['safety_alerts'] = [{'alert': 'Recorded restriction', 'detail': 'Current supervision requirement.'}]
        plan = annotate_findings(plan)
        decisions = {'finding_dispositions': ({
            'finding_id': plan['safety_alerts'][0]['finding_id'], 'disposition': 'acknowledged',
        },)}
    else:
        decisions = {'media_accepted_without_video': ('phases.0.exercises.0',)}
    repo, writer = _CurrentRepo(plan, edit_count=3), _Writer()
    with pytest.raises(JobNotApprovable, match='reviewed revision'):
        asyncio.run(ApprovePlanUseCase(repo, writer).execute(_decision(repo, **decisions)))
    assert not repo.claimed and repo.updated is None and writer.written is None

