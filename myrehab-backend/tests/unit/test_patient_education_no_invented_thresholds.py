from app.services.patient_education_firewall import PatientEducationFirewall
from pathlib import Path


def test_firewall_does_not_invent_pain_or_mood_suppression_rules():
    article = {
        "content_type": "recovery_milestone",
        "body": "Recovery information remains subject to the approved patient record.",
    }

    result = PatientEducationFirewall().validate(
        article,
        patient_ctx={"last_pain_score": 10, "last_mood": "bad"},
    )

    assert "CELEBRATION_DURING_HIGH_PAIN" not in result["firewall_flags"]


def test_generator_prompt_contains_no_invented_pain_or_mood_cutoff():
    source = (
        Path(__file__).resolve().parents[2] / "app/services/patient_education_generator.py"
    ).read_text(encoding="utf-8")

    assert "pain ≥ 7" not in source
    assert "streak < 3" not in source
    assert "_mood_label" not in source
