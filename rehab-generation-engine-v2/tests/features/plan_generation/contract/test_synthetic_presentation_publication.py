"""Synthetic fixture publication obeys the same immutable signature boundary."""
from copy import deepcopy

import pytest

from tests.features.plan_generation.api.review_route_harness import plan
from tests.features.plan_generation.contract.synthetic_presentations import current_presentations
from app.features.plan_generation.infrastructure.plan_writer import verified_pipeline_signature
from app.features.plan_generation.domain.errors import SignedArtifactMismatch


def test_fixture_metadata_is_finalized_before_signature():
    result = current_presentations(plan())
    assert verified_pipeline_signature(result)
    original = deepcopy(result["__meta"]["artifact"])
    result["phases"][0]["goal"] = "Changed synthetic fixture goal"
    revised = current_presentations(result)
    assert revised["__meta"]["artifact"] == original
    assert verified_pipeline_signature(revised)
    assert revised["__meta"]["clinical_master"]["plan"]["phases"][0]["goal"] == "Changed synthetic fixture goal"


def test_existing_artifact_tampering_is_not_resigned_by_fixture_helper():
    result = current_presentations(plan())
    result["__meta"]["artifact"]["clinical_master"]["plan"]["phases"][0]["goal"] = "Tampered"
    revised = current_presentations(result)
    with pytest.raises(SignedArtifactMismatch):
        verified_pipeline_signature(revised)


@pytest.mark.parametrize("numeric_text", ["Blood pressure 160/100 in the last 24 hours", "Reduce from -10 to +5", "Dose 0.5 at 08:00"])
def test_synthetic_presentation_preserves_numeric_values_and_separators(numeric_text):
    from app.features.plan_generation.application.presentation_authority import presentation_blocker
    body = plan()
    body["phases"][0]["exercises"][0]["contraindications"] = numeric_text
    result = current_presentations(body)
    assert presentation_blocker(result) is None


# Cases arrive in Russian or Uzbek Cyrillic, so source prose holds Cyrillic. The
# fixture must still produce each locale in that locale's script; before, the
# Uzbek Latin fixture kept the Cyrillic and four approval tests 409'd on a
# fixture artefact (candidate04, language uz, state INVALID).
MIXED_SCRIPT = "Recorded exact instruction / Точная инструкция / Aniq ko'rsatma / Аниқ кўрсатма"


def test_synthetic_presentation_of_mixed_script_source_is_valid_in_every_language():
    from app.features.plan_generation.application.presentation_authority import presentation_blocker
    body = plan()
    body["phases"][0]["exercises"][0]["instructions"] = MIXED_SCRIPT
    assert presentation_blocker(current_presentations(body)) is None


@pytest.mark.parametrize("language,script", [("ru", "cyrillic"), ("uz", "latin"), ("uz-cyrl", "cyrillic")])
def test_fixture_translation_is_written_in_the_locale_script(language, script):
    from app.features.plan_generation.infrastructure.fixture_provider import fixture_translation
    from app.features.plan_generation.infrastructure.language_check import observed_script
    assert observed_script(fixture_translation(MIXED_SCRIPT, language)) == script
