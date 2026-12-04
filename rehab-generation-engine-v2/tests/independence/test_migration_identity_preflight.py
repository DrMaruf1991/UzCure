"""Pure source preflight: no database, provider, credentials or application import."""
import importlib.util
import os
from pathlib import Path
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]
SPEC = importlib.util.spec_from_file_location('migration_identity', ROOT/'host-integration/migration_identity.py')
MODULE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MODULE)


class MigrationIdentityTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory(dir=os.environ.get('TMP'))
        self.root = Path(self.directory.name)
        (self.root/'alembic/versions').mkdir(parents=True)
        self.add('v1', None)
        self.add('v2', 'v1')
        self.head('v2')

    def tearDown(self):
        self.directory.cleanup()

    def add(self, revision, parent, name=None):
        (self.root/'alembic/versions'/f'{name or revision}.py').write_text(
            f'revision: str = {revision!r}\ndown_revision = {parent!r}\n', encoding='utf-8')

    def head(self, value):
        (self.root/'alembic/HEAD').write_text(value+'\n', encoding='utf-8')

    def test_current_identity_passes_without_importing_application(self):
        self.assertEqual(MODULE.verify(self.root), 'v2')

    def test_new_migration_with_stale_pointer_is_refused(self):
        self.add('v3', 'v2')
        with self.assertRaisesRegex(ValueError, 'head mismatch'):
            MODULE.verify(self.root)

    def test_parallel_heads_are_refused_even_if_one_is_named(self):
        self.add('v3', 'v1')
        with self.assertRaisesRegex(ValueError, 'head mismatch'):
            MODULE.verify(self.root)

    def test_missing_parent_is_refused(self):
        self.add('v3', 'absent')
        with self.assertRaisesRegex(ValueError, 'missing migration parents'):
            MODULE.verify(self.root)

    def test_duplicate_identity_is_refused(self):
        self.add('v2', 'v1', 'duplicate')
        with self.assertRaisesRegex(ValueError, 'duplicate migration identity'):
            MODULE.verify(self.root)

    def test_a_disconnected_cycle_cannot_hide_behind_one_valid_head(self):
        self.add('v3', 'v4')
        self.add('v4', 'v3')
        with self.assertRaisesRegex(ValueError, 'migration cycle'):
            MODULE.verify(self.root)

    def test_current_repository_migration_identity(self):
        self.assertEqual(MODULE.verify(ROOT), (ROOT/'alembic/HEAD').read_text(encoding='utf-8').strip())


if __name__ == '__main__':
    unittest.main()
