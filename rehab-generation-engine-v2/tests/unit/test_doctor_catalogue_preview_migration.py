"""Execute the additive migration from the real pre-change table shape."""
import importlib.util
from pathlib import Path

import pytest
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import MetaData, inspect, text

from app.models.plan_generation_media import PlanGenerationMedia
from tests.fixture_schema import copy_tables, sqlite_portable
from tests.unit.test_confirmed_plan_media import db as db_fixture

db = db_fixture
NEW = {'registry_media_association_id', 'registry_exercise_version', 'registry_media_asset_id',
       'registry_media_candidate_id', 'segment_start_seconds', 'segment_end_seconds',
       'exercise_identity_contract', 'preview_master_revision'}


def migration(connection):
    path = Path(__file__).resolve().parents[2] / 'alembic/versions/v1223_doctor_catalogue_preview.py'
    spec = importlib.util.spec_from_file_location('doctor_catalogue_migration', path)
    module = importlib.util.module_from_spec(spec); spec.loader.exec_module(module)
    module.op = Operations(MigrationContext.configure(connection))
    return module


def test_additive_migration_preserves_old_rows_and_matches_runtime_columns(db):
    # Copy the exact closed model graph; only the isolated table copy changes.
    metadata = MetaData(); sqlite_portable(copy_tables(metadata, PlanGenerationMedia))
    table = metadata.tables['plan_generation_media']
    for constraint in list(table.constraints):
        if any(column.name in NEW for column in constraint.columns):
            table.constraints.remove(constraint)
    for name in NEW:
        table._columns.remove(table.c[name])
    engine = db.get_bind()
    # There are no preview rows in this fixture. Drop/recreate only this table
    # through the centralized closed fixture-schema API.
    from tests.fixture_schema import drop_tables, create_tables
    drop_tables(engine, PlanGenerationMedia)
    create_tables(engine, table)
    historical = dict(id='historical-preview', job_id='media-job', clinic_id=1, doctor_id=7,
        patient_id=1, exercise_path='phases.0.exercises.0', exercise_fingerprint='a' * 64,
        preview_revision=0, source_url='synthetic-encrypted-source', source_url_sha='b' * 64,
        preview_token='synthetic-encrypted-token', content_type='video/mp4', content_sha256='c' * 64,
        content_size=1, content_base64='synthetic-encrypted-bytes', storage_kind='encrypted_inline',
        expires_at='2026-10-14T00:00:00+00:00')
    columns = ','.join(historical); values = ','.join(':' + key for key in historical)
    with engine.begin() as connection:
        connection.execute(text(f'INSERT INTO plan_generation_media ({columns}) VALUES ({values})'), historical)
        module = migration(connection); module.upgrade()
        saved = connection.execute(text('SELECT * FROM plan_generation_media WHERE id=:id'),
                                   {'id': historical['id']}).mappings().one()
        assert all(saved[key] == value for key, value in historical.items())
        assert all(saved[key] is None for key in NEW)
    assert {item['name'] for item in inspect(engine).get_columns('plan_generation_media')} == set(PlanGenerationMedia.__table__.columns.keys())
    with engine.begin() as connection:
        migration(connection).downgrade()
    assert not NEW & {item['name'] for item in inspect(engine).get_columns('plan_generation_media')}


def test_migration_downgrade_preserves_recorded_new_identity(db):
    from tests.unit.test_confirmed_plan_media import preview
    preview(db)
    with pytest.raises(RuntimeError, match='must be preserved'):
        migration(db.connection()).downgrade()
