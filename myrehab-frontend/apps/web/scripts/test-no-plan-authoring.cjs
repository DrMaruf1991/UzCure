// Staging 706f/61b8 (engine 4a69ef3): a technical-stop draft has no plan. The
// server now states plan_available false and every locale MISSING (one rule with
// generation_completion); the body is the doctor's authoring draft. It must render
// for writing the plan, never as "language not ready", and never substitute a
// different language. A selectable language is never disabled by readiness.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const { createLoader, runner } = require('./support/tsx-harness.cjs');
const owner = createLoader().load('src/lib/plan-presentation.ts');
const { check, finish } = runner('a draft with no plan is the doctor authoring view, in every language');
const languages = ['en', 'ru', 'uz', 'uz-cyrl'];
function noPlan(requested, displayed, extra = {}) {
  return { contract_version: 'clinical_master/1', scope: 'plan_body', master_revision: 'a'.repeat(64),
    presentation_revision: 'b'.repeat(64), requested_language: requested, displayed_language: displayed,
    requested_view_language: displayed, requested_state: 'MISSING', view_state: 'MISSING', authority: 'generated',
    editable: true, available_languages: [], locale_states: Object.fromEntries(languages.map(x => [x, 'MISSING'])),
    fallback: null, not_ready: null, plan_available: false, no_plan_reason: 'no_plan_generated', ...extra };
}
for (const lang of languages) {
  check(`${lang}: no-plan draft renders as the authoring view`, () => {
    assert.equal(owner.presentationNotReady(noPlan(lang, lang), lang), null);
    assert.equal(owner.presentationNotReady(noPlan(lang, lang), null), null);
  });
  check(`${lang}: a no-plan view in another language is still not substituted`, () => {
    const other = languages.find(x => x !== lang);
    assert.ok(owner.presentationNotReady(noPlan(lang, other), lang));
  });
  check(`${lang}: a non-editable no-plan view is not opened`, () => {
    assert.ok(owner.presentationNotReady(noPlan(lang, lang, { editable: false }), lang));
  });
}
check('a missing translation of a real plan is still withheld', () => {
  const raw = noPlan('ru', 'ru', { plan_available: true, available_languages: ['en'], editable: false,
    not_ready: { state: 'NOT_READY', language: 'ru', view_state: 'MISSING', reason: null } });
  assert.equal(owner.presentationNotReady(raw, 'ru')?.viewState, 'MISSING');
});
check('the language selector is never disabled by readiness', () => {
  const src = fs.readFileSync(path.join(__dirname, '../src/components/uz/plan-workspace.tsx'), 'utf8');
  const buttons = src.match(/data-presentation-language=\{code\}[^\n]*/g) || [];
  assert.equal(buttons.length, 2);
  for (const b of buttons) assert.ok(!/available_languages\.includes/.test(b), b.slice(0, 160));
});
finish();
