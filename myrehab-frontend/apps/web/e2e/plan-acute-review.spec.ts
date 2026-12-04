import { expect, test, type Page } from '@playwright/test';
import acuteOpen from '../contracts/plan-review/1.2.0/fixtures/jobs/acute_review_open.json';
import acuteDecided from '../contracts/plan-review/1.2.0/fixtures/jobs/acute_review_decided.json';
import approvable from '../contracts/plan-review/1.2.0/fixtures/jobs/approvable.json';
import disclosureOpen from '../contracts/plan-review/1.2.0/fixtures/jobs/process_state_disclosure_unconfirmed.json';
import { readPlanReview, type PlanReview } from '../src/lib/plan-review-contract';
import { PLAN_REVIEW_QUEUE_COPY } from '../src/lib/plan-review-queue-copy';
import { mockRehabApi, PLAN_JOB, SESSION } from './fixtures/rehab-generation';

type Dict = Record<string, unknown>;
type Job = Dict & { job_id: string; patient_id: number | null; edit_count: number; result: Dict; review: PlanReview | null };
const locales = ['en', 'ru', 'uz', 'uz-Cyrl'] as const;
const note = 'Synthetic clinician assessment for this UI fixture.';
const sentence = 'The current anticoagulant dose is not stated in the case.';
const cloneJob = (value: unknown): Job => ({ ...structuredClone(value as Job), job_id: PLAN_JOB, patient_id: 42 });
const metaOf = (job: Job) => job.result.__meta as Dict;
const artifactOf = (job: Job) => (metaOf(job).artifact ??= {}) as Dict;
function clinicalContext(job: Job, state = 'ACUTE_ACTIVATION_REVIEW') {
  artifactOf(job).safety_review = {
    ...(artifactOf(job).safety_review as Dict), state,
    reason: state === 'NORMAL' ? '' : 'Chest pain at rest this morning, not yet evaluated.',
    concerns: state === 'NORMAL' ? [] : [{
      rule_id: 'RULE_1', state: 'UNCERTAIN', currency: state === 'ACUTE_ACTIVATION_REVIEW' ? 'CURRENT_UNRESOLVED' : 'UNCLEAR',
      concern: 'Chest pain at rest today', supporting_evidence: [{ source_id: 'case_history', source_quote: 'chest pain at rest this morning' }],
      required_action: 'Assess this concern before exercise.', reassessment_criteria: ['Document the reassessment.'],
      missing_information: ['Vital signs are not recorded.', 'No ECG has been done.'],
    }], blocking_missing_facts: [], contradictions: [],
  };
  return job;
}

/** Offline transport fixture: pinned server tasks are authority. An accepted
 * POST alone never creates a recorded decision; a separately released GET does.
 * These tests do not certify the deployed clinical decision or backend behavior. */
async function servePlan(page: Page, language: string, initial: Job, afterSave?: Job) {
  let current = initial, readbacks = 0;
  const writes: Array<{ path: string; body: Dict }> = [];
  let releaseReadback: () => void = () => {};
  const barrier = new Promise<void>(resolve => { releaseReadback = resolve; });
  if (initial.review) expect(readPlanReview(initial).available).toBe(true);
  if (afterSave?.review) expect(readPlanReview(afterSave).available).toBe(true);
  await page.addInitScript(lang => localStorage.setItem('myrehab_lang', lang), language);
  await mockRehabApi(page, { job: initial });
  await page.route('**/auth/me', route => route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ id: SESSION.user_id, role: 'doctor', full_name: 'Synthetic reviewer' }) }));
  await page.route('**/plans/jobs**', async route => {
    const request = route.request(), path = new URL(request.url()).pathname;
    if (request.method() === 'GET' && path.endsWith(`/plans/jobs/${PLAN_JOB}`)) {
      if (writes.length && afterSave) { readbacks++; await barrier; current = afterSave; }
      return route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify(current) });
    }
    if (request.method() !== 'GET') {
      writes.push({ path, body: request.postDataJSON() as Dict });
      if (path.endsWith('/edit') && afterSave) return route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ job_id: PLAN_JOB, status: 'succeeded', edit_count: afterSave.edit_count }) });
      return route.fulfill({ status: 500, contentType: 'application/json', body: '{"code":"UNEXPECTED_TEST_MUTATION"}' });
    }
    return route.fallback();
  });
  await page.goto(`${process.env.NEXT_PUBLIC_BASE_PATH ?? ''}/dashboard/composer?job_id=${PLAN_JOB}`);
  await expect(page.locator('#plan-safety-bar')).toBeVisible();
  return { writes, readbacks: () => readbacks, releaseReadback, replace: (value: Job) => { current = value; } };
}
/* The safety bar (<details id="plan-safety-bar">) holds the review records since
 * e1498120 (2026-10-11); it opens from its own summary. */
async function openReview(page: Page) {
  const bar = page.locator('#plan-safety-bar');
  if (await bar.getAttribute('open') === null) await bar.locator('[data-plan-safety-toggle]').click();
}
/** The attention the bar states is the server's own count (plan-safety-bar.tsx
 * total={review.counts.total}; UI-R1: counts are review.counts, nothing re-derived). */
