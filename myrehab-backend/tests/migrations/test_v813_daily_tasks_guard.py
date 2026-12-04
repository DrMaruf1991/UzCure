import pathlib


def _migration_path() -> pathlib.Path:
    return pathlib.Path(__file__).resolve().parents[2] / "alembic" / "versions" / "v813_daily_tasks_full_schema_guard.py"


def test_v813_declares_critical_daily_tasks_columns():
    path = _migration_path()
    source = path.read_text(encoding='utf-8')

    expected = [
        'prescribed_hold_seconds',
        'patient_notes',
        'started_at',
        'completed_at',
        'created_at',
        'updated_at',
        'is_completed',
        'offline_completed',
    ]

    for col in expected:
        assert col in source, f'{col} must be guarded in v813 migration'


def test_v813_follows_v812_chain():
    path = _migration_path()
    source = path.read_text(encoding='utf-8')
    assert 'down_revision = "v812_merge_v810_v811"' in source
