const assert = require('node:assert/strict');
const path = require('node:path');
const React = require('react');
const { renderToStaticMarkup } = require('react-dom/server');
const { createLoader, i18nOverride, runner } = require('./support/tsx-harness.cjs');
/* The plan screen opens the tab its address names (#overview, #rehab, #safety, #meds, #review). */
const PLAN_LOCATION = { hash: '#review', pathname: '/', search: '' };
/* Every tab of the plan screen, in order: content assertions read the whole plan. */
// The current workspace renders one document, not five independently mounted tabs.
const everyTab = (draw) => draw();
const loader = createLoader({
  '@/lib/i18n': i18nOverride({ lang: 'en' }),
  'next/navigation': { useRouter: () => ({ push() {}, replace() {}, refresh() {} }), useSearchParams: () => new URLSearchParams(), usePathname: () => '/' },
}, { window: { location: PLAN_LOCATION, matchMedia: () => ({ matches: false }) } });
const { PLAN_RESULT } = loader.load('e2e/fixtures/rehab-generation.ts');
const modulePath = process.env.BASELINE_WORKSPACE_FILE
  ? path.relative(loader.root, process.env.BASELINE_WORKSPACE_FILE) : 'src/components/uz/plan-workspace.tsx';
const { PlanWorkspace } = loader.load(modulePath);
const { check, finish } = runner('actual plan reader links to displayed item anchors');
const result = structuredClone(PLAN_RESULT);
result.phases = [{ ...result.phases[0], exercises: [
  { ...result.phases[0].exercises[0], name: 'Surviving A', contraindications: '' },
  { ...result.phases[0].exercises[0], name: 'Surviving B', contraindications: 'Synthetic restriction' },
] }];
result.drug_interactions = [{ title: 'Low original first', severity: 'OK', description: 'First' }, { title: 'High original second', severity: 'Block', description: 'Second' }];
result.diet_plan = { recommended_foods: [{ category: 'Food A' }, { category: 'Food B' }], foods_to_avoid: [], supplements: [], tailored_for: [], additional_recommendations: [] };
/* plan-review/1.2.0 + UI-R1 (be877815): a finding is drawn once, inside its
   server task record, and its place links to the item's anchor. An exercise
   finding is placed by the server (findings[i].row: the CURRENT path, engine
   root 4.1), so the authored phases.0.exercises.2 (exercise 0 withheld)
   arrives as phases.0.exercises.1 and is never shifted again by the client. */
result.findings = [
  { claim_path: 'phases.0.exercises.2.reps', row: { occurrence_id: 'ex-0000000002', path: 'phases.0.exercises.1', delivered: true } },
  { claim_path: 'drug_interactions.1.description' },
  { claim_path: 'diet_plan.recommended_foods.1' },
].map((row, i) => ({ ...row, finding_id: `synthetic-${i}`, code: 'VERIFICATION_DISSENT', detail: 'Synthetic navigation check', gate: 'safety_decision' }));
result.__meta.safety.gates = [{ gate: 'content_authority', withheld_content_paths: ['phases.0.exercises.0'] }];
const review = structuredClone(require('../contracts/plan-review/1.2.0/fixtures/jobs/decisions_only.json').review);
review.decision_queue = result.findings.map((row, i) => ({ id: `finding_group:SYNTHETIC_${i}`, kind: 'finding_group', gate: 'safety_decision', code: 'VERIFICATION_DISSENT', severity: 'attention', outcome: 'DOCTOR_ATTENTION', blocks_approval: true, blocking_reason: 'FINDING_DISPOSITION_MISSING', targets: [row.row ? row.row.path : row.claim_path], finding_ids: [row.finding_id], allowed_actions: ['acknowledged', 'amended', 'stopped'], current_decision: null, revision: 0, details: {} }));
review.revision = 0; review.readiness.revision = 0;
const html = everyTab(() => renderToStaticMarkup(React.createElement(PlanWorkspace, { result, review, revision: 0, canEdit: false, documentLangCode: 'en' })));
const record = (id) => html.split(`data-review-task="${id}"`)[1]?.split('</li>')[0] ?? '';
check('an exercise finding links, inside its own record, to the server-placed current exercise and the row exists', () => {
  assert.match(record('finding_group:SYNTHETIC_0'), /data-review-task-show="phases\.0\.exercises\.1\.reps"/);
  assert.doesNotMatch(html, /data-review-task-show="phases\.0\.exercises\.0/);
  assert.match(html, /id="plan-item-phases-0-exercises-1"/);
});
check('severity sorting retains source-index identity for the original second interaction', () => {
  const first = html.indexOf('data-plan-item-path="drug_interactions.1"');
  const second = html.indexOf('data-plan-item-path="drug_interactions.0"');
  assert.ok(first >= 0 && second > first, 'critical item should display first with its original index');
  assert.match(record('finding_group:SYNTHETIC_1'), /data-review-task-show="drug_interactions\.1\.description"/);
  assert.match(html, /id="plan-item-drug_interactions-1"/);
});
check('diet finding and contraindication each have the matching rendered target', () => {
  assert.match(record('finding_group:SYNTHETIC_2'), /data-review-task-show="diet_plan\.recommended_foods\.1"/);
  assert.match(html, /id="plan-item-diet_plan-recommended_foods-1"/);
  assert.match(html, /data-contraindication-target="plan-item-phases-0-exercises-1"/);
});
finish();
