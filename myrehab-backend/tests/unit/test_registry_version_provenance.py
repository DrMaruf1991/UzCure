"""Registry version identity must survive retrieval and immutable replay."""
import asyncio
from unittest.mock import AsyncMock
import pytest
from tests.unit.test_registry_functional_coverage_boundaries import registry_db as registry_db, select
from tests.unit.test_registry_target_coverage import row
from app.features.plan_generation.application.candidate_pipeline import bind_media
from app.features.plan_generation.infrastructure.candidate_checkpoint import CheckpointExerciseRepo


def test_database_version_survives_adapter_and_binding(registry_db):
    record = row('VERSIONED_TASK', [], name='Versioned task')
    record.version = 4
    registry_db.add(record)
    registry_db.commit()
    exercise = select(registry_db, ['VERSIONED_TASK'])[0]
    assert getattr(exercise, 'registry_version', None) == 4
    content_hash = getattr(exercise, 'registry_content_sha256', None)
    assert isinstance(content_hash, str) and len(content_hash) == 64
    _, bindings, _ = bind_media({'phases': [{'exercises': [{'exercise_id': exercise.exercise_id, 'name': 'Versioned task'}]}]}, {exercise.exercise_id: exercise}, 'en')
    assert bindings[0]['registry_version'] == 4
    assert bindings[0]['registry_content_sha256'] == content_hash


def test_content_identity_detects_change_even_without_version_bump(registry_db):
    record = row('VERSIONED_TASK', [], name='Versioned task')
    record.version = 4
    registry_db.add(record)
    registry_db.commit()
    before = select(registry_db, ['VERSIONED_TASK'])[0]
    record.instructions = {'en': 'Synthetic revised instruction'}
    registry_db.commit()
    after = select(registry_db, ['VERSIONED_TASK'])[0]
    assert getattr(before, 'registry_content_sha256', None) != getattr(after, 'registry_content_sha256', None)


@pytest.mark.asyncio
async def test_checkpoint_replay_keeps_the_offered_registry_version(registry_db):
    # Build the real DTO synchronously outside the asynchronous DB adapter.
    from app.features.plan_generation.infrastructure.exercise_repo import _row_to_registry
    record = row('VERSIONED_TASK', [], name='Versioned task')
    record.version = 4
    exercise = _row_to_registry(record)
    entries = {}
    class Store:
        async def read(self, key): return entries.get(key)
        async def write(self, key, value): entries[key] = value
    inner = type('Repo', (), {'pool_for': AsyncMock(return_value=[exercise])})()
    repo = CheckpointExerciseRepo(inner, Store())
    first = await repo.pool_for(specialties=[], condition_keywords=[])
    second = await repo.pool_for(specialties=[], condition_keywords=[])
    assert getattr(second[0], 'registry_version', None) == 4
    assert first == second
    inner.pool_for.assert_awaited_once()


@pytest.mark.parametrize('language', ['en', 'ru', 'uz', 'uz-cyrl'])
def test_binding_uses_one_identity_across_languages(language):
    from dataclasses import replace
    from tests.unit.test_the_registry_owns_its_instructions import ROW, _plan
    exercise = replace(ROW, registry_version=4, registry_content_sha256='a' * 64)
    _, bindings, _ = bind_media(_plan({'exercise_id': exercise.exercise_id, 'name': 'fixture'}), {exercise.exercise_id: exercise}, language)
    assert bindings[0]['registry_version'] == 4
    assert bindings[0]['registry_content_sha256'] == 'a' * 64


def test_temporary_video_access_signature_is_not_a_content_revision(monkeypatch):
    from app.features.plan_generation.infrastructure import exercise_repo
    import app.core.registry_media_authority as authority
    record = row('VERSIONED_TASK', [], name='Versioned task')
    record.version = 4
    record.video_url = 'https://example.invalid/curated.mp4'
    record.video_status = 'verified'
    monkeypatch.setattr(authority, 'registry_media_review', lambda row: {'fixture': 'same recorded review'})
    monkeypatch.setattr(authority, 'registry_media_candidate_url', lambda row: None)
    monkeypatch.setattr(exercise_repo, '_playable_video_url', lambda *args: record.video_url + '?token=one')
    first = exercise_repo._row_to_registry(record)
    monkeypatch.setattr(exercise_repo, '_playable_video_url', lambda *args: record.video_url + '?token=two')
    second = exercise_repo._row_to_registry(record)
    assert first.video_url != second.video_url
    assert first.registry_content_sha256 == second.registry_content_sha256
