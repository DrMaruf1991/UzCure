/* THE DOCTOR'S UNCONFIRMED SENTENCES CAN BE REWRITTEN OR REMOVED IN PLACE (staging job d5255278, 2026-10-30).
   Asserts, against the real modules, in all four reader languages: one input per pending sentence in the language it was
   saved as, the not-confirmed mark only on the paths the engine named, Remove only inside a list row, Save blocked
   until there is text, and the plan-body helpers (rewrite one path, remove the whole row).
   Run: node scripts/test-unconfirmed-sentences.cjs */
const assert = require('node:assert/strict');
const React = require('react');
const { renderToStaticMarkup } = require('react-dom/server');
const { createLoader, i18nOverride, dictionaries, html$, runner } = require('./support/tsx-harness.cjs');
const { check, finish } = runner('unconfirmed sentences are rewritten or removed in place');
const state = { lang: 'en' };
const loader = createLoader({ '@/lib/i18n': i18nOverride(state) }, { window: { location: { hash: '', pathname: '/', search: '' }, matchMedia: () => ({ matches: false }) } });
const { PlanUnconfirmedSentences } = loader.load('src/components/uz/plan-unconfirmed-sentences.tsx');
const { pendingSentences, listRowOf, setAtPath, spliceRowAt, remapSentenceLanguages } = loader.load('src/lib/plan-presentation.ts');
const sentences = [
  { path: 'drug_interactions.0.title', text: 'Dorilar ozaro tasir qilmaydi' },
  { path: 'summary', text: 'qisqacha' },
  { path: 'phases.0.goal', text: 'maqsad' },
  { path: 'phases.0.exercises.1.instructions', text: 'yoʻriqnoma' },
];
const render = (extra = {}) => renderToStaticMarkup(React.createElement(PlanUnconfirmedSentences, {
  language: 'ru', languageName: 'Russian', sentences, unconfirmed: ['drug_interactions.0.title'], enabled: true,
  onSave: async () => true, ...extra }));
for (const lang of Object.keys(dictionaries)) check(`${lang}: panel copy, language attribute, mark and Remove only in a list row`, () => {
  state.lang = lang;
  const html = render();
  for (const key of ['planUnconfirmedTitle', 'planUnconfirmedRewrite']) assert.ok(html.includes(html$(dictionaries[lang][key])), key);
  assert.equal((html.match(/data-plan-unconfirmed-input=/g) || []).length, 4);
  assert.equal((html.match(/lang="ru"/g) || []).length >= 2, true);
  assert.equal((html.match(/data-plan-unconfirmed-badge=/g) || []).length, 1);
  assert.equal((html.match(/data-plan-unconfirmed-remove=/g) || []).length, 2);
  assert.ok(html.includes('data-plan-unconfirmed-remove="drug_interactions.0.title"'));
  assert.ok(html.includes('data-plan-unconfirmed-remove="phases.0.exercises.1.instructions"'));
  assert.ok(!html.includes('data-plan-unconfirmed-remove="phases.0.goal"'), 'a whole phase is never removable');
  assert.ok(!html.includes('data-plan-unconfirmed-remove="summary"'));
  assert.ok(html.includes(html$(dictionaries[lang].planUnconfirmedNotConfirmed)));
});
check('nothing renders without sentences; a disabled panel disables Save', () => {
  assert.equal(render({ sentences: [] }), '');
  assert.match(render({ enabled: false }), /data-plan-unconfirmed-save=""[^>]*disabled=""/);
});
for (const key of ['planRefreshStoppedRewrite', 'planUnconfirmedTitle', 'planUnconfirmedBody', 'planUnconfirmedLanguage', 'planUnconfirmedNotConfirmed', 'planUnconfirmedRewrite', 'planUnconfirmedRemove', 'planUnconfirmedRemoveConfirm', 'planUnconfirmedSaved', 'planUnconfirmedOtherLanguage', 'planUnconfirmedSwitch', 'planUnconfirmedReload', 'planUnconfirmedWrittenIn', 'planUnconfirmedHowRelabel', 'planRefusal_SENTENCE_LANGUAGE_NOT_PENDING', 'planRefusal_EDIT_TEXT_WRONG_SCRIPT'])
  check(`${key}: four locales, translated`, () => { for (const lang of ['ru', 'uz', 'uz-Cyrl']) assert.notEqual(dictionaries[lang][key], dictionaries.en[key]); });
