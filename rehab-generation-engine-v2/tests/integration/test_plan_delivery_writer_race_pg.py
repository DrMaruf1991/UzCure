"""Actual writer SQL at the conflicting-delivery boundary, isolated PostgreSQL."""
import ast
import os
from datetime import datetime, timezone
from pathlib import Path
import pytest
from sqlalchemy import text
from tests.integration.test_identity_and_hot_polls_pg import pg

pytestmark = pytest.mark.skipif('postgresql' not in os.environ.get('TEST_DATABASE_URL', ''), reason='Requires isolated PostgreSQL')

def test_a_racing_delivery_does_not_abort_the_plan_writer(pg):
    source = Path('app/features/plan_generation/infrastructure/plan_writer.py').read_text(encoding='utf-8')
    statements = [n.value.strip() for n in ast.walk(ast.parse(source))
                  if isinstance(n, ast.Constant) and isinstance(n.value, str)
                  and 'plan_delivery_confirmation' in n.value
                  and n.value.strip().startswith(('SELECT id FROM', 'INSERT INTO'))]
    selects = [s for s in statements if s.startswith('SELECT')]
    inserts = [s for s in statements if s.startswith('INSERT')]
    assert len(inserts) == 1
    values = dict(plan_id=990081, patient_id=990082, clinic_id=1, now=datetime.now(timezone.utc))
    with pg.connect() as first, pg.connect() as racing:
        tx = first.begin()
        try:
            first.execute(text('SET LOCAL session_replication_role = replica'))
            for sql in selects:
                assert first.execute(text(sql), values).first() is None
            # Another writer commits after the original writer's existence read.
            with racing.begin():
                racing.execute(text('SET LOCAL session_replication_role = replica'))
                racing.execute(text('INSERT INTO plan_delivery_confirmation(plan_id, patient_id, clinic_id) VALUES(:plan_id,:patient_id,:clinic_id)'), values)
            first.execute(text(inserts[0]), values)
            assert first.execute(text('SELECT count(*) FROM plan_delivery_confirmation WHERE plan_id=:plan_id AND patient_id=:patient_id'), values).scalar_one() == 1
        finally:
            tx.rollback()
            with racing.begin():
                racing.execute(text('SET LOCAL session_replication_role = replica'))
                racing.execute(text('DELETE FROM plan_delivery_confirmation WHERE plan_id=:plan_id AND patient_id=:patient_id'), values)
