/* THE DECISION IS SAID ONCE (web r9; owner reference FINAL_v2 minus its duplicates).
   e1498120 stated the server's decision count four times: the head link
   "Safety decisions: n", the Evidence & review tab badge, the Doctor attention
   panel's count and its link "All review tasks (n)". The count lives in Doctor
   attention only; what blocks approval is the approve bar's own blocker.
   Run: node scripts/test-decision-said-once.cjs (fails on e1498120). */
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const React = require('react');
const { renderToStaticMarkup } = require('react-dom/server');
const { createLoader, i18nOverride, runner, root } = require('./support/tsx-harness.cjs');

const LOCATION = { hash: '#overview', pathname: '/', search: '' };
const state = { lang: 'en' };
const loader = createLoader({
  '@/lib/i18n': i18nOverride(state),
  'next/navigation': { useRouter: () => ({ push() {}, replace() {}, refresh() {} }), useSearchParams: () => new URLSearchParams(), usePathname: () => '/' },
}, { window: { location: LOCATION, matchMedia: () => ({ matches: false }) } });
const { PLAN_RESULT } = loader.load('e2e/fixtures/rehab-generation.ts');
const { PlanWorkspace } = loader.load('src/components/uz/plan-workspace.tsx');
const { check, finish } = runner('the decision count is said once');

const job = JSON.parse(fs.readFileSync(path.join(root, 'contracts/plan-review/1.2.0/fixtures/jobs/acute_review_open.json'), 'utf8'));
const review = structuredClone(job.review);
const result = structuredClone(PLAN_RESULT);
result.findings = [7, 8].map((n) => ({ finding_id: `synthetic-${n}`, code: 'VERIFICATION_DISSENT', claim_path: 'phases.0.exercises.0', detail: 'Synthetic detail', subject: `Synthetic subject ${n}` }));
review.decision_queue = [
  ...review.decision_queue,
  ...result.findings.map((row) => ({ id: `finding_group:${row.finding_id}`, kind: 'finding_group', gate: 'safety_decision', code: 'VERIFICATION_DISSENT', severity: 'attention', outcome: 'DOCTOR_ATTENTION', blocks_approval: true, blocking_reason: 'FINDING_DISPOSITION_MISSING', targets: [row.claim_path], finding_ids: [row.finding_id], allowed_actions: ['acknowledged', 'amended', 'stopped'], current_decision: null, revision: review.revision, details: {} })),
];
const N = review.decision_queue.length;
review.counts = { ...review.counts, total: N };
const draw = (tab) => { LOCATION.hash = `#${tab}`; return renderToStaticMarkup(React.createElement(PlanWorkspace, { result, review, revision: review.revision, canEdit: false, documentLangCode: 'en' })); };
const visibleText = (html) => html.replace(/<[^>]+>/g, ' ').replace(/\s+/g, ' ');

/* The retired phrases, in the four languages e1498120 shipped them. */
const RETIRED = [
  /Safety decisions: \d/, /All review tasks \(\d+\)/,
  /Решений по безопасности: \d/, /Все задачи проверки \(\d+\)/,
  /Xavfsizlik qarorlari: \d/, /Barcha tekshiruv vazifalari \(\d+\)/,
  /Хавфсизлик қарорлари: \d/, /Барча текширув вазифалари \(\d+\)/,
];

for (const lang of ['en', 'ru', 'uz', 'uz-Cyrl']) {
  check(`${lang}: the count is in Doctor attention, and nowhere else on any tab`, () => {
    state.lang = lang;
    const overview = draw('overview');
    const reviewTab = draw('review');
    assert.equal((overview.match(/data-plan-attention-count=/g) ?? []).length, 1, 'Doctor attention states the count');
    assert.match(overview, new RegExp(`data-plan-attention-count="${N}"`));
    for (const html of [overview, reviewTab]) {
      assert.doesNotMatch(html, /data-plan-review-count=/, 'no head link with the count');
      assert.doesNotMatch(html, /data-plan-tab-count=/, 'no tab badge with the count');
      for (const phrase of RETIRED) assert.doesNotMatch(visibleText(html), phrase);
    }
  });
}
state.lang = 'en';
finish();
