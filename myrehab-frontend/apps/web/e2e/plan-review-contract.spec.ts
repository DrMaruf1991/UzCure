/** Pinned server-contract acceptance through the real composer route, on the
 * five-tab plan screen (owner reference FINAL_v2, web r9) and plan-review/1.2.0.
 * Every pinned job fixture (33 or more, as the contract ships them) × four
 * interface languages. All API writes are refused and recorded; no provider or
 * media is contacted. These fixtures prove the frontend projection of the
 * contract, not deployed backend equivalence.
 *
 * What the 1.2.0 screen states, and this asserts:
 *   - the Evidence & review tab draws `review.decision_queue` exactly, in the
 *     server's order, each task once with its kind, severity and blocking;
 *     a `review.notes` item is never drawn as a task;
 *   - the decision count is said once, in Doctor attention (no head link, no
 *     tab badge);
 *   - the approve action is enabled exactly when the server says
 *     `ready_for_decision`; a server blocker no task carries is named on it;
 *   - every exercise the review names has its row on the Rehabilitation tab;
 *     no demonstration is fetched by reading.
 */
import { readFileSync, readdirSync } from 'node:fs';
import { resolve } from 'node:path';
import { expect, test, type Page } from '@playwright/test';
import { readPlanReview, type PlanReview } from '../src/lib/plan-review-contract';
import { PLAN_REVIEW_QUEUE_COPY } from '../src/lib/plan-review-queue-copy';
import { planRefusalReasonText } from '../src/lib/plan-refusal-copy';
import { mockRehabApi, PLAN_JOB, SESSION } from './fixtures/rehab-generation';
import { WORKSTATION_LOCALES } from './fixtures/generated-plan-workstation';

type Dict = Record<string, unknown>;
type FixtureJob = Dict & { status: string; edit_count: number; review: PlanReview; result: Dict | null };
const fixtureDirectory = resolve(process.cwd(), 'contracts/plan-review/1.2.0/fixtures/jobs');
const fixtureNames = readdirSync(fixtureDirectory).filter(name => name.endsWith('.json')).sort();
/* The contract ships 33 job fixtures (plan-review/1.2.0 SNAPSHOT); a smaller set
   is an incomplete pin, a larger one is the engine adding scenarios. */
if (fixtureNames.length < 33) throw new Error(`Review acceptance requires the pinned set of at least 33 job fixtures (found ${fixtureNames.length}).`);

async function openContractFixture(page: Page, name: string, locale: typeof WORKSTATION_LOCALES[number], refusalBlocker = false) {
  const fixture = JSON.parse(readFileSync(resolve(fixtureDirectory, name), 'utf8')) as FixtureJob;
  if (refusalBlocker) {
    const refusal = JSON.parse(readFileSync(resolve(fixtureDirectory, '../refusals/FINDING_DISPOSITION_INVALIDATED.json'), 'utf8'));
    fixture.review.readiness.blockers = [{ reason: refusal.reason, details: refusal.details, resolution: 'approval_request' }];
    fixture.review.readiness.approvable = false;
    fixture.review.readiness.ready_for_decision = false;
  }
  // Only the route identifier changes: result, patient binding, lifecycle,
  // review, timing and all revisions remain exactly as supplied by the fixture.
  const job = { ...structuredClone(fixture), job_id: PLAN_JOB };
  expect(readPlanReview(job).available, `${name} must validate at its original edit_count`).toBe(true);
  const mutations: Array<{ method: string; path: string }> = [];
  const mediaRequests: string[] = [];
  const runtimeErrors: string[] = [];
  page.on('pageerror', error => {
    runtimeErrors.push(error.message);
    console.error(`[review fixture ${name}/${locale}] ${error.stack ?? error.message}`);
  });
  await page.addInitScript(language => localStorage.setItem('myrehab_lang', language), locale);
  await page.emulateMedia({ reducedMotion: 'reduce' });
  await mockRehabApi(page, { job, jobs: [job] });
  await page.route('**/auth/me', route => route.fulfill({
    status: 200, contentType: 'application/json',
    body: JSON.stringify({ id: SESSION.user_id, role: 'doctor', full_name: 'Synthetic contract reviewer' }),
  }));
  await page.route('**/api/**', async route => {
    const request = route.request();
    if (request.method() === 'GET') return route.fallback();
    mutations.push({ method: request.method(), path: new URL(request.url()).pathname });
    return route.fulfill({ status: 500, contentType: 'application/json', body: JSON.stringify({ code: 'UNEXPECTED_TEST_MUTATION' }) });
  });
  await page.route('https://media.invalid/**', route => {
    mediaRequests.push(route.request().url());
    return route.abort();
  });
  await page.goto(`${process.env.NEXT_PUBLIC_BASE_PATH ?? ''}/dashboard/composer?job_id=${PLAN_JOB}`);
  return { job, mutations, mediaRequests, runtimeErrors };
}

