from pathlib import Path


def test_v1064_removes_generic_visibility_threshold_defaults():
    migration = (
        Path(__file__).resolve().parents[2]
        / "alembic"
        / "versions"
        / "v1064_remove_visibility_threshold_defaults.py"
    )
    source = migration.read_text(encoding="utf-8")

    assert 'down_revision = "v1063_remove_pain_threshold_defaults"' in source
    assert '"min_adherence_to_unlock", server_default=None' in source
    assert '"min_days_in_phase", server_default=None' in source
