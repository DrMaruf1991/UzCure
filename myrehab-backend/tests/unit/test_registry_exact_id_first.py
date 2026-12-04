"""Canonical IDs precede label lookup; all assertions use synthetic registry rows."""
import pytest
from tests.unit.test_registry_functional_coverage_boundaries import registry_db as registry_db, select
from tests.unit.test_registry_target_coverage import ids, row


def test_exact_id_retrieves_without_a_name_or_condition(registry_db):
    registry_db.add(row('STROKE_STS_001', [], name='Sit-to-Stand Training - Stroke'))
    registry_db.commit()
    pool = select(registry_db, ['STROKE_STS_001'])
    assert ids(pool) == ['STROKE_STS_001']
    assert pool.functional_targeting['clinical_fit_assessed'] is False


def test_id_wins_over_another_records_label(registry_db):
    registry_db.add_all([row('CANONICAL_ID', [], name='Canonical task'), row('OTHER', [], name='CANONICAL_ID')])
    registry_db.commit()
    assert ids(select(registry_db, ['CANONICAL_ID'])) == ['CANONICAL_ID']


def test_id_and_owned_name_share_one_candidate(registry_db):
    registry_db.add(row('EXACT_ID', [], name='Owned task'))
    registry_db.commit()
    pool = select(registry_db, ['EXACT_ID', 'Owned task'])
    assert ids(pool) == ['EXACT_ID']
    assert [t['status'] for t in pool.functional_targeting['targets']] == ['offered','offered']


def test_inactive_id_is_never_returned(registry_db):
    inactive = row('INACTIVE_ID', [], name='Inactive task')
    inactive.is_active = False
    registry_db.add(inactive)
    registry_db.commit()
    assert ids(select(registry_db, ['INACTIVE_ID'])) == []
