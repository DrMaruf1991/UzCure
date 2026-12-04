"""Live staging job 24b2be4b: refused calendar date destroyed an otherwise typed draft."""
import json
from pathlib import Path

from app.features.plan_generation.application.candidate_pipeline import prune_plan
from app.features.plan_generation.application.approval_use_case import _blank_required_leaves
from app.features.plan_generation.domain.entities import GeneratedPlan


def recorded_plan():
    path = Path(__file__).resolve().parents[3] / 'fixtures/staging_20260921/hf_author_plan.json'
    return json.loads(path.read_text(encoding='utf-8'))


def test_withheld_calendar_date_preserves_reviewable_draft_without_inventing_date():
    plan = recorded_plan()
    pruned = prune_plan(plan, ['plan_metadata.start_date'])
    parsed = GeneratedPlan.model_validate(pruned)
    assert parsed.plan_metadata.start_date is None
    assert pruned['phases'] == plan['phases']
    assert pruned['medication_schedule'] == plan['medication_schedule']


def test_unscheduled_draft_starts_on_its_approval_date():
    """PL-8 (decided): never a block; the approval date is the editable default."""
    from app.features.plan_generation.application.approval_use_case import start_date_default

    plan = recorded_plan()
    plan['plan_metadata']['start_date'] = None
    assert 'plan_metadata.start_date' not in _blank_required_leaves(plan)
    assert start_date_default(plan)['rule'] == 'approval_date'


def test_confirmed_calendar_date_remains_unchanged():
    plan = recorded_plan()
    assert 'plan_metadata.start_date' not in _blank_required_leaves(plan)
    assert str(GeneratedPlan.model_validate(plan).plan_metadata.start_date) == '2026-09-05'
