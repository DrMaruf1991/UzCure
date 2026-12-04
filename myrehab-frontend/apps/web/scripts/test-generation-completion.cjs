const assert = require('node:assert/strict');
const { createLoader, runner } = require('./support/tsx-harness.cjs');
const { resolveOutcome } = createLoader().load('src/components/uz/progression-outcome.ts');
const { check, finish } = runner('saved drafts are not four-language completion');

const completion = {
  contract_version: 'generation-completion/1.0.0',
  state: 'incomplete', draft_available: true, master_revision: 'revision-a',
  required_languages: ['en', 'ru', 'uz', 'uz-cyrl'], ready_languages: ['en'],
  locale_states: { en: 'READY', ru: 'UNVERIFIED', uz: 'MISSING', 'uz-cyrl': 'BUDGET_EXHAUSTED' },
  reasons: ['presentations_incomplete'], initial_generation_complete: false,
};

check('persisted succeeded draft with missing locales is explicitly incomplete', () => {
  const result = resolveOutcome({ status: 'succeeded', result: { exercises: [] }, generation_completion: completion });
  assert.equal(result.id, 'plan_incomplete');
  assert.notEqual(result.tone, 'ready');
  assert.equal(result.name.key, 'prog.state.planIncomplete');
});

check('four verified presentations remain available for review', () => {
  const complete = { ...completion, state: 'complete', ready_languages: completion.required_languages,
    locale_states: { en: 'READY', ru: 'READY', uz: 'READY', 'uz-cyrl': 'READY' } };
  assert.equal(resolveOutcome({ status: 'succeeded', outcome: 'completed_four_language', generation_completion: complete }).id, 'plan_ready');
});

check('unknown current presentation readiness is not a green outcome', () => {
  assert.equal(resolveOutcome({ status: 'succeeded', generation_completion: { ...completion, state: 'unavailable' } }).id, 'plan_incomplete');
});

check('the completion field cannot turn a running or failed job into success', () => {
  assert.equal(resolveOutcome({ status: 'running', generation_completion: completion }), null);
  assert.equal(resolveOutcome({ status: 'failed', outcome_kind: 'technical', failure_class: 'transient', generation_completion: completion }).id, 'technical_failure');
});
check('completion of an older master cannot mark the presented revision ready', () => {
  const complete = { ...completion, state: 'complete', ready_languages: completion.required_languages,
    locale_states: { en: 'READY', ru: 'READY', uz: 'READY', 'uz-cyrl': 'READY' } };
  for (const presentation of [{ master_revision: 'revision-b' }, {}, null]) {
    assert.equal(resolveOutcome({ status: 'succeeded', outcome: 'completed_four_language', generation_completion: complete,
      result: { __meta: { presentation } } }).id, 'plan_incomplete');
  }
  assert.equal(resolveOutcome({ status: 'succeeded', outcome: 'completed_four_language', generation_completion: complete,
    result: { __meta: { presentation: { master_revision: 'revision-a' } } } }).id, 'plan_ready');
});

check('an optimistic label without complete locale evidence remains incomplete', () => {
  for (const invalid of [
    { state: 'complete' },
    { ...completion, state: 'complete' },
    { ...completion, state: 'complete', required_languages: ['en', 'en', 'en', 'en'] },
  ]) assert.equal(resolveOutcome({ status: 'succeeded', generation_completion: invalid }).id, 'plan_incomplete');
});
finish();
