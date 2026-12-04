"""Selection availability/coverage; these fixtures do not establish clinical fit."""
import asyncio
import os
import uuid

import pytest
import sqlalchemy as sa
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from app.models.exercise_library import ExerciseLibrary
from app.features.plan_generation.infrastructure.exercise_repo import SqlExerciseRepo
from tests.conftest import assert_safe_destructive_target
from tests.unit.test_registry_target_coverage import row, ids
from tests.fixture_schema import copy_tables, create_tables, sqlite_portable


@pytest.fixture(params=['sqlite', 'postgres'])
def registry_db(request):
    schema = None
    admin = None
    if request.param == 'postgres':
        url = os.environ.get('TEST_DATABASE_URL', '')
        if not url.startswith('postgresql'):
            pytest.skip('disposable PostgreSQL URL required')
        admin = sa.create_engine(url)
        assert_safe_destructive_target(admin)
        schema = 'registry_coverage_' + uuid.uuid4().hex
        with admin.begin() as db:
            db.execute(sa.text(f'CREATE SCHEMA {schema}'))
        engine = sa.create_engine(url, connect_args={'options': f'-csearch_path={schema}'})
    else:
        engine = sa.create_engine('sqlite://', poolclass=StaticPool,
                                  connect_args={'check_same_thread': False})
    copies = copy_tables(sa.MetaData(), ExerciseLibrary)
    if request.param == 'sqlite':
        sqlite_portable(copies)
    # exercise_library with every table it references (managed_media_objects, ...).
    create_tables(engine, copies)
    try:
        with Session(engine) as db:
            yield db
    finally:
        engine.dispose()
        if admin is not None:
            with admin.begin() as db:
                db.execute(sa.text(f'DROP SCHEMA {schema} CASCADE'))
            admin.dispose()


def select(db, targets, *, conditions=(), specialties=(), limit=40):
    return asyncio.run(SqlExerciseRepo(db).pool_for(
        specialties=list(specialties), condition_keywords=list(conditions),
        functional_targets=list(targets), limit=limit))


def test_many_functional_targets_cannot_remove_every_diagnostic_candidate(registry_db):
    targets = [f'Controlled Task {i}' for i in range(45)]
    registry_db.add_all([row(f'F{i:02}', [], name=name) for i, name in enumerate(targets)]
                        + [row('DIAGNOSTIC', ['diagnostic_need'])])
    registry_db.commit()
    found = ids(select(registry_db, targets, conditions=['diagnostic_need']))
    assert len(found) == 40 and len(set(found)) == 40
    assert 'DIAGNOSTIC' in found


@pytest.mark.parametrize('name', ['Interval at 60–70% effort', 'Task * adapted', 'Task; controlled'])
def test_owned_punctuation_is_identity_not_sql_syntax(registry_db, name):
    registry_db.add(row('EXACT', [], name=name))
    registry_db.commit()
    assert ids(select(registry_db, [name])) == ['EXACT']


def test_duplicate_canonical_name_prefers_requested_specialty_variant(registry_db):
    registry_db.add_all([
        row('A_OTHER', [], name='Maintained Task', specialty='other', quality_score=100),
        row('Z_REQUESTED', [], name='Maintained Task', specialty='requested', quality_score=50),
    ])
    registry_db.commit()
    assert ids(select(registry_db, ['Maintained Task'], specialties=['requested'], limit=1)) == ['Z_REQUESTED']


def test_unknown_extra_qualifiers_and_inactive_names_do_not_acquire_an_identity(registry_db):
    active = row('ACTIVE', [], name='Maintained Task (Adapted)')
    inactive = row('INACTIVE', [], name='Inactive Task')
    inactive.is_active = False
    registry_db.add_all([active, inactive])
    registry_db.commit()
    assert select(registry_db, ['Maintained Task', 'Maintained Task (Adapted) extra', 'Inactive Task']) == []


def test_different_specialty_remains_an_available_explicit_identity(registry_db):
    registry_db.add(row('ONLY', [], name='Controlled Task', specialty='other'))
    registry_db.commit()
    assert ids(select(registry_db, ['Controlled Task'], specialties=['requested'])) == ['ONLY']


