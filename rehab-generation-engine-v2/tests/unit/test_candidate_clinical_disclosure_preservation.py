"""Every governed Call2 disclosure survives the real candidate/public projection."""

import copy

import pytest

from app.features.plan_generation.application.candidate_runner import to_generation_outcome
from app.features.plan_generation.application.llm_functions import delivered_plan_schema
from app.features.plan_generation.domain.entities import GeneratedPlan
from tests.bench import candidate_hooks
from tests.bench.schema_double import SchemaDrivenProvider
from tests.unit.test_candidate_three_stage_pipeline import _run


DISCLOSURES = {
    "reassessment": [
        "Reassess transfer assistance against the documented baseline at the clinician review."
    ],
    "uncertainty": [
        "The current walking tolerance remains uncertain; do not assume independent outdoor mobility."
    ],
    "omitted_sections": [
        {
            "section": "Supplements",
            "reason": "No supported indication was supplied for this patient.",
            "section_keys": ["diet_plan"],
            # MED-2: an omission names the recorded facts it leaves out (none here).
            "fact_ids": [],
        }
    ],
}


@pytest.mark.parametrize("field", list(DISCLOSURES))
def test_governed_disclosures_survive_candidate_conversion_api_and_review_roundtrip(field):
    assert field in delivered_plan_schema()["properties"]
    outcome = _run(SchemaDrivenProvider(hooks=dict(candidate_hooks.HOOKS)))
    assert outcome.disposition == "PROCEED"
    # Supply the exact extra fields that the actual author schema permits.
    # This probes transport fidelity, not a new clinical verification verdict.
    outcome.artifact["plan"].update(copy.deepcopy(DISCLOSURES))
    public = to_generation_outcome(outcome, "en").plan.to_api_dict()
    assert public.get(field) == DISCLOSURES[field]
    assert GeneratedPlan.model_validate(public).to_api_dict()[field] == DISCLOSURES[field]


def test_legacy_omission_without_keys_retains_its_words():
    from app.features.plan_generation.domain.entities import OmittedPlanSection

    legacy = {"section": "Supplements", "reason": "No supported indication was supplied."}
    restored = OmittedPlanSection.model_validate(legacy).model_dump()
    assert restored == {**legacy, "section_keys": [], "fact_ids": []}
