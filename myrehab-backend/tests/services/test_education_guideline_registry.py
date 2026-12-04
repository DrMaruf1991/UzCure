from app.services.education_guideline_registry import format_for_prompt, guidelines_for


def test_diagnosis_does_not_select_hardcoded_guidelines():
    assert (
        guidelines_for(
            "Bilateral knee osteoarthritis",
            icd_code="M17.0",
            comorbidities=["Type 2 diabetes"],
        )
        == []
    )


def test_formatter_only_formats_caller_supplied_evidence():
    assert format_for_prompt(["Retrieved source v2"]) == "- Retrieved source v2"
