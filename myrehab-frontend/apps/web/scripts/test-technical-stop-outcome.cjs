/* A SAVED TECHNICAL-STOP DRAFT IS NEVER "PLAN READY" AND NEVER CERTIFIES A STAGE.
   The engine persists a doctor draft as `succeeded` (the saved draft) and now
   states the run's typed `outcome` and records the stage it stopped in as
   `stopped` (staging job 05d9d0e9 showed Assess "done" and "Plan ready" for a
   run that stopped). Run: node scripts/test-technical-stop-outcome.cjs */
const assert = require('node:assert/strict');
const { createLoader, dictionaries, runner } = require('./support/tsx-harness.cjs');
const loader = createLoader();
const { resolveOutcome } = loader.load('src/components/uz/progression-outcome.ts');
const { readClinicalStages, clinicalPhaseStates } = loader.load('src/components/uz/clinical-progress-stages.ts');
const { check, finish } = runner('a technical stop projects no success');

const complete = { contract_version: 'generation-completion/1.0.0', state: 'complete', draft_available: true, master_revision: 'a'.repeat(64),
  required_languages: ['en', 'ru', 'uz', 'uz-cyrl'], ready_languages: ['en', 'ru', 'uz', 'uz-cyrl'],
  locale_states: { en: 'READY', ru: 'READY', uz: 'READY', 'uz-cyrl': 'READY' } };
const job = (extra) => ({ status: 'succeeded', progress_step: 'done', generation_completion: complete, result: {}, ...extra });

check('a technical-stop draft is announced as a stopped draft, never "Plan ready"', () => {
  const outcome = resolveOutcome(job({ outcome: 'stopped_technical', verdict: 'technical_interruption' }));
  // The head's id contract (test-clinical-terminal-outcome): a technical stop is a technical failure.
  assert.equal(outcome.id, 'technical_failure');
  assert.notEqual(outcome.tone, 'ready');
  assert.equal(outcome.name.key, 'prog.state.draftTechnicalStop');
  assert.equal(outcome.body.key, 'prog.state.draftTechnicalStopBody');
});
check('a technical stop with no saved draft keeps the plain technical-failure name', () => {
  const outcome = resolveOutcome({ status: 'failed', outcome: null, error_code: 'PROVIDER_TIMEOUT' });
  assert.equal(outcome.id, 'technical_failure');
  assert.equal(outcome.name.key, 'prog.state.technicalFailure');
});
check('a completed_four_language plan is "Plan ready"; a settled row without an outcome is not', () => {
  assert.equal(resolveOutcome(job({ outcome: 'completed_four_language' })).id, 'plan_ready');
  assert.equal(resolveOutcome(job({})).id, 'plan_incomplete');
  assert.equal(resolveOutcome(job({ outcome: 'draft_incomplete' })).id, 'plan_incomplete');
});
for (const lang of Object.keys(dictionaries)) {
  check(`${lang}: the stopped-draft outcome is worded`, () => {
    for (const key of ['prog.state.draftTechnicalStop', 'prog.state.draftTechnicalStopBody']) assert.ok(dictionaries[lang][key], key);
    assert.notEqual(dictionaries[lang]['prog.state.draftTechnicalStop'], dictionaries[lang]['prog.state.planReady']);
  });
}
check('a stage the run stopped in is read, and its phase is stopped, never done', () => {
  const ids = ['prepare_case', 'assess_patient_context', 'check_readiness', 'match_exercises', 'retrieve_evidence',
    'author_grounded_rehabilitation_plan', 'validate_prescriptions', 'verify_complete_artifact', 'bind_demonstrations', 'prepare_review'];
  const state = { prepare_case: 'done', assess_patient_context: 'stopped', prepare_review: 'done' };
  const stages = readClinicalStages(ids.map(id => ({ id, state: state[id] || 'pending', started_at: null, completed_at: null })));
  assert.ok(stages, 'a `stopped` row is a readable server list');
  assert.equal(clinicalPhaseStates(stages).understanding, 'stopped');
});
finish();
