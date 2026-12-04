/** Navigation regressions use synthetic server-placed paths. They test the real
 * frontend route, not backend clinical decisions.
 *
 * plan-review/1.2.0 (49fb1d74, engine root 4.1): every path the screen receives
 * is the row's CURRENT path, placed by the server; the client never shifts it
 * by withheld rows (unit guard: scripts/test-row-identity.cjs and
 * test-plan-finding-target.cjs). be877815 (UI-R1) retired the client-built
 * findings list: a finding reaches the screen as one server review task, whose
 * "show" link (data-review-task-show) moves to the exact place. f2d8d5d1 put
 * those tasks in the one safety bar. */
import { expect, test, type Page } from '@playwright/test';
import { mockRehabApi, planJob, PLAN_JOB, PLAN_RESULT } from './fixtures/rehab-generation';
import { syntheticPlanReview } from './fixtures/review-contract';
import severities from '../contracts/plan-review/1.2.0/fixtures/jobs/all_severities.json';
import type { ReviewDecisionItem } from '../src/lib/plan-review-contract';

type Dict = Record<string, unknown>;
const TASK = 'critical_interaction:navigation';

async function openTarget(page: Page, target: string) {
  const result = structuredClone(PLAN_RESULT) as unknown as Dict;
  result.phases = [{ ...PLAN_RESULT.phases[0], exercises: [
    { ...PLAN_RESULT.phases[0].exercises[0], name: 'Surviving prescription A', contraindications: '' },
    { ...PLAN_RESULT.phases[0].exercises[0], name: 'Surviving prescription B', contraindications: 'Synthetic row-specific restriction' },
  ] }];
  result.drug_interactions = [
    { title: 'Synthetic first interaction', description: 'First recorded interaction', severity: 'OK' },
    { title: 'Synthetic second interaction', description: 'Second recorded interaction', severity: 'Block' },
  ];
  result.diet_plan = { recommended_foods: [{ category: 'Synthetic food A' }, { category: 'Synthetic food B' }], foods_to_avoid: [], supplements: [], tailored_for: [], additional_recommendations: [] };
  const review = syntheticPlanReview(result);
  // One server task naming the target, shaped as the pinned contract's own critical_interaction task.
  const task = { ...structuredClone(severities.review.decision_queue[0]), id: TASK, targets: [target], revision: 0 } as ReviewDecisionItem;
  review.decision_queue = [task];
  review.counts = { ...review.counts, total: 1, blocking: 1,
    by_gate: { ...review.counts.by_gate, safety_decision: 1 },
    by_kind: { ...review.counts.by_kind, critical_interaction: 1 },
    by_severity: { ...review.counts.by_severity, critical: 1 } };
  review.readiness = { ...review.readiness, approvable: false,
    blockers: [{ details: {}, reason: 'CRITICAL_ACK_REQUIRED', resolution: 'approval_request' }] };
  await page.addInitScript(() => localStorage.setItem('myrehab_lang', 'en'));
  await mockRehabApi(page, { job: planJob({ result, review }) });
  await page.route('**/plans/jobs**', route => route.request().method() === 'GET'
    ? route.fallback() : route.fulfill({ status: 405, body: '{}' }));
  await page.goto(`${process.env.NEXT_PUBLIC_BASE_PATH ?? ''}/dashboard/composer?job_id=${PLAN_JOB}`);
  await expect(page.locator('[data-screen="plan"]')).toBeVisible();
  await openSafetyBar(page);
  const link = page.locator(`[data-review-task="${TASK}"] [data-review-task-show]`);
  await expect(link).toHaveCount(1);
  return link;
}

async function openSafetyBar(page: Page) {
  const bar = page.locator('[data-plan-safety-bar]');
  if (await bar.getAttribute('open') === null) await bar.locator('[data-plan-safety-toggle]').click();
  await expect(bar).toHaveAttribute('open', '');
}

test('a server-placed exercise target focuses that exact current row', async ({ page }) => {
  const link = await openTarget(page, 'phases.0.exercises.1.reps');
  await link.click();
  const target = page.locator('[data-exercise-path="phases.0.exercises.1"]');
  await expect(target).toBeFocused();
  await expect(target).toBeInViewport();
  await expect(target.locator('[data-exercise-name]')).toContainText('Surviving prescription B');
  await expect(page.locator('[data-exercise-path="phases.0.exercises.0"]')).not.toBeFocused();
});

test('a phase-level target links to its phase without selecting a row', async ({ page }) => {
  const link = await openTarget(page, 'phases.0.goal');
  await link.click();
  await expect(page.locator('#plan-phase-0')).toBeFocused();
  await expect(page.locator('[data-exercise-path="phases.0.exercises.0"]')).not.toBeFocused();
  await expect(page.locator('[data-exercise-path="phases.0.exercises.1"]')).not.toBeFocused();
});

for (const [path, item, content] of [
  ['drug_interactions.1.description', 'drug_interactions.1', 'Synthetic second interaction'],
  ['diet_plan.recommended_foods.1', 'diet_plan.recommended_foods.1', 'Synthetic food B'],
] as const) {
  test(`a target opens its grouped parent and focuses exact ${item}`, async ({ page }) => {
    const link = await openTarget(page, path);
    await link.click();
    const target = page.locator(`[data-plan-item-path="${item}"]`);
    await expect(target).toBeFocused();
    await expect(target).toBeVisible();
    await expect(target).toBeInViewport();
    await expect(target).toContainText(content);
  });
}

test('contraindication link focuses its displayed exercise', async ({ page }) => {
  await openTarget(page, 'phases.0.exercises.1.reps');
  await page.locator('[data-contraindication-target="plan-item-phases-0-exercises-1"]').click();
  const target = page.locator('[data-exercise-path="phases.0.exercises.1"]');
  await expect(target).toBeFocused();
  await expect(target.locator('[data-exercise-name]')).toContainText('Surviving prescription B');
});
