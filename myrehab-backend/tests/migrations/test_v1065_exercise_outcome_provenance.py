from pathlib import Path


def test_v1065_links_outcomes_to_prescription_provenance():
    source = (
        Path(__file__).resolve().parents[2]
        / "alembic"
        / "versions"
        / "v1065_link_exercise_outcomes_to_prescriptions.py"
    ).read_text(encoding="utf-8")

    assert 'down_revision = "v1064_remove_visibility_threshold_defaults"' in source
    for field in ("patient_id", "plan_id", "plan_exercise_id"):
        assert f'sa.Column("{field}"' in source
    assert source.count('ondelete="SET NULL"') == 3
