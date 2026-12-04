from pathlib import Path


def test_nudge_engine_contains_no_unapproved_clinical_content():
    source = (Path(__file__).resolve().parents[2] / "app/services/nudge_engine.py").read_text(
        encoding="utf-8"
    )

    assert "_check_pain_trend" not in source
    assert "_education_tip" not in source
    assert "recent_avg > 6" not in source
