const assert = require('node:assert/strict');
const { createLoader, runner } = require('./support/tsx-harness.cjs');
const { reviewDecisionScope } = createLoader().load('src/lib/use-review-decision-draft.ts');
const { check, finish } = runner('a language switch keeps the doctor\'s unsaved review decisions');

/* Astra ASTRA-ROOTS-1 R9 (live 07839c4d, f14396c): the doctor set the first decision's acknowledgement and note,
   switched ru -> uz-cyrl -> ru, and both came back empty. The draft scope was built from the WHOLE `job.review`,
   which carries the reader's translated texts, so one plan revision had one scope per language and the gate
   remounted (key={decisionScope}). A language switch is a view of the same document: the scope is its
   language-independent identity, and it still retires answers when the document or its decisions change. */
const item = (id, detail) => ({ id, code: 'FINDING', revision: 3, finding_ids: [id], kind: 'decision',
  details: { text: detail }, targets: [{ label: detail }], allowed_actions: ['acknowledge'], blocks_approval: true });
const languages = ['en', 'ru', 'uz', 'uz-cyrl'];
const presentation = (lang) => ({ contract_version: 'clinical_master/1', scope: 'plan_body', master_revision: 'a'.repeat(64),
  presentation_revision: (lang === 'ru' ? 'b' : 'c').repeat(64), requested_language: 'ru', displayed_language: lang,
  requested_view_language: lang, requested_state: 'READY', view_state: 'READY', authority: 'generated', editable: true,
  available_languages: languages, locale_states: Object.fromEntries(languages.map(x => [x, 'READY'])), fallback: null,
  not_ready: null });
const job = (lang, overrides = {}) => ({
  job_id: 'j1', patient_id: 7, edit_count: 3,
  result: { phases: [], __meta: { presentation: presentation(lang) } },
  review: { revision: 3, decision_queue: [item('d1', `${lang} detail`), item('d2', `${lang} other`)],
    notes: [item('n1', `${lang} note`)], exercises: [{ text: `${lang} dose` }] },
  ...overrides,
});

check('ru and uz-cyrl views of one revision share the scope', () =>
  assert.equal(reviewDecisionScope(job('ru')), reviewDecisionScope(job('uz-cyrl'))));
check('an edit retires the answers', () =>
  assert.notEqual(reviewDecisionScope(job('ru')), reviewDecisionScope(job('ru', { edit_count: 4 }))));
check('a changed decision set retires the answers', () => {
  const changed = job('ru');
  changed.review.decision_queue = [item('d1', 'ru detail'), item('d3', 'ru new')];
  assert.notEqual(reviewDecisionScope(job('ru')), reviewDecisionScope(changed));
});
check('a view-language blocker the approval request does not answer keeps the answers', () => {
  const held = job('uz-cyrl');
  held.review.readiness = { blockers: [{ reason: 'PRESENTATION_NOT_READY', details: { language: 'uz-Cyrl' }, resolution: 'job_state' }] };
  assert.equal(reviewDecisionScope(job('ru')), reviewDecisionScope(held));
});
check('a requirement the approval request answers retires them', () => {
  const ack = job('ru');
  ack.review.readiness = { blockers: [{ reason: 'CRITICAL_ACK_REQUIRED', details: {}, resolution: 'approval_request' }] };
  assert.notEqual(reviewDecisionScope(job('ru')), reviewDecisionScope(ack));
});
check('another job never shares them', () =>
  assert.notEqual(reviewDecisionScope(job('ru')), reviewDecisionScope(job('ru', { job_id: 'j2' }))));
finish();
