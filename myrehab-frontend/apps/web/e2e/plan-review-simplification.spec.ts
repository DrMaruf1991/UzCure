import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';

import { expect, test, type Page } from '@playwright/test';
import AxeBuilder from '@axe-core/playwright';
import { PLAN_JOB, PLAN_RESULT, mockRehabApi, planJob } from './fixtures/rehab-generation';
import { PLAN_WORKSTATION_COPY } from '../src/lib/plan-workstation-copy';

/*
 * THE FIVE-TAB PLAN SCREEN (owner reference FINAL_v2, web r9; plan-review/1.2.0).
 * The six-section rail this spec used to assert was retired with e1498120.
 * Invariants, in all four interface languages:
 *   - five tabs, each holding its own sections; a collapsed section opens in
 *     place and its content is there;
 *   - an editable note is a quiet mark at its place (the programme length on
 *     the head's duration) whose body carries the note's words; it is never a
 *     task; a record note is a line of the collapsed Evidence notes;
 *   - a review task's "show in plan" opens the tab that holds the row and
 *     focuses it; the old #evidence address opens Evidence & review;
 *   - the screen states zero lost fields on every tab;
 *   - the tabs, tools and the review tab pass axe.
 */
const LOCALES = ['en', 'ru', 'uz', 'uz-Cyrl'] as const;
const corpus = (locale: string) => JSON.parse(readFileSync(resolve(process.cwd(), `src/locales/${locale}.json`), 'utf8')) as Record<string, string>;
const approvable = (JSON.parse(readFileSync(resolve(process.cwd(), 'contracts/plan-review/1.2.0/fixtures/jobs/approvable.json'), 'utf8')) as { review: Record<string, unknown> }).review;

type Dict = Record<string, unknown>;
const item = (over: Dict) => ({ severity: 'attention', outcome: 'PROCEED', blocks_approval: false, blocking_reason: null, current_decision: null, revision: 0, details: {}, allowed_actions: [], ...over });

function reviewJob() {
  const result = {
    ...structuredClone(PLAN_RESULT),
    goals: [{ text: 'Return to independent dressing', kind: 'functional' }],
    case_facts: [{ category: 'problem', source_quote: 'Recorded fracture context' }],
    findings: [
      { finding_id: 'timeline-weeks', code: 'TIMELINE_AWAITING_DOCTOR', claim_path: 'plan_metadata.total_duration_weeks', subject: '', detail: '', message_key: 'finding.TIMELINE_AWAITING_DOCTOR' },
      { finding_id: 'empty-diet', code: 'UNDISCLOSED_EMPTY_SECTIONS', claim_path: 'diet_plan', subject: '', detail: '', message_key: 'finding.UNDISCLOSED_EMPTY_SECTIONS' },
      { finding_id: 'interaction-1', code: 'VERIFICATION_DISSENT', claim_path: 'drug_interactions.0', row: { occurrence_id: 'ddi-0', path: 'drug_interactions.0', delivered: true }, subject: 'Amlodipine + exertion', detail: '', message_key: 'finding.VERIFICATION_DISSENT' },
    ],
  };
  const review = {
    ...structuredClone(approvable),
    decision_queue: [item({ id: 'finding_group:VERIFICATION_DISSENT', kind: 'finding_group', gate: 'safety_decision', code: 'VERIFICATION_DISSENT', severity: 'attention', outcome: 'DOCTOR_ATTENTION', targets: ['drug_interactions.0'], finding_ids: ['interaction-1'], allowed_actions: ['acknowledged', 'amended', 'stopped'] })],
    notes: [
      item({ id: 'timeline:programme', kind: 'timeline', gate: 'editable_field', code: 'TIMELINE_AWAITING_DOCTOR', targets: ['plan_metadata.total_duration_weeks'], finding_ids: ['timeline-weeks'] }),
      item({ id: 'finding_group:UNDISCLOSED_EMPTY_SECTIONS', kind: 'finding_group', gate: 'record', code: 'UNDISCLOSED_EMPTY_SECTIONS', targets: ['diet_plan'], finding_ids: ['empty-diet'] }),
    ],
  } as Dict;
  (review.counts as Dict) = { ...(approvable.counts as Dict), total: 1 };
  return planJob({ result, review, edit_count: 0 });
}

