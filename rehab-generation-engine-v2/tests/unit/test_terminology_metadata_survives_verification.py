"""RU job761d6130, author288: language declarations are not clinical claims.

The retained verifier classified all ten declaration items NOT_APPLICABLE with
NONCLINICAL_TERMINOLOGY_METADATA. Pruning those questions erased the context the
unchanged language observer needs. Fixtures below copy that exact term list and
two clinical strings, without adding a clinical allowlist to runtime code.
"""
from copy import deepcopy
import json
from pathlib import Path

import pytest
from pydantic import ValidationError

from app.features.plan_generation.application.candidate_pipeline import (
    consequential_plan_leaves,
    prune_plan,
    with_plan_leaf_claims,
)
from app.features.plan_generation.domain import GeneratedPlan, GeneratePlanCommand, PlanLanguage
from app.features.plan_generation.jobs.worker import _language_self_report


ORIGINAL_TERMS = [
    "rivaroxaban", "paracetamol", "metformin", "semaglutide", "losartan",
    "atorvastatin", "pantoprazole", "Timed Up and Go", "10 m walk test",
    "patient360:profile",
]


@pytest.fixture
def authored():
    return {
        "output_language": "ru",
        "untranslated_terms": list(ORIGINAL_TERMS),
        "safety_alerts": [{"alert": "Риск кровотечения во время курса rivaroxaban"}],
        "reassessment": [
            "После разрешения нагрузки оценить Timed Up and Go и 10 m walk test "
            "с тем же вспомогательным устройством и уровнем помощи."
        ],
    }


def command():
    return GeneratePlanCommand(
        doctor_id=1, clinic_id=1, case_history_text="x" * 40,
        output_language=PlanLanguage.RU,
        output_language_requested="ru", output_language_source="request",
    )


@pytest.mark.parametrize("count", [0, 1, 10])
def test_term_metadata_does_not_create_clinical_leaf_or_provider_questions(authored, count):
    authored["untranslated_terms"] = ORIGINAL_TERMS[:count]
    before = deepcopy(authored)
    expected = {"safety_alerts", "reassessment"}
    assert set(consequential_plan_leaves(authored)) == expected
    assert {s["claim_path"] for s in with_plan_leaf_claims([], authored)} == expected
    assert authored == before


def test_exact_metadata_survives_actual_not_applicable_pruning_shape(authored):
    before = deepcopy(authored)
    # Same NOT_APPLICABLE metadata verdict shape as retained verifier289:
    # it may only remove a path if the server asked a clinical question there.
    questions = {s["claim_path"] for s in with_plan_leaf_claims([], authored)}
    nonclinical_verdict_paths = {f"untranslated_terms.{i}" for i in range(10)}
    delivered = prune_plan(authored, questions & nonclinical_verdict_paths)
    assert delivered["untranslated_terms"] == ORIGINAL_TERMS
    assert _language_self_report(command(), delivered)["consistent"] is True
    assert authored == before


def test_term_metadata_is_not_a_clinical_deletion_capability(authored):
    with pytest.raises(ValueError, match="not a server-enumerated clinical leaf"):
        prune_plan(authored, ["untranslated_terms.0"])


def test_clinical_pruning_still_works_and_preserves_exact_metadata(authored):
    delivered = prune_plan(authored, ["safety_alerts"])
    assert delivered["safety_alerts"] == []
    assert delivered["reassessment"] == authored["reassessment"]
    assert delivered["untranslated_terms"] == ORIGINAL_TERMS


def test_declaring_an_english_instruction_does_not_exempt_clinical_prose(authored):
    english = "The patient should perform the exercise daily."
    authored["reassessment"][0] += " " + english
    authored["untranslated_terms"].append(english)
    # A declaration exempts nothing from the verifier, whose verdict names it.
    verdicts = [{"claim_path": "plan.reassessment.0", "verdict": "LANGUAGE_MEANING_ERROR"}]
    report = _language_self_report(command(), authored, verdicts=verdicts)
    assert report["consistent"] is False
    assert "plan.reassessment.0" in report["field_language_mismatches"]


def test_unknown_new_clinical_field_remains_a_verification_question(authored):
    authored["new_clinical_guidance"] = "The patient should perform the exercise daily."
    assert "new_clinical_guidance" in consequential_plan_leaves(authored)
    assert "new_clinical_guidance" in {
        s["claim_path"] for s in with_plan_leaf_claims([], authored)
    }
    assert _language_self_report(command(), authored)["consistent"] is False


def typed_plan():
    return json.loads((Path(__file__).parents[1] / "fixtures" /
                       "cyrillic_415_language_public.json").read_text(encoding="utf-8"))


def test_generated_plan_preserves_exact_declarations_through_public_serialization():
    plan = typed_plan()
    plan["untranslated_terms"] = list(ORIGINAL_TERMS)
    assert GeneratedPlan.model_validate(plan).to_api_dict()["untranslated_terms"] == ORIGINAL_TERMS


@pytest.mark.parametrize("invalid", [["term"] * 25, [{"term": "rivaroxaban"}], "rivaroxaban"])
def test_terminology_metadata_still_requires_the_existing_bounded_string_list(invalid):
    plan = typed_plan()
    plan["untranslated_terms"] = invalid
    with pytest.raises(ValidationError):
        GeneratedPlan.model_validate(plan)
