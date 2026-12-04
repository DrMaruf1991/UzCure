"""Execute the canonical registry export against real PostgreSQL admission cases."""
import os
import unittest
import uuid

from uzcure_v4.registry import rows_from_postgres

# 2026-11-29 (concurrent v1259 merge): the direct loader now takes receipts from the backend projection table and
# refuses a database without it. These cases are a database from BEFORE that table, which is served only in the
# explicit legacy mode; the guards under test are unchanged and run in that mode.
LEGACY = "legacy_verified_absent"


@unittest.skipUnless(os.environ.get('V4_TEST_PG_URL'), 'V4_TEST_PG_URL not set')
class RegistryExportPostgresTests(unittest.TestCase):
    def test_offerable_ids_and_unknown_safety_are_preserved(self):
        import psycopg
        from psycopg import sql
        from psycopg.conninfo import make_conninfo
        url = os.environ['V4_TEST_PG_URL']
        schema = 'registry_test_' + uuid.uuid4().hex
        fields = ('exercise_id canonical_name display_name aliases specialty body_region category subcategory '
                  'allowed_phases applicable_conditions contraindications precautions safety_level default_sets '
                  'default_reps default_hold default_frequency dosage_ranges equipment_needed supervision_level '
                  'instructions video_url amount_requirement').split()
        with psycopg.connect(url, autocommit=True) as db:
            db.execute(sql.SQL('CREATE SCHEMA {}').format(sql.Identifier(schema)))
            try:
                db.execute(sql.SQL('CREATE TABLE {}.exercise_library ({}, is_active boolean, approval_status text)').format(
                    sql.Identifier(schema), sql.SQL(', ').join(sql.SQL('{} text').format(sql.Identifier(f)) for f in fields)))
                for eid, active, approval, safety in [
                    ('unknown', True, 'approved', None), ('empty', True, 'approved', '[]'),
                    ('recorded', True, 'approved', '["specific restriction"]'),
                    ('retired', False, 'approved', None), ('draft', True, 'pending_review', None),
                ]:
                    db.execute(sql.SQL('INSERT INTO {}.exercise_library (exercise_id,is_active,approval_status,contraindications) VALUES (%s,%s,%s,%s)').format(sql.Identifier(schema)),
                               (eid, active, approval, safety))
                rows = rows_from_postgres(make_conninfo(url, options=f'-c search_path={schema}'), LEGACY)
                self.assertEqual([r['exercise_id'] for r in rows], ['empty', 'recorded', 'unknown'])
                self.assertIsNone(rows[-1]['contraindications'])
                db.execute(sql.SQL('CREATE TABLE {}.audit_logs (resource_type text,event_type text,success text)').format(sql.Identifier(schema)))
                # A database without accepted receipts remains supported.
                self.assertEqual(len(rows_from_postgres(make_conninfo(url, options=f'-c search_path={schema}'), LEGACY)), 3)
                db.execute(sql.SQL("INSERT INTO {}.audit_logs VALUES ('exercise_library','registry.metadata.accept','true')").format(sql.Identifier(schema)))
                # The standalone SQL loader cannot evaluate backend-owned receipt authority.
                # It must refuse rather than silently downgrade an accepted row.
                with self.assertRaisesRegex(RuntimeError, 'receipt'):
                    rows_from_postgres(make_conninfo(url, options=f'-c search_path={schema}'), LEGACY)
                db.execute(sql.SQL('DELETE FROM {}.audit_logs').format(sql.Identifier(schema)))
                db.execute(sql.SQL('ALTER TABLE {}.audit_logs ENABLE ROW LEVEL SECURITY').format(sql.Identifier(schema)))
                with self.assertRaisesRegex(RuntimeError, 'receipt absence under audit RLS'):
                    rows_from_postgres(make_conninfo(url, options=f'-c search_path={schema}'), LEGACY)
            finally:
                db.execute(sql.SQL('DROP SCHEMA {} CASCADE').format(sql.Identifier(schema)))
