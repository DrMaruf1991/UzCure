"""Execute the maintained manifest CLI with synthetic, complete typed rows."""
import copy
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
ROWS = json.loads((Path(__file__).parent / 'fixtures/registry_transaction/rows.json').read_text(encoding='utf8'))


@unittest.skipUnless(importlib.util.find_spec('psycopg2'), 'backend transaction driver psycopg2 required')
class TestRegistryCorrectionManifest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='registry_manifest_', dir=Path.cwd())
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name)
        self.before = self.path / 'before.jsonl'
        self.after = self.path / 'after.jsonl'
        self.output = self.path / 'changes.jsonl'
        self.write(self.before, ROWS)

    @staticmethod
    def write(path, rows):
        path.write_text(''.join(json.dumps(row) + '\n' for row in rows), encoding='utf8')

    def run_cli(self, *, package=False):
        command = (['-m', 'tools.registry_corrections.build_manifest'] if package else
                   [str(ROOT / 'tools/registry_corrections/build_manifest.py')])
        return subprocess.run([sys.executable, '-B', *command, '--before', str(self.before),
                               '--candidate', str(self.after), '--output', str(self.output)],
                              cwd=ROOT, capture_output=True, text=True, timeout=20,
                              env={**os.environ, 'PYTHONDONTWRITEBYTECODE': '1'})

    def test_direct_cli_reports_exact_artifact_hashes_counts_and_changed_fields(self):
        candidate = copy.deepcopy(ROWS)
        candidate[0]['clinical_profile']['fixture_review'] = 'synthetic correction'
        self.write(self.after, candidate)
        result = self.run_cli()
        self.assertEqual(result.returncode, 0, result.stderr)
        report = json.loads(result.stdout)
        self.assertEqual(report['counts'], {'total': 2, 'changed': 1, 'changed_approved': 1})
        self.assertEqual(report['changed_fields'], {'clinical_profile': 1})
        for key, path in [('before_sha256', self.before), ('candidate_sha256', self.after),
                          ('patches_sha256', self.output)]:
            self.assertEqual(report[key], hashlib.sha256(path.read_bytes()).hexdigest())
        self.assertEqual(report, json.loads(self.output.with_suffix('.manifest.json').read_text(encoding='utf8')))
        patches = [json.loads(line) for line in self.output.read_text(encoding='utf8').splitlines()]
        self.assertEqual(len(patches), 1)
        self.assertEqual(patches[0]['changes'], {'clinical_profile': candidate[0]['clinical_profile']})
        self.assertEqual(patches[0]['before_version'], ROWS[0]['version'])
        existing = self.output.read_bytes()
        self.assertNotEqual(self.run_cli().returncode, 0)
        self.assertEqual(self.output.read_bytes(), existing)

    def test_module_cli_preserves_unchanged_population_without_manufactured_changes(self):
        self.write(self.after, ROWS)
        result = self.run_cli(package=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout)['counts'], {'total': 2})
        self.assertEqual(self.output.read_bytes(), b'')

    def test_reordered_identity_is_not_adopted_as_a_correction(self):
        self.write(self.after, list(reversed(ROWS)))
        self.assertNotEqual(self.run_cli().returncode, 0)
        self.assertFalse(self.output.with_suffix('.manifest.json').exists())

    def test_population_change_never_produces_a_release_manifest(self):
        self.write(self.after, ROWS[:1])
        self.assertNotEqual(self.run_cli().returncode, 0)
        self.assertFalse(self.output.with_suffix('.manifest.json').exists())

    def test_workflow_owned_change_never_produces_a_release_manifest(self):
        rows = copy.deepcopy(ROWS)
        rows[0]['approval_status'] = 'pending_review'
        self.write(self.after, rows)
        self.assertNotEqual(self.run_cli().returncode, 0)
        self.assertFalse(self.output.with_suffix('.manifest.json').exists())
