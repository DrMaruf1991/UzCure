"""Server diagnostic payloads from staging cases 3/4/7/8 are not authored prose."""
import pytest

from app.features.plan_generation.domain.entities import PlanLanguage
from app.features.plan_generation.infrastructure.language_check import (
    language_mismatch_paths,
    script_mismatch_paths,
    walk_prose_fields,
)


@pytest.mark.parametrize("language", [PlanLanguage.RU, PlanLanguage.UZ_CYRILLIC])
def test_server_findings_are_localization_keys_not_clinical_language(language):
    payload = {"findings": [{
        "finding_id": "49bfcce142a5", "code": "UNDISCLOSED_EMPTY_SECTIONS",
        "claim_path": "reassessment",
        "message_key": "finding.UNDISCLOSED_EMPTY_SECTIONS",
        "detail": "2 clinical section(s) are empty with no withhold or omission explaining them: ['reassessment', 'drug_interactions']",
    }]}
    assert walk_prose_fields(payload) == []
    assert script_mismatch_paths(payload, language) == []
    assert language_mismatch_paths(payload, language) == []


def test_diagnostic_exemption_never_hides_clinical_copy_or_nested_findings():
    payload = {"findings": [{"message_key": "finding.EXAMPLE"}], "phases": [{
        "exercises": [{"name": "Cho\u041a\u00bbmilish va gigiena mashqi"}],
        "findings": "Wrong clinical text in English for the patient",
    }]}
    assert script_mismatch_paths(payload, PlanLanguage.UZ) == ["phases.0.exercises.0.name"]
    assert "phases.0.findings" in language_mismatch_paths(payload, PlanLanguage.UZ)


def test_declared_instrument_names_do_not_make_cyrillic_clinical_prose_english():
    payload = {"untranslated_terms": ["Timed Up and Go", "Berg Balance Scale"],
               "reassessment": ["Юришни текширинг; кейин Timed Up and Go ва Berg Balance Scale ни хавфсиз назорат остида ўтказишни кўриб чиқинг."]}
    assert language_mismatch_paths(payload, PlanLanguage.UZ_CYRILLIC) == []
    payload["reassessment"].append("The patient should perform Timed Up and Go and repeat the exercise daily")
    assert language_mismatch_paths(payload, PlanLanguage.UZ_CYRILLIC) == ["reassessment.1"]


def test_declaring_an_english_instruction_does_not_hide_it():
    text = "The patient should perform the exercise daily"
    assert language_mismatch_paths({"untranslated_terms": [text], "instruction": text}, PlanLanguage.UZ) == ["instruction"]
