import { expect, test, type Page } from '@playwright/test';
import { mockRehabApi, planJob, PLAN_JOB, PLAN_RESULT } from './fixtures/rehab-generation';
import copd from './fixtures/audit-copd-generated-plan.json';
import succeeded from './fixtures/job-records/v1/succeeded.json';
import type { PlanCondition } from '../src/lib/plan-condition';

/* THE SCREEN STATES ITS OWN CONDITION; THIS ASSERTS ON IT (30 Sep 2026).
 *
 * Every loss of plan content so far was found by somebody happening to look.
 * The workspace now measures, after every change to what it draws, whether
 * each prose string of each field it claims to render is on the screen, and
 * writes the answer on its root (lib/plan-condition.ts). Here every recorded
 * plan, in every interface language, must state zero losses; and a plan
 * carrying content no component draws must state that loss by its path, so
 * the statement is proven to see a loss rather than to always say "none". */

const PLANS: Record<string, Record<string, unknown>> = {
  fixture: PLAN_RESULT as Record<string, unknown>,
  'recorded COPD plan': copd as Record<string, unknown>,
  'recorded succeeded job': succeeded.result as Record<string, unknown>,
};

async function condition(page: Page): Promise<PlanCondition> {
  const root = page.getByTestId('plan-workspace');
  await expect(root).toHaveAttribute('data-plan-condition', /fields/);
  return JSON.parse((await root.getAttribute('data-plan-condition'))!);
}

for (const [name, result] of Object.entries(PLANS)) {
  for (const language of ['en', 'ru', 'uz', 'uz-Cyrl']) {
    test(`${name} states no lost content (${language})`, async ({ page }) => {
      await page.addInitScript((l) => localStorage.setItem('myrehab_lang', l), language);
      await mockRehabApi(page, { job: planJob({ result }) });
      await page.goto(`/dashboard/composer?job_id=${PLAN_JOB}`);
      await expect(page.getByTestId('plan-workspace')).toBeVisible();
      /* Sections mount their content on first open; the statement names the
         ones still folded. Open them all, then the statement is complete. */
      await page.locator('[data-expand-all]').click();
      await expect.poll(async () => (await condition(page)).folded).toEqual([]);
      /* The statement is rewritten after every change to what is drawn; the
         workspace draws its sections over several frames, so the assertion
         is on the settled statement, and a loss that never settles fails
         with its paths. */
      await expect.poll(async () => (await condition(page)).lost, { timeout: 15_000 }).toEqual([]);
      const stated = await condition(page);
      expect(Object.keys(stated.fields).length, 'the statement measured the plan').toBeGreaterThan(0);
      await expect(page.getByTestId('plan-workspace')).toHaveAttribute('data-plan-lost', '0');
    });
  }
}

test('content no component draws is stated as lost, by its path', async ({ page }) => {
  const phases = structuredClone((PLAN_RESULT as { phases: Array<Record<string, unknown>> }).phases);
  phases[0] = { ...phases[0], unrendered_note: 'This sentence has no component that draws it anywhere.' };
  await mockRehabApi(page, { job: planJob({ result: { ...PLAN_RESULT, phases } }) });
  await page.goto(`/dashboard/composer?job_id=${PLAN_JOB}`);
  await page.locator('[data-expand-all]').click();
  await expect.poll(async () => (await condition(page)).lost.map((loss) => loss.path), { timeout: 15_000 }).toEqual(['phases.0.unrendered_note']);
  await expect(page.getByTestId('plan-workspace')).toHaveAttribute('data-plan-lost', '1');
});

/* Found live on staging, 30 Sep 2026: a fact group's rows past the third were
   left unmounted until "Show all", so their quotes were not on the page; and a
   claim quoting a plan item as a JSON record was measured by its
   serialization. Folded rows stay mounted, hidden by a class; a JSON claim is
   measured field by field, as it is drawn. */
test('folded case facts and a structured claim are on the page', async ({ page }) => {
  const facts = ['walks ten metres with a frame', 'needs help rising from a chair', 'stands for two minutes',
    'climbs four steps with a rail', 'dresses the upper body alone'].map((quote) => ({ category: 'mobility', source_quote: quote }));
  const claim = { claim_path: 'safety_alerts.0', claim_text: JSON.stringify({ alert: 'Standing dizziness recorded', detail: 'Blood pressure fell on standing in the ward record.' }),
    grounding_source: 'patient_context', evidence_pmids: [], applicability: 'applicable', conflict_status: 'clear', freshness_status: 'current' };
  await mockRehabApi(page, { job: planJob({ result: { ...PLAN_RESULT, case_facts: facts, claim_provenance: [claim] } }) });
  await page.goto(`/dashboard/composer?job_id=${PLAN_JOB}`);
  await page.locator('[data-expand-all]').click();
  await expect.poll(async () => (await condition(page)).folded).toEqual([]);
  await expect.poll(async () => (await condition(page)).lost, { timeout: 15_000 }).toEqual([]);
  const stated = await condition(page);
  expect(stated.fields.case_facts).toEqual([5, 5]);
  expect(stated.fields.claim_provenance).toEqual([2, 2]);
  await expect(page.locator('[data-context-folded]')).toHaveCount(2);
  await expect(page.locator('[data-context-folded]').first()).toBeHidden();
});
