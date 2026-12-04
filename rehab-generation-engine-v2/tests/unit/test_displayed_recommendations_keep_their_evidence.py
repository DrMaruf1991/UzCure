"""Every displayed recommendation keeps its evidence links in the API projection.

`GeneratedPlan.to_api_dict` is the projection stored as the plan and served to
the doctor. Evidence PMIDs are provenance, not PHI: the doctor's review reads
them beside each exercise, medication and supplement. Only internal registry
keys (`exercise_id`, `ai_suggested`) are withheld.
"""

from __future__ import annotations


def test_all_displayed_recommendations_keep_evidence_but_internal_registry_keys_do_not_leak():
    """Doctor review consumes these links; retaining them is not verification."""
    from app.features.plan_generation.domain.entities import (
        DietPlan, Exercise, GeneratedPlan, MedicationScheduleEntry, Phase, Supplement,
    )
    plan = GeneratedPlan.model_construct(
        phases=[Phase.model_construct(exercises=[Exercise.model_construct(
            name='Exercise', exercise_id='17', ai_suggested=False, evidence_pmids=['111'],
        )])],
        medication_schedule=[MedicationScheduleEntry(
            time='08:00', medication='Medication', dose='1', instructions='Original instructions',
            duration='7d', evidence_pmids=['222'],
        )],
        diet_plan=DietPlan(supplements=[Supplement(
            name='Supplement', reason='Original reason', frequency='daily', duration='7d', evidence_pmids=['333'],
        )]),
    )
    raw = plan.to_api_dict()
    exercise = raw['phases'][0]['exercises'][0]
    assert exercise['evidence_pmids'] == ['111']
    assert raw['medication_schedule'][0]['evidence_pmids'] == ['222']
    assert raw['diet_plan']['supplements'][0]['evidence_pmids'] == ['333']
    assert 'exercise_id' not in exercise
    assert 'ai_suggested' not in exercise