async function open(page: Page, locale: string, hash = '') {
  await page.addInitScript(language => localStorage.setItem('myrehab_lang', language), locale);
  await mockRehabApi(page, { job: reviewJob() });
  await page.goto(`/dashboard/composer?job_id=${PLAN_JOB}${hash}`);
  await expect(page.locator('[data-plan-tabs]')).toBeVisible();
}
const tab = async (page: Page, id: string) => {
  await page.locator(`[role="tab"][data-plan-nav="${id}"]`).click();
  await expect(page.locator(`[role="tab"][data-plan-nav="${id}"]`)).toHaveAttribute('aria-selected', 'true');
};

for (const locale of LOCALES) {
  test(`five tabs hold their sections, disclosures open in place, notes are marked at their place in ${locale}`, async ({ page }) => {
    await open(page, locale);
    const copy = PLAN_WORKSTATION_COPY[locale];
    const words = corpus(locale);
    await expect(page.locator('[role="tab"][data-plan-nav]')).toHaveText([copy.tabs.overview, copy.tabs.rehab, copy.tabs.safety, copy.tabs.meds, copy.tabs.review]);
    /* Overview: goals; the case's own words behind a collapsed section that opens in place. */
    await expect(page.locator('#goals')).toContainText('Return to independent dressing');
    const context = page.locator('[data-section-toggle="context"]');
    await expect(context).toHaveAttribute('aria-expanded', 'false');
    await context.click();
    await expect(page.locator('[data-section-body="context"]')).toContainText('Recorded fracture context');
    /* The programme-length note: a mark on the head's duration, its words in its body. */
    const mark = page.locator('[data-plan-duration] [data-plan-field-marker="note"]');
    await expect(mark).toHaveCount(1);
    await mark.locator('[data-field-note-toggle]').click();
    await expect(mark.locator('[data-field-note-body]')).toContainText(words['finding.TIMELINE_AWAITING_DOCTOR']);
    /* Medicines & nutrition. */
    await tab(page, 'meds');
    await expect(page.locator('#interactions')).toContainText('Amlodipine + exertion');
    /* Evidence & review: the one decision; the record note is a line of the collapsed notes. */
    await tab(page, 'review');
    await expect(page.locator('[data-review-task]')).toHaveCount(1);
    await expect(page.locator('[data-review-task="timeline:programme"]')).toHaveCount(0);
    await expect(page.locator('details[data-review-notes]')).toContainText(words['finding.UNDISCLOSED_EMPTY_SECTIONS']);
    const history = page.locator('[data-section-toggle="history"]');
    await expect(history).toHaveAttribute('aria-expanded', 'false');
    await history.click();
    await expect(history).toHaveAttribute('aria-expanded', 'true');
  });
}

test('a review task opens the tab that holds its row and focuses it', async ({ page }) => {
  await open(page, 'en');
  await tab(page, 'review');
  await page.locator('[data-review-task] [data-review-task-show="drug_interactions.0"]').click();
  await expect(page.locator('[role="tab"][data-plan-nav="meds"]')).toHaveAttribute('aria-selected', 'true');
  await expect(page.locator('#plan-item-drug_interactions-0')).toBeFocused();
});

test('a collapsed section opens from the keyboard', async ({ page }) => {
  await open(page, 'en');
  const toggle = page.locator('[data-section-toggle="context"]');
  await toggle.focus();
  await page.keyboard.press('Enter');
  await expect(page.locator('[data-section-body="context"]')).toContainText('Recorded fracture context');
});

test('the existing evidence deep link opens Evidence & review', async ({ page }) => {
  await open(page, 'en', '#evidence');
  await expect(page.locator('[role="tab"][data-plan-nav="review"]')).toHaveAttribute('aria-selected', 'true');
  await expect(page.locator('[data-plan-review-queue]')).toBeVisible();
});

test('every tab states zero lost plan fields', async ({ page }) => {
  await open(page, 'en');
  const root = page.getByTestId('plan-workspace');
  for (const id of ['overview', 'rehab', 'safety', 'meds', 'review']) {
    await tab(page, id);
    await expect(root).toHaveAttribute('data-plan-measured-tab', id);
    await expect.poll(async () => JSON.parse((await root.getAttribute('data-plan-condition')) ?? '{"lost":["unmeasured"]}').lost, { message: id }).toEqual([]);
  }
});

test('the tabs, tools and the review tab pass accessibility checks', async ({ page }) => {
  await open(page, 'en');
  await tab(page, 'review');
  const result = await new AxeBuilder({ page })
    .include('[data-plan-tabs]')
    .include('[data-plan-tools]')
    .include('#plan-tab-panel')
    .analyze();
  expect(result.violations).toEqual([]);
});
