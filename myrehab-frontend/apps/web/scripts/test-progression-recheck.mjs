import assert from 'node:assert/strict';
import { test } from 'node:test';
import fs from 'node:fs';
import { clinicalPhaseStates, clinicalStageLabel } from '../src/components/uz/clinical-progress-stages.ts';

const bundle = (lang) => JSON.parse(fs.readFileSync(new URL(`../src/locales/${lang}.json`, import.meta.url), 'utf8'));

const recorded = ['prepare_case', 'assess_patient_context', 'check_readiness', 'retrieve_evidence',
  'match_exercises', 'author_grounded_rehabilitation_plan', 'validate_prescriptions',
  'verify_complete_artifact', 'bind_demonstrations', 'prepare_review']
  .map(id => ({ id, state: 'done', started_at: '2026-09-24T00:00:00Z' }));

test('a real repair recheck keeps verification active without a fourth group', () => {
  const stage = { id: 'recheck_repaired_artifact_paths', state: 'active', started_at: '2026-09-24T00:01:00Z' };
  assert.deepEqual(clinicalPhaseStates([...recorded, stage]), {
    understanding: 'done', constructing: 'done', verifying: 'active',
  });
  assert.deepEqual(clinicalPhaseStates(recorded), {
    understanding: 'done', constructing: 'done', verifying: 'done',
  });
  for (const lang of ['en', 'ru', 'uz', 'uz-Cyrl']) {
    const words = bundle(lang);
    const label = clinicalStageLabel(stage, (key, fallback) => words[key] ?? fallback);
    assert.notEqual(label, stage.id.replaceAll('_', ' '));
    assert.doesNotMatch(label, /LLM/);
  }
});

test('an unperformed optional recheck does not block a completed historical workflow', () => {
  assert.equal(clinicalPhaseStates([...recorded, {
    id: 'recheck_repaired_artifact_paths', state: 'skipped', started_at: null,
  }]).verifying, 'done');
});