check('pendingSentences keeps only {path,text} string pairs', () => {
  const p = { pending_localized_edit: { language: 'ru', paths: [], sentences: [{ path: 'a.0', text: 'x' }, { path: 'b', text: 3 }, null, { text: 'y' }] } };
  assert.deepEqual(pendingSentences(p).map(r => r.path), ['a.0']);
  assert.equal(pendingSentences({ pending_localized_edit: { language: 'ru', paths: ['a'] } }).length, 0);
  assert.equal(pendingSentences(null).length, 0);
});
check('listRowOf names the nearest list row, or none', () => {
  assert.equal(listRowOf('drug_interactions.0.title'), 'drug_interactions.0');
  assert.equal(listRowOf('phases.0.exercises.2.instructions'), 'phases.0.exercises.2');
  assert.equal(listRowOf('red_flags.1'), 'red_flags.1');
  assert.equal(listRowOf('phases.0.goal'), null, 'a whole phase is rewrite only');
  assert.equal(listRowOf('phases.2.name'), null);
  assert.equal(listRowOf('summary'), null);
  assert.equal(listRowOf('plan_metadata.note'), null);
});
check('setAtPath rewrites one sentence; spliceRowAt removes the whole row; unknown paths change nothing', () => {
  const plan = { drug_interactions: [{ title: 'a', description: 'b' }, { title: 'c', description: 'd' }], red_flags: ['x', 'y'], summary: 's' };
  assert.equal(setAtPath(plan, 'drug_interactions.0.title', 'new'), true);
  assert.equal(plan.drug_interactions[0].title, 'new');
  assert.equal(plan.drug_interactions[0].description, 'b');
  assert.equal(setAtPath(plan, 'red_flags.1', 'z'), true);
  assert.equal(plan.red_flags.join(), 'x,z');
  assert.equal(setAtPath(plan, 'nope.0.title', 'q'), false);
  assert.equal(spliceRowAt(plan, 'drug_interactions.0.description'), true);
  assert.equal(JSON.stringify(plan.drug_interactions), '[{"title":"c","description":"d"}]');
  assert.equal(spliceRowAt(plan, 'summary'), false);
  plan.phases = [{ goal: 'g', exercises: [{ instructions: 'a' }, { instructions: 'b' }] }];
  assert.equal(spliceRowAt(plan, 'phases.0.goal'), false);
  assert.equal(plan.phases.length, 1);
  assert.equal(spliceRowAt(plan, 'phases.0.exercises.1.instructions'), true);
  assert.equal(plan.phases[0].exercises.length, 1);
  assert.equal(plan.summary, 's');
});
check('pendingSentences keeps a declarable language and drops English or unknown ones', () => {
  const p = { pending_localized_edit: { language: 'ru', paths: [], sentences: [{ path: 'a.0', text: 'x', language: 'uz' }, { path: 'b.0', text: 'y', language: 'en' }, { path: 'c.0', text: 'z' }] } };
  assert.deepEqual(pendingSentences(p).map(r => r.language), ['uz', undefined, undefined]);
});
check('remapSentenceLanguages: a row removed before, after or in the same list as the key', () => {
  const remap = (keys, removals) => JSON.stringify(remapSentenceLanguages(Object.fromEntries(keys.map(k => [k, 'uz'])), removals));
  // removed before: later siblings move up by one
  assert.equal(remap(['drug_interactions.1.title'], ['drug_interactions.0']), '{"drug_interactions.0.title":"uz"}');
  // removed after: the key stays
  assert.equal(remap(['drug_interactions.0.title'], ['drug_interactions.1']), '{"drug_interactions.0.title":"uz"}');
  // the removed row itself: dropped
  assert.equal(remap(['drug_interactions.1.title', 'drug_interactions.1.description'], ['drug_interactions.1']), '{}');
  // two removals before the key, and a key in another list is untouched
  assert.equal(remap(['red_flags.3', 'drug_interactions.2.title'], ['red_flags.0', 'red_flags.1']), '{"red_flags.1":"uz","drug_interactions.2.title":"uz"}');
  // nested list: exercises of phase 0 shift, exercises of phase 1 do not
  assert.equal(remap(['phases.0.exercises.2.instructions', 'phases.1.exercises.2.instructions'], ['phases.0.exercises.0']), '{"phases.0.exercises.1.instructions":"uz","phases.1.exercises.2.instructions":"uz"}');
  assert.equal(remap(['a.0'], []), '{"a.0":"uz"}');
});
finish();
