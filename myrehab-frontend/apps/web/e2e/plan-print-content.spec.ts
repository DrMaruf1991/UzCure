/** Actual PDF text proof. Uses the available Python/PyMuPDF document runtime;
 * override UZCURE_PDF_PYTHON if that interpreter is not named python. */
import { expect, test } from '@playwright/test';
import { execFileSync } from 'node:child_process';
import { mockRehabApi, planJob, PLAN_JOB, SESSION } from './fixtures/rehab-generation';
import { workstationResult } from './fixtures/generated-plan-workstation';
import { syntheticPlanReview } from './fixtures/review-contract';
import disclosureJob from '../contracts/plan-review/1.2.0/fixtures/jobs/process_state_disclosure_unconfirmed.json';
import sourceJob from '../contracts/plan-review/1.2.0/fixtures/jobs/process_state_source_preparation_unreviewed.json';
import type { ReviewDecisionItem } from '../src/lib/plan-review-contract';

type Dict = Record<string, unknown>;
const sentinels = ['PrintDisclosureSentinel', 'PrintSourceSentinel', 'PrintEntrySentinel', 'PrintProgressionSentinel', 'PrintRegressionSentinel', 'PrintMedicineNoteSentinel', 'PrintUncertaintySentinel', 'PrintExerciseOneSentinel', 'PrintExerciseTwoSentinel'];

