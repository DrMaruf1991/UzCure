"""Exact registry-owned multilingual identities; no clinical equivalence inference."""
import pytest
import sqlalchemy as sa

from tests.unit.test_registry_functional_coverage_boundaries import registry_db as registry_db, select
from tests.unit.test_registry_target_coverage import ids, row

NAMES = {'en': 'Sit-to-Stand Training', 'ru': 'Тренировка вставания с места',
         'uz': 'Oʻtirgan holatdan turish mashqi', 'uz-Cyrl': 'Ўтирган ҳолатдан туриш машқи'}

@pytest.mark.parametrize('language', list(NAMES))
def test_owned_localized_name_retrieves_same_canonical_identity(registry_db, language):
    exercise = row('STROKE_STS_001', [], name='Sit-to-Stand Training - Stroke')
    exercise.display_name = NAMES
    registry_db.add(exercise)
    registry_db.commit()
    found = select(registry_db, [NAMES[language]])
    assert ids(found) == ['STROKE_STS_001']
    assert found.functional_targeting['clinical_fit_assessed'] is False
    assert found.functional_targeting['targets'][0]['canonical_names'] == ['Sit-to-Stand Training - Stroke']


def test_owned_alias_is_exact_and_never_infers_an_extra_qualifier(registry_db):
    exercise = row('OWNED', [], name='Maintained task')
    exercise.aliases = ['Alternate maintained name']
    registry_db.add(exercise)
    registry_db.commit()
    assert ids(select(registry_db, ['Alternate maintained name'])) == ['OWNED']
    assert ids(select(registry_db, ['Alternate maintained name with resistance'])) == []


def test_canonical_match_wins_over_another_rows_alias_without_fallback_read(registry_db):
    first = row('CANONICAL', [], name='Shared name')
    second = row('ALIAS', [], name='Different task')
    second.aliases = ['Shared name']
    registry_db.add_all([first, second])
    registry_db.commit()
    statements = []
    def observe(conn, cursor, statement, parameters, context, executemany):
        statements.append(statement)
    engine = registry_db.get_bind()
    sa.event.listen(engine, 'before_cursor_execute', observe)
    try:
        assert ids(select(registry_db, ['Shared name'])) == ['CANONICAL']
    finally:
        sa.event.remove(engine, 'before_cursor_execute', observe)
    assert len(statements) == 2


def test_alias_collision_retains_candidates_but_not_inactive_rows(registry_db):
    rows = [row('A', [], name='Task A'), row('B', [], name='Task B'), row('INACTIVE', [], name='Task C')]
    for exercise in rows:
        exercise.aliases = ['Shared alias']
    rows[-1].is_active = False
    registry_db.add_all(rows)
    registry_db.commit()
    found = select(registry_db, ['Shared alias'])
    assert ids(found) == ['A', 'B']
    assert found.functional_targeting['targets'][0]['matching_candidate_count'] == 2
    assert found.functional_targeting['clinical_fit_assessed'] is False

