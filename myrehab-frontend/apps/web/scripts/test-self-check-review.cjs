/* plan-review/1.2.0 (engine G-B, 2026-10-11): the plan's own self-check is not
   an approval gate and not a doctor task. `self_check` is no longer a review
   kind, SELF_CHECK_UNREVIEWED is not a blocker, and the screen offers no
   "I have reviewed the failed self-check" control (which used to send
   plan_metadata.self_check_reviewed). Run: node scripts/test-self-check-review.cjs */
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const React = require('react');
const { renderToStaticMarkup } = require('react-dom/server');
const { createLoader, i18nOverride, dictionaries, runner } = require('./support/tsx-harness.cjs');

const state = { lang: 'en' };
const loader = createLoader({
  '@/lib/i18n': i18nOverride(state),
  'next/navigation': { useRouter: () => ({ push() {}, replace() {}, refresh() {} }), useSearchParams: () => new URLSearchParams(), usePathname: () => '/' },
}, { window: { location: { hash: '#all', pathname: '/', search: '' }, matchMedia: () => ({ matches: false }) } });
const fixtures = loader.load('e2e/fixtures/rehab-generation.ts');
const review = loader.load('src/components/uz/plan-safety-review.tsx');
const { PlanWorkspace } = loader.load('src/components/uz/plan-workspace.tsx');
const { check, finish } = runner('the self-check is not a doctor task (plan-review/1.2.0)');
const schema = JSON.parse(fs.readFileSync(path.join(__dirname, '../contracts/plan-review/1.2.0/plan-review.schema.json'), 'utf8'));

check('the pinned contract has no self_check kind', () => {
  assert.equal(schema.$defs.DecisionItem.properties.kind.enum.includes('self_check'), false);
  assert.equal(Object.hasOwn(review, 'SelfCheckReview'), false);
});
const contract = structuredClone(require('../contracts/plan-review/1.2.0/fixtures/jobs/process_state_self_check_unreviewed.json').review);
check('the served process-state fixture blocks nothing on the self-check', () => {
  assert.equal(contract.readiness.blockers.some((b) => b.reason === 'SELF_CHECK_UNREVIEWED'), false);
  assert.equal(contract.decision_queue.some((task) => task.kind === 'self_check'), false);
});
const served = { ...fixtures.PLAN_RESULT, escalation_level: 'escalated', escalation_reasons: [{ code: 'plan_self_check_failed', count: 1 }],
  __meta: { ...fixtures.PLAN_RESULT.__meta, self_check: { ok: false, violations: [{ code: 'language_inconsistent' }] } } };
for (const lang of Object.keys(dictionaries)) {
  state.lang = lang;
  const html = renderToStaticMarkup(React.createElement(PlanWorkspace, { result: served, review: contract, revision: 0, canEdit: true }));
  check(`${lang}: a failed self-check draws no review control and no task`, () => {
    assert.doesNotMatch(html, /data-self-check-review/);
    assert.doesNotMatch(html, /data-review-task-kind="self_check"/);
  });
}
finish();