const attentionOf = (review: PlanReview | null) => review ? review.counts.total : 0;

for (const language of locales) {
  test(`acute decision follows server readback and preserves concern ${language}`, async ({ page }) => {
    const initial = clinicalContext(cloneJob(acuteOpen)), saved = cloneJob(acuteDecided);
    const savedRecord = { ...(metaOf(saved).acute_review as Dict), note };
    saved.result = structuredClone(initial.result); metaOf(saved).acute_review = savedRecord;
    const fixture = await servePlan(page, language, initial, saved);
    const copy = PLAN_REVIEW_QUEUE_COPY[language];
    /* UI-R1 (e1f77240, plan-review-tasks.tsx): the acute task is drawn by its one
     * review-task record; the record's head carries the kind label and the
     * decision line, and the signed safety record is its bare body. */
    const record = page.locator('[data-review-task-kind="acute_review"]');
    const warning = record.locator('[data-safety-review="ACUTE_ACTIVATION_REVIEW"]'), approve = page.locator('[data-bar-action="approve"]');
    await expect(warning).not.toBeVisible();
    await expect(page.locator('[data-plan-attention-count]')).toHaveAttribute('data-plan-attention-count', String(attentionOf(initial.review)));
    await expect(page.locator('#phases')).toBeVisible(); await expect(approve).toBeDisabled();
    await openReview(page);
    await expect(record).toContainText(copy.kinds.acute_review);
    await expect(record.locator('[data-review-task-decision]')).toHaveText(copy.noDecision);
    await expect(warning).toContainText('chest pain at rest this morning');
    await expect(warning).toContainText('Assess this concern before exercise.');
    await expect(warning.getByText('No ECG has been done.', { exact: true })).toHaveCount(1);
    await expect(warning).toHaveAttribute('data-acute-decided', 'false');
    const permit = page.locator('[data-acute-permit]');
    await expect(permit).toBeDisabled(); await page.locator('[data-acute-note]').fill('   '); await expect(permit).toBeDisabled();
    await page.locator('[data-acute-note]').fill(note); await permit.click();
    await expect.poll(() => fixture.writes.length).toBe(1);
    expect(fixture.writes[0].path).toBe(`/api/plans/jobs/${PLAN_JOB}/edit`);
    expect(fixture.writes[0].body.expected_edit_count).toBe(initial.edit_count);
    expect((fixture.writes[0].body.edited_result as Dict).plan_metadata).toMatchObject({ acute_review_decision: { decision: 'ACTIVATION_PERMITTED', note } });
    await expect.poll(fixture.readbacks).toBeGreaterThan(0);
    await expect(approve).toHaveCount(0); await expect(page.locator('[data-acute-decision]')).toHaveCount(0);
    fixture.releaseReadback();
    await expect(warning).toHaveAttribute('data-acute-decided', 'true'); await openReview(page);
    await expect(record.locator('[data-review-task-decision]')).toHaveText(copy.decisions.ACTIVATION_PERMITTED);
    await expect(warning.locator('[data-acute-decision]')).toContainText(note);
    await expect(warning).toContainText('chest pain at rest this morning');
    // The independent finding still requires an approval-request answer. The
    // server permits opening that request; counts do not replace readiness.
    await expect(page.locator('[data-plan-attention-count]')).toHaveAttribute('data-plan-attention-count', String(attentionOf(saved.review)));
    await expect(page.locator('[data-approval-request-pending]')).toHaveCount(1);
    await expect(approve).toBeEnabled(); expect(fixture.writes).toHaveLength(1);
  });
}

test('normal and doctor-attention records do not invent an acute decision task', async ({ page }) => {
  const fixture = await servePlan(page, 'en', clinicalContext(cloneJob(approvable), 'NORMAL'));
  await expect(page.locator('[data-safety-review]')).toHaveCount(0);
  fixture.replace(clinicalContext(cloneJob(approvable), 'DOCTOR_ATTENTION'));
  await page.reload(); await openReview(page);
  await expect(page.locator('[data-safety-review="DOCTOR_ATTENTION"]')).toContainText('Chest pain at rest today');
  await expect(page.locator('[data-acute-decision-form]')).toHaveCount(0); expect(fixture.writes).toEqual([]);
});

test('legacy acute prose stays readable without granting absent review actions', async ({ page }) => {
  const initial = clinicalContext(cloneJob(acuteOpen)); initial.review = null;
  const fixture = await servePlan(page, 'en', initial); await openReview(page);
  await expect(page.locator('[data-safety-review]')).toContainText('chest pain at rest this morning');
  await expect(page.locator('[data-acute-decision-form]')).toHaveCount(0);
  await expect(page.locator('[data-bar-action="approve"]')).toHaveCount(0); expect(fixture.writes).toEqual([]);
});

