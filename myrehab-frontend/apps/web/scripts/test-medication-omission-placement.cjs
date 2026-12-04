/* The author's note on the medicines (an omitted_sections row bound to
   medication_schedule) is stated once, in the medicines section beside the
   schedule, with its held marker, and not again under "Not covered by this
   plan" (staging audit 2026-10-27: the table cannot know it lists every
   medicine; the note sat collapsed). Real PlanWorkspace, every UI language.
   Run: node scripts/test-medication-omission-placement.cjs */
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const React = require('react');
const { renderToStaticMarkup } = require('react-dom/server');
const { createLoader, i18nOverride, dictionaries, html$, runner, root } = require('./support/tsx-harness.cjs');

const state = { lang: 'en' };
const loader = createLoader({
  '@/lib/i18n': i18nOverride(state),
  'next/navigation': { useRouter: () => ({ push() {}, replace() {}, refresh() {} }), useSearchParams: () => new URLSearchParams(), usePathname: () => '/' },
  '@/components/uz/plan-review-parts': (real) => ({ ...real, PlanSection: (props) => React.createElement(real.PlanSection, { ...props, open: true }) }),
}, { window: { location: { hash: '#all', pathname: '/', search: '' }, matchMedia: () => ({ matches: false }) } });
const { PlanWorkspace } = loader.load('src/components/uz/plan-workspace.tsx');
const { check, finish } = runner('the medicines note is stated once, beside the schedule');

const note = { section: ' Other current medicines ', reason: 'Insulin aspart is in the record but was not extracted. The Doctor should reconcile the full list.', section_keys: ['medication_schedule', 'drug_interactions'] };
const other = { section: 'Diet', reason: 'No diet in the record.', section_keys: ['diet_plan'] };
const served = JSON.parse(fs.readFileSync(path.join(root, 'e2e/fixtures/release-b-2026-10-11/hip.json'), 'utf8'));
const render = (meds, held = []) => {
  const result = structuredClone(served.result);
  Object.assign(result, { medication_schedule: meds, omitted_sections: [other, note] });
  Object.assign(result.__meta.presentation, { requested_language: 'en', displayed_language: 'en', requested_view_language: 'en', available_languages: ['en'], requested_state: 'READY', view_state: 'READY', not_ready: null, fallback: null, held_sentences: held });
  return renderToStaticMarkup(React.createElement(PlanWorkspace, { result, review: served.review, jobId: 'job-1', revision: served.review?.revision ?? 0, canEdit: false, documentLangCode: 'en' }));
};
const count = (html, needle) => html.split(needle).length - 1;
const held = [{ path: 'omitted_sections.1.reason', en: 'Source.', text: note.reason, problem: 'semantic_fidelity_not_verified' }];

for (const lang of Object.keys(dictionaries)) {
  state.lang = lang;
  const copy = dictionaries[lang];
  for (const [name, meds] of [['with medicines', [{ medication: 'Metformin', dose: '500 mg', time: '08:00' }]], ['with an empty schedule', []]]) {
    check(`${lang}: ${name}: the note is drawn once, titled, marked held, and not under "Not covered"`, () => {
      const html = render(meds, held);
      assert.equal(count(html, `${html$(note.reason)}</span>`), 1, 'the reason is drawn once (the attestation panel holds it in a textarea)');
      assert.ok(html.includes(html$(copy.planMedOmissionNote)), 'neutral label');
      assert.ok(html.includes('data-plan-held-sentence="omitted_sections.1.reason"'), 'held marker');
      assert.match(html, /data-omission-placed="medication_schedule"/);
      assert.ok(html.includes(html$('Other current medicines')) && !html.includes(html$(' Other current medicines ')), 'section text trimmed');
      const notCovered = (html.match(/<li[^>]*data-omitted-section=""[\s\S]*?<\/li>/g) || []).join('');
      assert.ok(!notCovered.includes(`${html$(note.reason)}</span>`));
      assert.ok(notCovered.includes(`${html$(other.reason)}</span>`), 'other omissions stay under "Not covered"');
    });
  }
}
finish();