test('PDF preserves clinical disclosures, closed criteria and filtered exercises without changing screen state', async ({ page }, testInfo) => {
  test.setTimeout(60_000);
  const result = workstationResult('partial-media');
  const phase = (result.phases as Dict[])[0];
  Object.assign(phase, { entry_criteria: sentinels[2], progression_criteria: sentinels[3], regression_criteria: sentinels[4] });
  const exercises = phase.exercises as Dict[];
  exercises[0].instructions = sentinels[7]; exercises[1].instructions = sentinels[8];
  (result.medication_schedule as Dict[])[0].notes = sentinels[5];
  result.uncertainty = [sentinels[6]];
  const meta = result.__meta as Dict;
  meta.artifact = { ...(meta.artifact as Dict), disclosure_provenance: [{ text: sentinels[0], claim_path: 'plan_metadata.disclosures.0', verification: 'server_source_sentence' }] };
  (result.plan_metadata as Dict).disclosures = [sentinels[0]];
  meta.safety = { ...(meta.safety as Dict), source_preparation_notices: [{ code: 'SOURCE_PREPARATION_REDACTION', detail: sentinels[1], detail_language: 'en' }] };
  const review = syntheticPlanReview(result, { scenario: 'partial-media' });
  /* plan-review/1.2.0: a disclosure and a source-preparation notice are read-only notes, printed with the plan. */
  review.notes = [disclosureJob.review.notes.find(item => item.kind === 'disclosure'), sourceJob.review.notes.find(item => item.kind === 'source_preparation')].map(item => structuredClone(item)) as ReviewDecisionItem[];
  review.decision_queue = [];
  review.readiness = { approvable: false, ready_for_decision: false, revision: 0, blockers: [
    { reason: 'DISCLOSURE_UNCONFIRMED', details: { paths: ['plan_metadata.disclosures.0'] }, resolution: 'review_record' },
    { reason: 'SOURCE_PREPARATION_UNREVIEWED', details: { codes: ['SOURCE_PREPARATION_REDACTION'] }, resolution: 'review_record' },
  ] };
  review.counts = { ...review.counts, total: 2, blocking: 2, by_kind: { ...review.counts.by_kind, disclosure: 1, source_preparation: 1 }, by_severity: { critical: 0, attention: 0, none: 2 } };
  const job = planJob({ result, review });
  const mutations: string[] = [];
  await page.addInitScript(() => localStorage.setItem('myrehab_lang', 'en'));
  await mockRehabApi(page, { job });
  await page.route('**/auth/me', route => route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ id: SESSION.user_id, role: 'doctor', full_name: 'Synthetic reviewer' }) }));
  await page.route('**/plans/jobs**', route => {
    if (route.request().method() === 'GET') return route.fallback();
    mutations.push(route.request().url());
    return route.fulfill({ status: 500, contentType: 'application/json', body: '{"code":"UNEXPECTED_TEST_MUTATION"}' });
  });
  await page.goto(`${process.env.NEXT_PUBLIC_BASE_PATH ?? ''}/dashboard/composer?job_id=${PLAN_JOB}`);
  await expect(page.getByTestId('plan-workspace')).toBeVisible();
  await page.locator('[data-exercise-filter] [data-choice-option="attention"]').click();
  await expect(page.locator('[data-exercise-row][hidden]')).toHaveCount(exercises.length);
  await page.locator('[data-phase-criteria], [data-plan-review-disclosure], [data-plan-uncertainty], [data-exercise-evidence], [data-finding-detail], [data-medication-note]').evaluateAll(nodes => nodes.forEach(node => { (node as HTMLDetailsElement).open = false; }));
  const stateOfScreen = () => page.getByTestId('plan-workspace').evaluate(root => ({
    details: [...root.querySelectorAll<HTMLDetailsElement>('[data-phase-criteria], [data-plan-review-disclosure], [data-plan-uncertainty], [data-exercise-evidence], [data-finding-detail], [data-medication-note]')].map(node => node.open),
    sections: [...root.querySelectorAll('[data-section-toggle]')].map(node => [node.getAttribute('aria-controls'), node.getAttribute('aria-expanded')]),
    hiddenRows: [...root.querySelectorAll('[data-exercise-row]')].map(node => node.hasAttribute('hidden')),
  }));
  const before = await stateOfScreen();
  const body = await page.getByTestId('plan-workspace').textContent();
  // e1498120: an exercise's guidance mounts only when its row is opened (or the plan prints), so the
  // two instruction sentinels are proven by the PDF below, not by the closed screen.
  const rowGuidance = [sentinels[7], sentinels[8]];
  for (const sentinel of sentinels.filter(value => !rowGuidance.includes(value))) expect(body, 'fixture must supply every sentinel to the actual rendered plan').toContain(sentinel);
  for (const sentinel of rowGuidance) expect(body, 'a closed row mounts no guidance on screen').not.toContain(sentinel);

  await page.emulateMedia({ media: 'print' });
  const printState = await page.getByTestId('plan-workspace').evaluate(root => ({
    // Diagnostic only (attached): be877815 retired the review disclosure wrapper; a missing node is recorded as null.
    reviewDisplay: (() => { const node = root.querySelector('[data-plan-review-disclosure]'); return node ? getComputedStyle(node).display : null; })(),
    details: [...root.querySelectorAll<HTMLDetailsElement>('[data-phase-criteria], [data-plan-review-disclosure], [data-plan-uncertainty], [data-exercise-evidence], [data-finding-detail], [data-medication-note]')].map(node => ({ open: node.open, contentVisibility: getComputedStyle(node, '::details-content').contentVisibility })),
    exerciseDisplays: [...root.querySelectorAll('[data-exercise-row]')].map(node => getComputedStyle(node).display),
  }));
  await testInfo.attach('print-state', { body: JSON.stringify(printState, null, 2), contentType: 'application/json' });
  const pdf = testInfo.outputPath('clinical-content.pdf');
  await page.pdf({ path: pdf, format: 'A4', printBackground: true });
  await testInfo.attach('clinical-pdf', { path: pdf, contentType: 'application/pdf' });
  const pdfText = execFileSync(process.env.UZCURE_PDF_PYTHON ?? 'python', ['-X', 'utf8', '-c', 'import sys,pymupdf; d=pymupdf.open(sys.argv[1]); print("\\n".join(p.get_text() for p in d))', pdf], { encoding: 'utf8' });
  await testInfo.attach('pdf-text', { body: pdfText, contentType: 'text/plain' });
  const missing = sentinels.filter(value => !pdfText.replace(/\s+/g, '').includes(value));
  expect.soft(missing, 'actual PDF must contain every supplied clinical sentinel').toEqual([]);
  await page.emulateMedia({ media: 'screen' });
  expect.soft(await stateOfScreen(), 'printing must preserve collapsed sections, native details and attention filter').toEqual(before);
  expect(mutations).toEqual([]);
});
