"""Real PostgreSQL correction invariants, with captured DDL and synthetic rows.

Set V4_TEST_PG_URL to an isolated loopback PostgreSQL cluster and a database named
registry_*test or test_*. The test role needs CREATEDB and superuser privileges
for deliberate trigger-bypass adversarial tests. No production connection is
accepted. Each run creates and drops only its own UUID-named throwaway database.
"""
import copy
import importlib.util
import json
import os
from pathlib import Path
import re
import unittest
import uuid

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = Path(__file__).parent / 'fixtures' / 'registry_transaction'
ROWS = json.loads((FIXTURES / 'rows.json').read_text(encoding='utf8'))
PG_URL = os.environ.get('V4_TEST_PG_URL')
if PG_URL:
    # The operational executor uses the backend's psycopg2 dependency. Ordinary
    # engine-only tests can collect and skip without installing that driver.
    import psycopg2
    from psycopg2 import extensions, sql
    SPEC = importlib.util.spec_from_file_location('registry_transaction_under_test',
        ROOT / 'tools' / 'registry_corrections' / 'transaction.py')
    transaction = importlib.util.module_from_spec(SPEC)
    SPEC.loader.exec_module(transaction)


@unittest.skipUnless(PG_URL, 'V4_TEST_PG_URL isolated PostgreSQL required')
class TestRegistryCorrectionTransaction(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        params = extensions.parse_dsn(PG_URL)
        if params.get('host') not in {'127.0.0.1', '::1', 'localhost'}:
            raise RuntimeError('Correction tests require a loopback isolated test cluster')
        if params.get('hostaddr') not in {None, '127.0.0.1', '::1'}:
            raise RuntimeError('Correction tests reject non-loopback hostaddr overrides')
        # Override PGHOSTADDR as well as hostname lookup: localhost must never
        # route through an inherited environment or service configuration.
        params['hostaddr'] = '::1' if params['host'] == '::1' else '127.0.0.1'
        params.pop('service', None)
        params.pop('options', None)
        params['connect_timeout'] = '5'
        if not re.fullmatch(r'(?:registry(?:_[a-z0-9]+)*_test|test_[a-z0-9_]+|v4_test_[a-z0-9_]+)', params.get('dbname', '')):
            raise RuntimeError('Correction tests require an explicitly named test database')
        cls.admin = psycopg2.connect(**params)
        cls.admin.autocommit = True
        cls.database_name = 'registry_atomic_' + uuid.uuid4().hex
        cls.created = False
        cls.db = None
        cls.addClassCleanup(cls.cleanup_database)
        with cls.admin.cursor() as cursor:
            cursor.execute('SELECT datname FROM pg_database WHERE NOT datistemplate')
            names = [name.lower() for (name,) in cursor.fetchall()]
            if any('prod' in name or 'myrehab' in name for name in names):
                raise RuntimeError('Refusing a cluster containing production-named databases')
            cursor.execute('SELECT rolsuper, rolcreatedb FROM pg_roles WHERE rolname=current_user')
            superuser, createdb = cursor.fetchone()
            if not superuser or not createdb:
                raise RuntimeError('Use an isolated test administrator for adversarial trigger tests')
            cursor.execute(sql.SQL('CREATE DATABASE {}').format(sql.Identifier(cls.database_name)))
            cls.created = True
        params['dbname'] = cls.database_name
        # Caller search_path/options never control fixture placement or DDL.
        params.pop('options', None)
        cls.db = psycopg2.connect(**params)
        with cls.db.cursor() as cursor:
            cursor.execute((FIXTURES / 'schema.sql').read_text(encoding='utf8'))
            cursor.execute('SELECT count(*) FROM information_schema.columns '
                           "WHERE table_schema='public' AND table_name='exercise_library'")
            if cursor.fetchone()[0] != 54:
                raise AssertionError('Production fixture must retain all 54 typed columns')
        cls.db.commit()

    @classmethod
    def cleanup_database(cls):
        if cls.db is not None:
            cls.db.close()
        try:
            if cls.created:
                if not re.fullmatch(r'registry_atomic_[0-9a-f]{32}', cls.database_name):
                    raise RuntimeError('Refusing cleanup of a database not owned by this test run')
                with cls.admin.cursor() as cursor:
                    cursor.execute(sql.SQL('DROP DATABASE {}').format(sql.Identifier(cls.database_name)))
        finally:
            cls.admin.close()

    def setUp(self):
        self.db.rollback()
        with self.db.cursor() as c:
            c.execute('DROP TRIGGER IF EXISTS fixture_reject ON public.exercise_library')
            c.execute('DROP TRIGGER IF EXISTS fixture_cross_row ON public.exercise_library')
            c.execute('DROP TRIGGER IF EXISTS fixture_graph_mutation ON public.exercise_library')
            c.execute('TRUNCATE public.exercise_relationships, public.exercise_library CASCADE')
            for row in ROWS:
                c.execute('INSERT INTO public.exercise_library SELECT * FROM jsonb_populate_record(NULL::public.exercise_library,%s::jsonb)', (json.dumps(row),))
            c.execute("INSERT INTO public.exercise_relationships(source_exercise_id,target_exercise_id,relation_type,clinical_rationale) VALUES(%s,%s,'alternative','isolated fixture relation')", tuple((r['exercise_id'] for r in ROWS)))
        self.db.commit()
        self.before = self.read()
        self.patches = []
        for row in self.before:
            after = copy.deepcopy(row)
            after['clinical_profile']['transaction_fixture'] = 'reviewed isolated change'
            self.patches.append(transaction.make_patch(row, after))

    def read(self):
        with self.db.cursor() as c:
            c.execute('SELECT to_jsonb(e) FROM public.exercise_library e ORDER BY exercise_id')
            result = [row[0] for row in c.fetchall()]
        self.db.commit()
        return result

    def apply(self):
        return transaction.apply_patchset(self.db, self.patches, release_id='isolated-registry-release')

    def test_real_trigger_commit_and_exact_retry(self):
        result = self.apply()
        self.assertEqual(result['applied'], 2)
        for before, after in zip(self.before, self.read()):
            self.assertEqual(after['version'], before['version'] + 1)
        again = self.apply()
        self.assertEqual(again['applied'], 0)
        self.assertEqual(again['already_applied'], 2)
        self.assertEqual(result['graph_sha256'], again['graph_sha256'])

    def test_same_version_clinical_drift_is_rejected_before_any_write(self):
        with self.db.cursor() as c:
            c.execute("SET LOCAL session_replication_role='replica'")
            c.execute('UPDATE public.exercise_library SET precautions=\'["unbumped conflict"]\'::jsonb WHERE exercise_id=%s', (self.before[1]['exercise_id'],))
        self.db.commit()
        before = self.read()
        with self.assertRaises(transaction.RegistryDriftError):
            self.apply()
        self.assertEqual(self.read(), before)

    def test_revision_drift_rejects_entire_batch(self):
        with self.db.cursor() as c:
            c.execute('UPDATE public.exercise_library SET version=version+1 WHERE exercise_id=%s', (self.before[1]['exercise_id'],))
        self.db.rollback()
        with self.db.cursor() as c:
            c.execute('UPDATE public.exercise_library SET precautions=\'["new reviewed precaution"]\'::jsonb WHERE exercise_id=%s', (self.before[1]['exercise_id'],))
        self.db.commit()
        before = self.read()
        with self.assertRaises(transaction.RegistryDriftError):
            self.apply()
        self.assertEqual(self.read(), before)

    def test_mid_batch_real_database_failure_rolls_back_first_update(self):
        with self.db.cursor() as c:
            c.execute('CREATE OR REPLACE FUNCTION public.fixture_reject() RETURNS trigger LANGUAGE plpgsql AS $$ BEGIN IF NEW.exercise_id=' + "'" + self.before[1]['exercise_id'] + "' THEN RAISE EXCEPTION 'isolated fixture failure'; END IF; RETURN NEW; END $$")
            c.execute('CREATE TRIGGER fixture_reject BEFORE UPDATE ON public.exercise_library FOR EACH ROW EXECUTE FUNCTION public.fixture_reject()')
        self.db.commit()
        with self.assertRaises(psycopg2.Error):
            self.apply()
        self.assertEqual(self.read(), self.before)

    def test_graph_side_effect_is_rejected_and_rolled_back(self):
        with self.db.cursor() as c:
            c.execute('CREATE OR REPLACE FUNCTION public.fixture_graph_mutation() RETURNS trigger LANGUAGE plpgsql AS $$ BEGIN DELETE FROM public.exercise_relationships; RETURN NEW; END $$')
            c.execute('CREATE TRIGGER fixture_graph_mutation AFTER UPDATE ON public.exercise_library FOR EACH ROW EXECUTE FUNCTION public.fixture_graph_mutation()')
        self.db.commit()
        with self.assertRaises(transaction.RegistryDriftError):
            self.apply()
        self.assertEqual(self.read(), self.before)
        with self.db.cursor() as c:
            c.execute('SELECT count(*) FROM public.exercise_relationships')
            self.assertEqual(c.fetchone()[0], 1)
        self.db.commit()

    def test_retirement_and_approval_changes_are_not_generic_data_repairs(self):
        for field, value in [('is_active', False), ('approval_status', 'pending_review')]:
            after = {**self.before[0], field: value}
            with self.assertRaises(transaction.RegistryDriftError):
                transaction.make_patch(self.before[0], after)

    def test_review_media_and_graph_edits_blocked_in_manifest_and_executor(self):
        changes = {
            'governance_tier': 'REVIEW_REQUIRED', 'video_status': 'verified',
            'next_exercise_id': self.before[1]['exercise_id'],
            'prerequisite_exercise_id': self.before[1]['exercise_id'],
            'approval_status': 'pending_review', 'is_active': False,
            'video_url': 'https://example.invalid/fixture.mp4',
            'thumbnail_url': 'https://example.invalid/fixture.png',
            'video_content_sha256': '0' * 64,
            'video_content_review': {'fixture': 'unapproved'},
            'video_managed_object_id': '00000000-0000-0000-0000-000000000001',
        }
        self.assertEqual(len(changes), 11)
        for field, value in changes.items():
            row = self.before[0]
            if row[field] == value:
                continue
            after = {**row, field: value}
            with self.assertRaises(transaction.RegistryDriftError):
                transaction.make_patch(row, after)
            forged = {**self.patches[0], 'changes': {field: value}, 'after_sha': transaction.canonical_sha(transaction.clinical_state(after))}
            with self.assertRaises(transaction.RegistryDriftError):
                transaction.apply_patchset(self.db, [forged], release_id='fixture')
            self.assertEqual(self.before, self.read())

    def test_deferred_cross_row_trigger_cannot_escape_commit_verification(self):
        with self.db.cursor() as cursor:
            cursor.execute(sql.SQL("""
                CREATE OR REPLACE FUNCTION public.fixture_cross_row() RETURNS trigger
                LANGUAGE plpgsql AS $$ BEGIN
                  IF NEW.exercise_id={} THEN
                    UPDATE public.exercise_library SET change_reason='deferred unreviewed effect'
                    WHERE exercise_id={};
                  END IF;
                  RETURN NEW;
                END $$
            """).format(sql.Literal(self.before[1]['exercise_id']), sql.Literal(self.before[0]['exercise_id'])))
            cursor.execute('CREATE CONSTRAINT TRIGGER fixture_cross_row AFTER UPDATE '
                           'ON public.exercise_library DEFERRABLE INITIALLY DEFERRED '
                           'FOR EACH ROW EXECUTE FUNCTION public.fixture_cross_row()')
        self.db.commit()
        with self.assertRaises(transaction.RegistryDriftError):
            self.apply()
        self.assertEqual(self.before, self.read())

    def test_mixed_before_and_exact_after_rows_refuse_partial_adoption(self):
        transaction.apply_patchset(self.db, self.patches[:1], release_id='isolated-registry-release')
        partial = self.read()
        with self.assertRaises(transaction.RegistryDriftError):
            self.apply()
        self.assertEqual(partial, self.read())

    def test_exact_after_content_with_another_release_is_not_a_retry(self):
        transaction.apply_patchset(self.db, self.patches, release_id='different-isolated-release')
        other_release = self.read()
        with self.assertRaises(transaction.RegistryDriftError):
            self.apply()
        self.assertEqual(other_release, self.read())

    def test_cross_row_trigger_rolls_back_for_patched_and_unpatched_targets(self):
        with self.db.cursor() as c:
            c.execute(sql.SQL("CREATE OR REPLACE FUNCTION public.fixture_cross_row() RETURNS trigger LANGUAGE plpgsql AS $$ BEGIN IF NEW.exercise_id={} THEN UPDATE public.exercise_library SET change_reason='unreviewed side effect' WHERE exercise_id={}; END IF; RETURN NEW; END $$").format(sql.Literal(self.before[1]['exercise_id']), sql.Literal(self.before[0]['exercise_id'])))
            c.execute('CREATE TRIGGER fixture_cross_row AFTER UPDATE ON public.exercise_library FOR EACH ROW EXECUTE FUNCTION public.fixture_cross_row()')
        self.db.commit()
        for patches in [self.patches, self.patches[1:]]:
            with self.assertRaises(transaction.RegistryDriftError):
                transaction.apply_patchset(self.db, patches, release_id='fixture')
            self.assertEqual(self.before, self.read())

    def test_changed_reiterable_rolls_back_earlier_writes(self):
        source = self.patches

        class ChangedManifest:
            rounds = 0

            def __iter__(self):
                self.rounds += 1
                for i, original in enumerate(source):
                    patch = copy.deepcopy(original)
                    if self.rounds > 1 and i == 1:
                        patch['changes']['clinical_profile'] = {'wrong': 'replacement'}
                    yield patch
        with self.assertRaises(transaction.RegistryDriftError):
            transaction.apply_patchset(self.db, ChangedManifest(), release_id='fixture')
        self.assertEqual(self.before, self.read())

    def test_replay_with_changed_payload_is_rejected(self):
        self.apply()
        self.patches[0]['changes']['clinical_profile'] = {'unreviewed': 'wrong'}
        with self.assertRaises(transaction.RegistryDriftError):
            self.apply()

    def test_verified_video_instruction_cannot_be_overwritten(self):
        row = copy.deepcopy(self.before[0])
        row['video_status'] = 'verified'
        after = copy.deepcopy(row)
        after['instructions']['en'] = 'unreviewed replacement'
        with self.assertRaises(transaction.RegistryDriftError):
            transaction.make_patch(row, after)

    def test_forged_after_hash_is_rejected_before_writes(self):
        self.patches[1]['after_sha'] = '0' * 64
        with self.assertRaises(transaction.RegistryDriftError):
            self.apply()
        self.assertEqual(self.read(), self.before)

    def test_disabled_revision_trigger_refuses_correction(self):
        with self.db.cursor() as c:
            c.execute('ALTER TABLE public.exercise_library DISABLE TRIGGER zz_registry_review_revision')
        self.db.commit()
        try:
            with self.assertRaises(transaction.RegistryDriftError):
                self.apply()
            self.assertEqual(self.read(), self.before)
        finally:
            with self.db.cursor() as c:
                c.execute('ALTER TABLE public.exercise_library ENABLE TRIGGER zz_registry_review_revision')
            self.db.commit()
