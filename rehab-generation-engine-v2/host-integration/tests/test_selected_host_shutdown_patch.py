"""Build-tooling regression: apply the real patch to exact selected host bytes.

Run explicitly with ``python -m unittest discover -s host-integration/tests``.
Git is a required assembly tool, not a new runtime-image dependency or skip.
Fixtures are immutable public host sources; application code is never imported.
"""
from __future__ import annotations

import ast
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]
FIXTURES = ROOT / 'tests/fixtures/selected_host_shutdown_46a8c3d'
HOST = '46a8c3d647bcfe0e4cc62901df0fc00218dca7b9'
PATCH = ROOT / 'host-integration/rc1-shutdown-drain.patch'


class SelectedHostShutdownPatchTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory(dir=os.environ.get('TMP'))
        self.addCleanup(self.directory.cleanup)
        self.root = Path(self.directory.name)
        receipt = json.loads((FIXTURES / 'source.json').read_text(encoding='utf-8'))
        self.assertEqual(receipt['host_commit'], HOST)
        for row in receipt['files']:
            value = (FIXTURES / row['fixture']).read_bytes()
            self.assertEqual(hashlib.sha256(value).hexdigest(), row['sha256'])
            self.assertNotIn(b'\r', value)
            target = self.root / row['source']
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(value)

    def apply(self, *, check=False, patch=PATCH):
        git = shutil.which('git')
        self.assertIsNotNone(git, 'Actual assembly regression requires the Git build tool')
        command = [git, '-c', 'core.autocrlf=false', '-c', 'core.eol=lf',
                   'apply', '--verbose', '--unsafe-paths']
        if check:
            command.append('--check')
        return subprocess.run(command + [str(patch)], cwd=self.root,
            env={**os.environ, 'GIT_CEILING_DIRECTORIES': str(self.root.parent)},
            capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=30)

    def test_actual_selected_host_accepts_patch_and_preserves_bounded_drain(self):
        checked = self.apply(check=True)
        self.assertEqual(checked.returncode, 0, checked.stderr)
        applied = self.apply()
        self.assertEqual(applied.returncode, 0, applied.stderr)
        self.assertNotIn('Skipped patch', applied.stderr)
        main = (self.root / 'app/main.py').read_text(encoding='utf-8')
        tree = ast.parse(main)
        calls = [node for node in ast.walk(tree) if isinstance(node, ast.Call)]
        drains = [node for node in calls if isinstance(node.func, ast.Name) and node.func.id == 'drain_inflight_jobs']
        self.assertEqual(len(drains), 1)
        self.assertLess(main.index('await drain_inflight_jobs()'), main.index('# 1. Close all WebSocket'))
        self.assertIn('_shutdown_budget = shutdown_drain_ceiling_seconds() + 30.0', main)
        self.assertIn('await asyncio.wait_for(_shutdown_sequence(), timeout=_shutdown_budget)', main)
        self.assertIn('release_jobs_for_shutdown', main)
        self.assertIn('_task.cancel()', main)
        ast.parse((self.root / 'tests/gates/test_uncertain_process_recovery.py').read_text(encoding='utf-8'))

    def test_compatibility_floor_requires_the_repaired_host_context(self):
        self.assertEqual((ROOT / 'host-integration/minimum-host-commit').read_text(encoding='utf-8').strip(), HOST)

    def test_changed_shutdown_semantics_refuse_instead_of_silently_skipping(self):
        main = self.root / 'app/main.py'
        value = main.read_text(encoding='utf-8')
        needle = 'await asyncio.wait_for(_shutdown_sequence(), timeout=30.0)'
        self.assertEqual(value.count(needle), 1)
        main.write_text(value.replace(needle, 'await another_shutdown_policy()'), encoding='utf-8', newline='\n')
        self.assertNotEqual(self.apply(check=True).returncode, 0)

    def test_old_damaged_context_cannot_claim_current_host_compatibility(self):
        main = self.root / 'app/main.py'
        value = main.read_text(encoding='utf-8')
        needle = 'timed out after 30 seconds - forcing exit'
        self.assertEqual(value.count(needle), 1)
        main.write_text(value.replace(needle, 'timed out after 30 seconds \u0432\u0402\u201d forcing exit'), encoding='utf-8', newline='\n')
        self.assertNotEqual(self.apply(check=True).returncode, 0)

    def test_selected_host_hermetic_patch_preserves_host_owned_release_paths(self):
        release_paths = self.root / 'tests/scripts/test_release_paths.py'
        before = release_paths.read_bytes()
        patch = ROOT / 'host-integration/host-hermetic-gate.patch'
        checked = self.apply(check=True, patch=patch)
        self.assertEqual(checked.returncode, 0, checked.stderr)
        applied = self.apply(patch=patch)
        self.assertEqual(applied.returncode, 0, applied.stderr)
        self.assertNotIn('Skipped patch', applied.stderr)
        self.assertEqual(release_paths.read_bytes(), before, 'Release-path retirement belongs to selected host')
        scan = (self.root / 'ops/check_committed_secrets.py').read_text(encoding='utf-8')
        self.assertIn('except OSError:', scan)
        self.assertIn('Path(".").rglob("*")', scan)
        self.assertIn('run.returncode == 0', scan)
        ast.parse(scan)


if __name__ == '__main__':
    unittest.main()