for (const language of locales) {
  test(`disclosure is read as the server's editable note and stays visible once confirmed ${language}`, async ({ page }) => {
    /* plan-review/1.2.0 (e1f77240, UI-R9; engine review_queue.py "Server-stated
     * disclosures: editable sentences, confirmed by approving"): the disclosure
     * is an editable_field note with allowed_actions ["edit"], never a decision,
     * and the pinned fixture states readiness.approvable. The client confirm
     * control ([data-disclosure-confirm-submit] writing
     * plan_metadata.disclosures_confirmed, offered until 1.1.0) is drawn only
     * when the server supplies a decision allowing "confirm", which 1.2.0 never does. */
    const initial = cloneJob(disclosureOpen);
    (initial.result.plan_metadata as Dict).disclosures = [sentence];
    (artifactOf(initial).disclosure_provenance as Dict[]).push({ text: 'Already verified sentence.', verification: 'verified' });
    const confirmed = structuredClone(initial); confirmed.edit_count = 1;
    metaOf(confirmed).disclosure_confirmation = { state: 'CONFIRMED', revision: 1, at: '2026-10-06T00:00:00+00:00', claim_paths: ['plan_metadata.disclosures.0'] };
    const review = confirmed.review!; review.revision = review.readiness.revision = 1;
    for (const task of review.notes) {
      task.revision = 1;
      if (task.kind === 'disclosure') task.current_decision = { state: 'CONFIRMED', revision: 1, at: '2026-10-06T00:00:00+00:00' };
    }
    const fixture = await servePlan(page, language, initial); await openReview(page);
    const box = page.locator('[data-disclosure-confirm]'), approve = page.locator('[data-bar-action="approve"]');
    await expect(box).toContainText(PLAN_REVIEW_QUEUE_COPY[language].kinds.disclosure);
    await expect(box).toContainText(sentence); await expect(box).not.toContainText('Already verified sentence.');
    await expect(box.locator('[data-safety-task-status]')).toHaveAttribute('data-safety-task-status', 'informational');
    await expect(page.locator('[data-disclosure-confirm-submit]')).toHaveCount(0);
    await expect(page.locator('[data-review-task-kind="disclosure"]')).toHaveCount(0);
    await expect(page.locator('[data-plan-attention-count]')).toHaveAttribute('data-plan-attention-count', String(attentionOf(initial.review)));
    await expect(page.locator('[data-approval-request-pending]')).toHaveCount(0);
    await expect(approve).toBeEnabled(); expect(fixture.writes).toEqual([]);
    // The server's own confirmation record never drops the sentence from the screen.
    fixture.replace(confirmed); await page.reload(); await openReview(page);
    await expect(box).toContainText(sentence); await expect(box).not.toContainText('Already verified sentence.');
    await expect(page.locator('[data-disclosure-confirm-submit]')).toHaveCount(0);
    await expect(approve).toBeEnabled(); expect(fixture.writes).toEqual([]);
  });
}

for (const language of locales) for (const action of ['approve', 'reject'] as const) {
  test(`the decision bar's ${action} submits its form and reads the server's answer ${language}`, async ({ page }) => {
    /* ONE APPROVE ACTION (doctor-plan-review-gate.tsx act(); owner order
     * 2026-10-11, e1498120): the server needs no approval note
     * (ApproveRequestDTO.note optional), so the screen asks for none. A rejection
     * states its reason (decisionRefusal), so reject fills one. Both are confirmed
     * in the decision dialog. The bar's actions are the forms' own submits
     * (form="plan-…-form"); the server's answer is read in #plan-review-message
     * beside the decision. */
    const fixture = await servePlan(page, language, cloneJob(approvable));
    const bar = page.locator(`[data-bar-action="${action}"]`), message = page.locator('#plan-review-message');
    const control = page.locator(action === 'approve' ? '#approval-note' : '#rejection-reason');
    const confirm = page.locator('[data-dialog-confirm]');
    if (action === 'reject') await control.fill('Synthetic rejection reason.');
    await expect(bar).toBeEnabled(); await bar.click(); await confirm.click();
    await expect.poll(() => fixture.writes.length).toBe(1);
    expect(fixture.writes[0].path).toBe(`/api/plans/jobs/${PLAN_JOB}/${action === 'approve' ? 'approve-activate' : 'reject'}`);
    if (action === 'approve') {
      expect(fixture.writes[0].body).toMatchObject({ expected_edit_count: 0, expected_patient_id: 42, critical_safety_acknowledged: false });
      expect(fixture.writes[0].body).not.toHaveProperty('note');
    } else expect(fixture.writes[0].body).toEqual({ reason: 'Synthetic rejection reason.' });
    // The refused answer (fixture: 500 UNEXPECTED_TEST_MUTATION) is read where
    // the decision is taken; no local decision is created and the action is offered again.
    await expect(message).toBeVisible(); await expect(message).toBeInViewport(); await expect(message).toHaveAttribute('role', 'alert');
    await expect(control).toBeVisible(); await expect(bar).toBeEnabled();
    await page.locator('#plan-band-title').click(); await bar.click(); await confirm.click();
    await expect.poll(() => fixture.writes.length).toBe(2);
    await expect(message).toBeVisible(); await expect(message).toBeInViewport();
  });
}
