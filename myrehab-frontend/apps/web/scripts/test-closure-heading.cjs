/* set-2 c3/c4 root: the plan screen headed a closure (a contraindicated or
   withheld plan) with plan-screen-copy.ts `closureAlertTitle`, a second
   four-language copy of the locale key planClosureRequired. The two had
   diverged in uz and uz-Cyrl ("talab qilinadi" against the locale's "talab
   etiladi"), so the certified locale wording never reached the screen. The
   Migration to plan-review/1.0.0 removes that inferred closure heading entirely.
   The server review queue now owns this entry point. Keep the no-duplicate-copy
   check and assert its actual four-language heading and authoritative count;
   a contraindicated result must not generate a competing client checklist.
   Run: node scripts/test-closure-heading.cjs */
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const React = require('react');
const { renderToStaticMarkup } = require('react-dom/server');
const { createLoader, i18nOverride, dictionaries, html$, root, runner } = require('./support/tsx-harness.cjs');

const state = { lang: 'en' };
/* The plan screen opens the tab its address names (#rehab, #safety, #meds, #review). */
const PLAN_LOCATION = { hash: '#review', pathname: '/', search: '' };
const loader = createLoader({
  '@/lib/i18n': i18nOverride(state),
  'next/navigation': { useRouter: () => ({ push() {}, replace() {}, refresh() {} }), useSearchParams: () => new URLSearchParams(), usePathname: () => '/' },
}, { window: { location: PLAN_LOCATION, matchMedia: () => ({ matches: false }) } });
const fixtures = loader.load('e2e/fixtures/rehab-generation.ts');
const { PlanWorkspace } = loader.load('src/components/uz/plan-workspace.tsx');
const { check, finish } = runner('the closure heading is the locale wording');
const { PLAN_REVIEW_QUEUE_COPY } = loader.load('src/lib/plan-review-queue-copy.ts');
const contract = require('../contracts/plan-review/1.2.0/fixtures/jobs/blocker_draft_has_no_plan.json').review;

check('plan-screen-copy.ts carries no second copy of the closure heading', () => {
  assert.doesNotMatch(fs.readFileSync(path.join(root, 'src/lib/plan-screen-copy.ts'), 'utf8'), /closureAlertTitle/);
});
for (const lang of Object.keys(dictionaries)) {
  state.lang = lang;
  const html = renderToStaticMarkup(React.createElement(PlanWorkspace, { result: { ...fixtures.PLAN_RESULT, verdict: 'contraindicated', phases: [] }, review: contract, revision: 0, canEdit: false }));
  check(`${lang}: a withheld plan uses the localized server review heading and recorded blocker count`, () => {
    const heading = /<h2\b[^>]*id="plan-review-queue-title"[^>]*>([^<]*)<\/h2>/.exec(html)?.[1];
    /* The heading is the gate the server put on the queue's items (safety_decision when any item
       carries it, else the first item's gate — plan-review-tasks headGate, Astra F-2, phase 1i).
       This fixture's queue is the DRAFT_HAS_NO_PLAN blocker, a plan-completion gate. */
    const headGate = contract.decision_queue.some((task) => task.gate === 'safety_decision') ? 'safety_decision' : (contract.decision_queue[0]?.gate ?? 'safety_decision');
    assert.equal(heading, html$(PLAN_REVIEW_QUEUE_COPY[lang].gates[headGate]));
    /* plan-review/1.2.0 (UI-R9): the panel holds the server's decisions; its count is theirs. */
    assert.equal(contract.counts.total, contract.decision_queue.length);
    assert.ok(html.includes(`data-review-decisions="${contract.decision_queue.length}"`));
    assert.ok(!html.includes('data-rg-attention='), 'no locally computed closure checklist');
  });
}
state.lang = 'en';
finish();
