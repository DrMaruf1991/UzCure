/* A SERVER CODE IS NEVER RESPELLED AS ENGLISH WORDS (translation root, 2026-10-11).
   Staging afa8373c, tka job 8b29f360d37d471f9cb3918b6e248a5e: the engine sent
   result.__meta.artifact.safety_review.concerns[1] = { rule_id:
   "current_orthostatic_dizziness", concern: "" } and plan-safety-review.tsx
   (readable(), c95e099d) printed "current orthostatic dizziness" on the ru, uz
   and uz-Cyrl plan screens (staging-probes/TRANSLATION/before.json). The same
   `code.replace(/_/g, " ")` was the fallback label of eight more places. A code
   the screen has no word for is named by a locale key in the reader's language;
   check-hardcoded-copy.mjs refuses the pattern in source.
   Run: node scripts/test-code-never-worded.cjs */
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const React = require('react');
const { renderToStaticMarkup } = require('react-dom/server');
const { createLoader, i18nOverride, dictionaries, html$, runner, root } = require('./support/tsx-harness.cjs');
const { check, finish } = runner('a server code is never respelled as English words');
const state = { lang: 'en' };
const loader = createLoader({
  '@/lib/i18n': i18nOverride(state),
  'next/navigation': { useRouter: () => ({ push() {}, replace() {}, refresh() {} }), useSearchParams: () => new URLSearchParams(), usePathname: () => '/' },
}, { window: { location: { hash: '#review', pathname: '/', search: '' }, matchMedia: () => ({ matches: false }) } });

/* The staging shape on a contract fixture: an acute review whose concern the
   engine did not word. */
const folder = path.join(root, 'contracts/plan-review/1.2.0/fixtures/jobs');
const job = fs.readdirSync(folder).map((name) => JSON.parse(fs.readFileSync(path.join(folder, name), 'utf8'))).find((item) => item.result?.__meta?.artifact?.safety_review?.concerns?.length);
assert.ok(job, 'a contract fixture carries an acute review with concerns');
const unworded = { ...job.result.__meta.artifact.safety_review.concerns[0], rule_id: 'current_orthostatic_dizziness', concern: '', currency: 'CURRENT_UNRESOLVED', state: 'UNCERTAIN' };
job.result.__meta.artifact.safety_review.concerns = [unworded];
const { PlanSafetyReview } = loader.load('src/components/uz/plan-safety-review.tsx');
for (const lang of Object.keys(dictionaries)) {
  check(`${lang}: an unworded safety concern is named in the reader's language, not by its rule id`, () => {
    state.lang = lang;
    const html = renderToStaticMarkup(React.createElement(PlanSafetyReview, { result: job.result, review: job.review, editable: false, busy: false, onDecide: async () => false }));
    assert.ok(!html.includes('current orthostatic dizziness'), 'the rule id was respelled as words');
    assert.ok(html.includes('data-concern-unworded="current_orthostatic_dizziness"'), 'the unworded concern is drawn');
    // Current UI names the server's currency, not an invented clinical detail.
    assert.ok(html.includes(html$(dictionaries[lang].planSafetyCurrent)));
  });
}

const { planPathLabel } = loader.load('src/lib/withheld-reason-label.ts');
const { buildProgressionView } = loader.load('src/components/uz/progression-phases.ts');
for (const lang of Object.keys(dictionaries)) {
  const t = (key, fallback) => dictionaries[lang][key] ?? fallback ?? key;
  check(`${lang}: a place and a progress step the screen has no word for are named generically`, () => {
    const label = planPathLabel('phases.0.future_extension_field', t);
    assert.ok(!/future extension/i.test(label), label);
    assert.ok(label.includes(dictionaries[lang].planFieldOther), label);
    const view = buildProgressionView({ status: 'running', phases: [{ id: 'understanding', state: 'done' }, { id: 'a_new_server_phase', state: 'active' }] });
    const step = view.unplaceable.find((row) => row.id === 'a_new_server_phase');
    assert.ok(step, 'the unplaceable phase is still stated');
    assert.equal(step.labelKey, 'planProgressStepUnnamed');
  });
}
check('four languages word the generic names', () => {
  for (const key of ['planSafetyCurrent', 'planSafetyStateUncertain', 'planFieldOther', 'planProgressStepUnnamed']) {
    for (const lang of ['ru', 'uz', 'uz-Cyrl']) assert.notEqual(dictionaries[lang][key], dictionaries.en[key], `${lang} ${key}`);
  }
});
finish();