const NO_RESULT = {
  en: 'The plan result is unavailable, so approval is withheld.',
  ru: 'Результат плана недоступен, поэтому утверждение заблокировано.',
  uz: 'Reja natijasi mavjud emas, shuning uchun tasdiqlash toʻxtatildi.',
  'uz-Cyrl': 'Режа натижаси мавжуд эмас, шунинг учун тасдиқлаш тўхтатилди.',
};

/* f2d8d5d1 (FINAL_v2): the tabs are gone. The server's decisions live in the one safety bar
   (data-plan-safety-bar, a <details>); the prescription is reached from the section navigation. */
async function openTab(page: Page, tab: 'review' | 'rehab') {
  if (tab === 'review') {
    const bar = page.locator('[data-plan-safety-bar]');
    if (await bar.getAttribute('open') === null) await bar.locator('[data-plan-safety-toggle]').click();
    await expect(bar).toHaveAttribute('open', '');
    return;
  }
  const link = page.locator('[data-plan-navigation] [data-plan-nav="phases"]');
  await link.click();
  await expect(page.locator('#phases')).toBeVisible();
}

for (const name of fixtureNames) {
  for (const locale of WORKSTATION_LOCALES) {
    test(`pinned review ${name.replace('.json', '')} ${locale}`, async ({ page }, testInfo) => {
      const fixture = await openContractFixture(page, name, locale);
      const { job } = fixture;
      const review = job.review;
      const queue = page.locator('[data-plan-review-queue]');
      const approve = page.locator('[data-bar-action="approve"]');

      if (job.status === 'running') {
        // A retained result on a running job is not a finished plan to review.
        await expect(page.locator('[data-screen="progress"]')).toBeVisible();
        await expect(queue).toHaveCount(0);
        await expect(approve).toHaveCount(0);
      } else if (!job.result) {
        await expect(page.getByRole('alert').filter({ hasText: NO_RESULT[locale] })).toBeVisible();
        await expect(queue).toHaveCount(0);
        await expect(approve).toHaveCount(0);
      } else if (((job.result.__meta as Dict | undefined)?.presentation as Dict | undefined)?.not_ready) {
        /* LANG-2: a non-English view that is not ready has no plan body; the
           screen states it, substitutes no other language, and approval stays
           closed. Its plan's languages stay selectable from it, none pressed,
           each its own GET that withholds a body that is not ready; English is
           offered only for an English plan (OWNER-REQUIREMENTS 1: a ru/uz/uz-Cyrl
           plan is never served in English, not on an explicit request). */
        const notReady = ((job.result.__meta as Dict).presentation as Dict).not_ready as Dict;
        const workspace = page.getByTestId('plan-workspace');
        await expect(workspace.locator(`[data-plan-not-ready="${String(notReady.language)}"]`)).toBeVisible();
        await expect(workspace.locator('[role="tab"]')).toHaveCount(0);
        const requested = String(((job.result.__meta as Dict).presentation as Dict).requested_language);
        await expect(workspace.locator('[data-presentation-language]')).toHaveCount(requested === 'en' ? 4 : 3);
        if (requested !== 'en') await expect(workspace.locator('[data-presentation-language="en"]')).toHaveCount(0);
        await expect(workspace.locator('[data-presentation-language][aria-pressed="true"]')).toHaveCount(0);
        await expect(workspace.locator('[data-exercise-row], [data-plan-reading-group="overview"], [data-plan-reading-group="rehab"]')).toHaveCount(0);
        await expect(approve).toBeDisabled();
        await expect(workspace).toHaveAttribute('data-plan-lost', '0');
      } else {
        const workspace = page.getByTestId('plan-workspace');
        await expect(page.locator('[data-screen="plan"]')).toBeVisible();
        const copy = PLAN_REVIEW_QUEUE_COPY[locale];

        /* THE DECISION COUNT, ONCE: Doctor attention on the Overview. */
        await expect(page.locator('[data-plan-attention-count]')).toHaveAttribute('data-plan-attention-count', String(review.counts.total));
        await expect(page.locator('[data-plan-review-count], [data-plan-tab-count]')).toHaveCount(0);

        /* THE REVIEW TAB: the server's decisions, in its order, each once. */
        await openTab(page, 'review');
        await expect(queue).toBeVisible();
        await expect(queue).toHaveAttribute('data-review-revision', String(job.edit_count));
        await expect(queue).toHaveAttribute('data-review-decisions', String(review.decision_queue.length));
        // The heading is the server's gate: safety_decision when any item holds it, else the first item's (Astra F-2).
        const headGate = review.decision_queue.some((task) => task.gate === 'safety_decision') ? 'safety_decision' : (review.decision_queue[0]?.gate ?? 'safety_decision');
        await expect(queue.getByRole('heading', { level: 2 }).first()).toHaveText(copy.gates[headGate]);
        const tasks = queue.locator('[data-review-task]');
        await expect(tasks).toHaveCount(review.decision_queue.length);
        expect(await tasks.evaluateAll(nodes => nodes.map(node => ({
          id: node.getAttribute('data-review-task'), kind: node.getAttribute('data-review-task-kind'),
          severity: node.getAttribute('data-review-task-severity'), blocks: node.getAttribute('data-review-task-blocks'),
        })))).toEqual(review.decision_queue.map(task => ({ id: task.id, kind: task.kind, severity: task.severity, blocks: String(task.blocks_approval) })));
        for (const [index, task] of review.decision_queue.entries()) {
          const row = tasks.nth(index);
          await expect(row.getByRole('heading', { level: 3 })).toContainText(copy.kinds[task.kind]);
          // Only a safety decision states severity and blocking; an editable field is its title (Astra F-2, 427f1a65).
          if (task.gate === 'safety_decision') {
            await expect(row.locator('[data-review-task-severity-label]')).toHaveText(copy.severity[task.severity]);
            await expect(row.locator('[data-review-task-blocks-label]')).toHaveText(task.blocks_approval ? copy.blocks : copy.doesNotBlock);
          } else await expect(row.locator('[data-review-task-severity-label]')).toHaveCount(0);
        }
        if (!review.decision_queue.length) await expect(queue.locator('[data-review-nothing]')).toHaveText(copy.nothingToDecide);
        /* A note is read, never decided: no note is a task row; the records are one collapsed line at most. */
        for (const note of review.notes) await expect(queue.locator(`[data-review-task="${note.id}"]`)).toHaveCount(0);
        const noteLines = await queue.locator('details[data-review-notes]').count();
        expect(noteLines).toBeLessThanOrEqual(1);
        if (review.notes.some((note) => note.gate === 'record')) expect(noteLines).toBe(1);
        // The statement was measured with the decisions in view (the bar's 'attention' reading group).
        await expect(workspace).toHaveAttribute('data-plan-measured-tab', /(^| )attention( |$)/);
        await expect(workspace).toHaveAttribute('data-review-lost', '0');

        if (name === 'acute_review_invalidated.json') {
          const invalidated = tasks.filter({ has: page.locator('[data-review-task-invalidated]') });
          await expect(invalidated).toHaveCount(1);
          await expect(invalidated).toHaveAttribute('data-review-task', 'acute_review:safety_review');
          await expect(invalidated.locator('[data-review-task-invalidated]')).toHaveText(copy.invalidated);
          await expect(invalidated.locator('[data-review-task-decision]')).toHaveText(copy.noDecision);
          // Removing only the notice must expose its exact projected path.
          const notice = invalidated.locator('[data-review-task-invalidated]');
          await notice.evaluate(node => { node.textContent = ''; });
          await expect.poll(async () => JSON.parse(await workspace.getAttribute('data-review-condition') ?? '{}').lost).toEqual([
            { path: 'review.decision_queue.0.details.invalidated', task_id: 'acute_review:safety_review' },
          ]);
          await notice.evaluate((node, text) => { node.textContent = text; }, copy.invalidated);
          await expect(workspace).toHaveAttribute('data-review-lost', '0');
        }

        /* THE DECISION: enabled exactly when the server says so. */
        if (job.status === 'succeeded') {
          await expect(approve).toHaveCount(1);
          if (review.readiness.ready_for_decision) await expect(approve).toBeEnabled();
          else await expect(approve).toBeDisabled();
          // Every server gate describes Approve, a task-backed one too (Astra R-3b, 756a0bb1).
          await expect(page.locator('[data-approve-blockers] [data-review-resolution]')).toHaveCount(review.readiness.blockers.length);
        } else {
          // Approved/rejected lifecycle screens retain review evidence but do
          // not offer another approval or rejection of the same document.
          await expect(page.locator('[data-bar-action]')).toHaveCount(0);
        }

        /* THE PRESCRIPTION: every exercise the review names has its row. */
        if (review.exercises.length) {
          await openTab(page, 'rehab');
          const all = page.locator('[data-phase-all]');
          if (await all.count()) await all.click();
          await expect(page.locator('[data-exercise-row]')).toHaveCount(review.exercises.length);
          for (const exercise of review.exercises) {
            const row = page.locator(`[data-exercise-path="${exercise.path}"]`);
            await expect(row).toHaveCount(1);
            await expect(row.locator('[data-media-state]').first()).toBeAttached();
            // Reading a bound or candidate state must not silently play/import it.
            await expect(row.locator('[data-media-frame]')).toHaveCount(0);
          }
          if (name.startsWith('registry_safety_')) {
            const bindings = ((job.result.__meta as Dict).safety as Dict).media_bindings as Array<{ safety_metadata_recording: Record<string, string> }>;
            const missing = bindings.reduce((total, binding) => total + Object.values(binding.safety_metadata_recording).filter(state => state === 'not_recorded').length, 0);
            await expect(page.locator('[data-exercise-row] [data-recording-state="not_recorded"]')).toHaveCount(missing);
          }
        }
      }

      expect(fixture.mutations, 'viewing and task navigation must not submit any decision').toEqual([]);
      expect(fixture.mediaRequests, 'no demonstration is fetched until explicitly requested').toEqual([]);
      expect(fixture.runtimeErrors).toEqual([]);
      await testInfo.attach('pinned-review-projection', {
        contentType: 'application/json', body: JSON.stringify({ fixture: name, locale, status: job.status, revision: job.edit_count, readiness: review.readiness, counts: review.counts }),
      });
    });
  }
}

for (const locale of WORKSTATION_LOCALES) {
  test(`invalidated finding blocker retains review and localized next action ${locale}`, async ({ page }) => {
    const fixture = await openContractFixture(page, 'decisions_only.json', locale, true);
    await openTab(page, 'review');
    await expect(page.locator('[data-plan-review-queue]')).toBeVisible();
    await expect(page.locator('[data-bar-action="approve"]')).toBeDisabled();
    await expect(page.locator('[data-approve-blockers]')).toContainText(planRefusalReasonText('FINDING_DISPOSITION_INVALIDATED', locale));
    expect(fixture.mutations).toEqual([]);
    expect(fixture.runtimeErrors).toEqual([]);
  });
}