def test_unknown_or_limited_intents_are_explicit_without_echoing_untrusted_text(registry_db):
    import json

    registry_db.add_all([row('A', [], name='Controlled Alpha'), row('B', [], name='Controlled Beta')])
    registry_db.commit()
    found = select(registry_db, ['Controlled Alpha', 'Controlled Beta', 'Private unknown name'], limit=1)
    audit = found.functional_targeting
    assert audit['scope'] == 'active_registry_task_phrase_snapshot'
    assert audit['clinical_fit_assessed'] is False
    assert [r['status'] for r in audit['targets']] == ['offered', 'limited', 'unmatched']
    assert audit['targets'][2] == {'input_index': 2, 'status': 'unmatched', 'canonical_names': [], 'matching_candidate_count': 0, 'offered_ids': []}
    assert 'Private' not in json.dumps(audit)


def test_symbol_qualifier_is_not_discarded_or_invented(registry_db):
    registry_db.add_all([row('PERCENT', [], name='At 60% effort'), row('BARE', [], name='Other task')])
    registry_db.commit()
    assert select(registry_db, ['At 60 effort', 'Other% task', 'At 60* effort']) == []


def test_unbounded_second_family_cannot_starve_functional_coverage(registry_db):
    conditions = [f'condition{i}' for i in range(45)]
    registry_db.add_all([row(f'D{i:02}', [key]) for i, key in enumerate(conditions)]
                        + [row('FUNCTIONAL', [], name='Functional Need')])
    registry_db.commit()
    assert 'FUNCTIONAL' in ids(select(registry_db, ['Functional Need'], conditions=conditions))


def test_two_oversubscribed_families_share_slots_and_disclose_unserved_targets(registry_db):
    names = [f'Functional Need {i}' for i in range(45)]
    conditions = [f'condition{i}' for i in range(45)]
    registry_db.add_all([row(f'D{i:02}', [key]) for i, key in enumerate(conditions)]
                        + [row(f'F{i:02}', [], name=name) for i, name in enumerate(names)])
    registry_db.commit()
    found = select(registry_db, names, conditions=conditions)
    assert sum(r.exercise_id.startswith('F') for r in found) == 20
    assert sum(r.exercise_id.startswith('D') for r in found) == 20
    assert [r['status'] for r in found.functional_targeting['targets']] == ['offered'] * 20 + ['limited'] * 25
    assert [r['status'] for r in found.functional_targeting['diagnostic_targets']] == ['offered'] * 20 + ['limited'] * 25


def test_checkpoint_preserves_availability_without_more_queries(registry_db):
    import json

    from app.features.plan_generation.infrastructure.candidate_checkpoint import CheckpointExerciseRepo

    class Stored:
        def __init__(self): self.entries = {}
        async def read(self, key): return json.loads(json.dumps(self.entries.get(key)))
        async def write(self, key, value): self.entries[key] = json.loads(json.dumps(value))

    registry_db.add(row('OWNED', [], name='Owned Name'))
    registry_db.commit()
    store = Stored()
    repo = CheckpointExerciseRepo(SqlExerciseRepo(registry_db), store)
    kwargs = dict(specialties=[], condition_keywords=[], functional_targets=['Owned Name', 'Unknown Private Name'], limit=40)
    queries = []
    def observe(*args): queries.append(args[2])
    sa.event.listen(registry_db.bind, 'before_cursor_execute', observe)
    try:
        first = asyncio.run(repo.pool_for(**kwargs))
        first_query_count = len(queries)
        second = asyncio.run(repo.pool_for(**kwargs))
        assert first == second and first.functional_targeting == second.functional_targeting
        # One index snapshot (names, aliases, labels together) and one read
        # of the selected rows (DB-6). Recovery repeats no read.
        assert len(queries) == first_query_count == 2
        entry = next(iter(store.entries.values()))
        entry.pop('functional_targeting')
        legacy = asyncio.run(repo.pool_for(**kwargs))
        assert legacy == first
        assert legacy.functional_targeting['state'] == 'unobserved'
        assert len(queries) == first_query_count
    finally:
        sa.event.remove(registry_db.bind, 'before_cursor_execute', observe)
