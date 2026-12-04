/* THE SAFETY REVIEW IS READ IN THE READER'S LANGUAGE OR NOT AT ALL (A-04, Astra live audit of dcc2b56;
   Fable audit 6). The engine wrote the acute review's prose in one language (English under the master),
   and ru/uz/uz-Cyrl doctors read "This Patient developed..." on their plan screens. The engine now
   projects the review per reader language at read: presented there, or its prose leaves the view and
   `localization.state` is NOT_READY. This screen then says so once, in the reader's language, and keeps
   the concerns' states and the verbatim quotes; it never draws English it did not receive.
   Run: node scripts/test-safety-review-language.cjs */
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const React = require('react');
const { renderToStaticMarkup } = require('react-dom/server');
const { createLoader, i18nOverride, dictionaries, html$, runner, root } = require('./support/tsx-harness.cjs');
const { check, finish } = runner('the safety review is read in the reader language or not at all');
const state = { lang: 'en' };
const loader = createLoader({
  '@/lib/i18n': i18nOverride(state),
  'next/navigation': { useRouter: () => ({ push() {}, replace() {}, refresh() {} }), useSearchParams: () => new URLSearchParams(), usePathname: () => '/' },
}, { window: { location: { hash: '#review', pathname: '/', search: '' }, matchMedia: () => ({ matches: false }) } });

const folder = path.join(root, 'contracts/plan-review/1.2.0/fixtures/jobs');
const job = fs.readdirSync(folder).map((name) => JSON.parse(fs.readFileSync(path.join(folder, name), 'utf8'))).find((item) => item.result?.__meta?.artifact?.safety_review?.concerns?.length);
assert.ok(job, 'a contract fixture carries an acute review with concerns');
const { PlanSafetyReview } = loader.load('src/components/uz/plan-safety-review.tsx');
const render = (result) => renderToStaticMarkup(React.createElement(PlanSafetyReview, { result, review: job.review, editable: false, busy: false, onDecide: async () => false }));

/* The engine's NOT_READY projection: prose removed, states, rule ids and quotes kept. */
const notReady = JSON.parse(JSON.stringify(job.result));
const record = notReady.__meta.artifact.safety_review;
record.reason = null;
record.blocking_missing_facts = [];
record.contradictions = [];
for (const concern of record.concerns) Object.assign(concern, { concern: null, urgency: null, required_action: null, reassessment_criteria: [], missing_information: [] });
record.localization = { language: 'ru', state: 'NOT_READY', verification: 'not_presented', unverified_paths: ['reason'] };

for (const lang of Object.keys(dictionaries)) {
  check(`${lang}: a review not presented in this language says so once and draws no prose`, () => {
    state.lang = lang;
    const html = render(notReady);
    assert.equal((html.match(/data-safety-review-language="not-ready"/g) || []).length, 1);
    assert.ok(html.includes(html$(dictionaries[lang].planSafetyReviewLanguageNotReady)));
    assert.ok(html.includes('data-concern-unworded='), 'each concern is named in the reader language');
  });
  check(`${lang}: a held review states that its displayed sentence needs confirmation`, () => {
    state.lang = lang;
    const held = JSON.parse(JSON.stringify(job.result));
    held.__meta.artifact.safety_review.reason = "Synthetic held review reason.";
    held.__meta.artifact.safety_review.localization = { language: lang, state: 'READY', verification: 'held', unverified_paths: [], held_paths: ['reason'] };
    held.__meta.artifact.disclosure_provenance = [{ disclosure_id: 'audit', source_kind: 'assessment_safety_review', source_path: 'reason', text: held.__meta.artifact.safety_review.reason, verification: 'held' }];
    const html = render(held);
    assert.equal((html.match(/data-safety-review-language="held"/g) || []).length, 1);
    assert.ok(html.includes(html$(dictionaries[lang].planSafetyReviewLanguageHeld)));
    assert.ok(!html.includes('data-safety-review-language="not-ready"'));
    assert.ok(html.includes('data-plan-held-sentence="disclosure.audit"'), 'the actual held review sentence is marked');
    assert.ok(html.includes(html$(dictionaries[lang].planHeldSentenceLabel)));
  });
  check(`${lang}: a review presented in this language carries no not-ready note`, () => {
    state.lang = lang;
    const ready = JSON.parse(JSON.stringify(job.result));
    ready.__meta.artifact.safety_review.localization = { language: lang, state: 'READY', verification: 'verified', unverified_paths: [] };
    assert.ok(!render(ready).includes('data-safety-review-language'));
  });
}
finish();
