import { PLAN_EDIT_RECOVERY_COPY } from "../src/lib/plan-edit-recovery-copy";
/** Actual route regressions; all plan API traffic is synthetic and intercepted.
 * Run in one desktop Chrome project; this spec owns its supported viewport matrix. */
import { expect, test, type Page } from '@playwright/test';
import { mockRehabApi, planJob, PLAN_JOB, SESSION } from './fixtures/rehab-generation';
import { workstationResult, WORKSTATION_LOCALES } from './fixtures/generated-plan-workstation';
import { asServed } from './support/server-phases';
import { syntheticPlanReview } from './fixtures/review-contract';
import { PLAN_REVIEW_GATE_COPY } from '../src/lib/plan-review-gate-copy';
import en from '../src/locales/en.json';
import ru from '../src/locales/ru.json';
import uz from '../src/locales/uz.json';
import cyrl from '../src/locales/uz-Cyrl.json';
const copyByLocale = { en, ru, uz, 'uz-Cyrl': cyrl };

async function openEditablePlan(page: Page, locale: typeof WORKSTATION_LOCALES[number], withReview = true) {
  const result = workstationResult('short');
  Object.assign(result, { findings: [], safety_alerts: [], drug_interactions: [], doctor_questions: [] });
  const job = { ...planJob({ result, escalation_level: 'normal', escalation_reasons: [] }), review: withReview ? syntheticPlanReview(result, { scenario: 'short' }) : undefined };
  const posts: Array<{ path: string; body: Record<string, unknown> }> = [];
  let reads = 0;
  let failReadback = false;
  await page.addInitScript(lang => localStorage.setItem('myrehab_lang', lang), locale);
  await mockRehabApi(page, { job });
  await page.route('**/auth/me', route => route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ id: SESSION.user_id, role: 'doctor', full_name: 'Synthetic reviewer' }) }));
  await page.route('**/plans/jobs**', async route => {
    const request = route.request();
    const path = new URL(request.url()).pathname.replace(/^\/api/, '');
    const json = (body: unknown, status = 200) => route.fulfill({ status, contentType: 'application/json', body: JSON.stringify(body) });
    if (request.method() === 'GET' && path === `/plans/jobs/${PLAN_JOB}`) {
      reads += 1;
      // This isolated server fixture republishes its explicit ready scenario
      // at the saved revision. Production readiness is never inferred here.
      if (withReview) job.review = syntheticPlanReview(job.result, { revision: job.edit_count, scenario: 'short' });
      return failReadback && posts.length ? json({ code: 'SERVICE_UNAVAILABLE' }, 503) : json(asServed(job));
    }
    if (request.method() !== 'GET') {
      const body = request.postDataJSON() as Record<string, unknown>;
      posts.push({ path, body });
      if (path === `/plans/jobs/${PLAN_JOB}/edit`) {
        job.result = body.edited_result as typeof job.result;
        job.edit_count += 1;
        return json({ job_id: PLAN_JOB, edit_count: job.edit_count, status: 'succeeded' });
      }
      return json({ code: 'UNEXPECTED_TEST_MUTATION' }, 500);
    }
    return route.fallback();
  });
  await page.goto(`${process.env.NEXT_PUBLIC_BASE_PATH ?? ''}/dashboard/composer?job_id=${PLAN_JOB}`);
  await expect(page.getByTestId('plan-workspace')).toBeVisible();
  // b74f85c0: this masterless fixture plan is English; an editable view asks the first edit's language.
  if (withReview) await page.getByRole('combobox', { name: copyByLocale[locale].planInitialEditLanguage, exact: true }).selectOption('en');
  return { job, posts, readCount: () => reads, setReadbackFailure: (value: boolean) => { failReadback = value; } };
}

async function openMedicationEditor(page: Page) {
  await page.locator('[data-plan-navigation] [data-plan-nav="meds"]').click();
  await page.locator('[data-edit-toggle="meds"]').click();
  await page.locator('[data-edit-item="meds"]').first().click();
  const form = page.locator('[data-section-form="meds"]');
  await expect(form).toBeVisible();
  return form;
}

for (const viewport of [{ width: 1366, height: 768 }, { width: 1024, height: 768 }]) {
  for (const locale of WORKSTATION_LOCALES) {
    test(`missing server review keeps saved plan readable and clinical decisions unavailable ${viewport.width} ${locale}`, async ({ page }) => {
      await page.setViewportSize(viewport);
      const fixture = await openEditablePlan(page, locale, false);
      await expect(page.locator('[data-rg-decision]')).toHaveAttribute('data-review-contract', 'missing');
      await expect(page.locator('[data-decision-note]')).toHaveText(PLAN_REVIEW_GATE_COPY[locale].unavailable);
      await expect(page.locator('[data-bar-action="approve"]')).toHaveCount(0);
      await expect(page.locator('[data-bar-action="reject"]')).toHaveCount(0);
      await expect(page.locator('[data-edit-toggle="meds"]')).toHaveCount(0);
      await page.locator('[data-plan-navigation] [data-plan-nav="meds"]').click();
      await expect(page.locator('[data-section-item="meds"]').first()).toBeVisible();
      expect(fixture.posts).toEqual([]);
    });

    test(`generic edit blocks approval, keeps typing focus, and owns dialog ids ${viewport.width} ${locale}`, async ({ page }) => {
      await page.setViewportSize(viewport);
      const fixture = await openEditablePlan(page, locale);
      const approve = page.locator('[data-bar-action="approve"]');
      await expect(approve).toBeEnabled();
      const form = await openMedicationEditor(page);
      await expect(approve).toBeDisabled();
      const saveCopy = page.getByRole('button', { name: copyByLocale[locale].planSaveCopy, exact: true, includeHidden: true });
      await expect(saveCopy).toBeDisabled();
      await expect(page.locator('#approve-blocked-editing')).toBeAttached();
      const dose = form.locator('[name="dose"]');
      await dose.fill('');
      await dose.pressSequentially('12 fixture units');
      await expect(dose).toBeFocused();
      await expect(dose).toHaveValue('12 fixture units');
      const ids = await page.getByRole('dialog', { includeHidden: true }).evaluateAll(dialogs => {
        const ids = [...document.querySelectorAll('[id]')].map(node => node.id);
        return dialogs.flatMap(dialog => ['aria-labelledby', 'aria-describedby'].flatMap(attr => (dialog.getAttribute(attr) ?? '').split(/\s+/).filter(Boolean))).map(id => ({ id, count: ids.filter(value => value === id).length }));
      });
      // e1498120 (UI-R4): a closed surface mounts nothing, so it names no ids; an open one names its own.
      // Every id any dialog points at exists exactly once (none dangling, none shared).
      expect(await page.getByRole('dialog', { includeHidden: true }).count()).toBeGreaterThan(2);
      expect(ids.filter(item => item.count !== 1), 'dialog aria references resolve to exactly one element').toEqual([]);
      await form.locator('button[type="button"]').click();
      await expect(form).toHaveCount(0);
      await expect(approve).toBeEnabled();
      await expect(saveCopy).toBeEnabled();
      expect(fixture.posts).toEqual([]);
    });

    for (const changed of ['revision', 'item'] as const) {
      test(`stored medication draft cannot overwrite changed ${changed} ${viewport.width} ${locale}`, async ({ page }) => {
        await page.setViewportSize(viewport);
        const fixture = await openEditablePlan(page, locale);
        const form = await openMedicationEditor(page);
        await form.locator('[name="medication"]').fill('Unsent fixture medicine');
        await expect.poll(async () => page.evaluate(() => Object.keys(sessionStorage).filter(key => key.startsWith('uz.plan-draft:')).map(key => sessionStorage.getItem(key)).join('\n'))).toContain('Unsent fixture medicine');
        const updated = structuredClone(fixture.job.result) as { medication_schedule: Array<Record<string, unknown>> };
        if (changed === 'revision') fixture.job.edit_count += 1;
        else updated.medication_schedule[0].medication = 'Changed authoritative fixture medicine';
        fixture.job.result = updated as typeof fixture.job.result;
        await page.reload();
        await expect(page.getByTestId('plan-workspace')).toBeVisible();
        await page.locator('[data-plan-navigation] [data-plan-nav="meds"]').click();
        const restored = page.locator('[data-section-form="meds"]');
        await expect(restored.locator('[data-draft-stale]')).toBeVisible();
        await expect(restored.locator('[name="medication"]')).toHaveValue('Unsent fixture medicine');
        await expect(restored.locator('[name="medication"]')).toHaveAttribute('readonly', '');
        await expect(restored.locator('[type="submit"]')).toHaveCount(0);
        if (changed === 'item') await expect(page.locator('[data-section-item="meds"]').first()).toContainText('Changed authoritative fixture medicine');
        await expect(page.locator('[data-bar-action="approve"]')).toBeDisabled();
        expect(fixture.posts).toEqual([]);
      });
    }

    test(`accepted edit survives failed readback and retries GET only ${viewport.width} ${locale}`, async ({ page }) => {
      await page.setViewportSize(viewport);
      const fixture = await openEditablePlan(page, locale);
      const form = await openMedicationEditor(page);
      await form.locator('[name="dose"]').fill('Accepted fixture dose');
      fixture.setReadbackFailure(true);
      await form.locator('[type="submit"]').click();
      await expect.poll(() => fixture.posts.length).toBe(1);
      expect(fixture.posts[0].path).toBe(`/plans/jobs/${PLAN_JOB}/edit`);
      expect(fixture.posts[0].body.expected_edit_count).toBe(0);
      const recovery = page.locator('[data-revision-readback="failed"]');
      await expect(recovery).toBeVisible();
      await expect(page.locator('[data-bar-action="approve"]')).toHaveCount(0);
      await expect(page.locator('[data-edit-toggle="meds"]')).toHaveCount(0);
      const beforeRetry = fixture.readCount();
      fixture.setReadbackFailure(false);
      await recovery.getByRole('button', { name: PLAN_EDIT_RECOVERY_COPY[locale].retry, exact: true }).click();
      await expect(page.locator('[data-revision-readback]')).toHaveCount(0);
      expect(fixture.readCount()).toBeGreaterThan(beforeRetry);
      expect(fixture.posts).toHaveLength(1);
      await expect(page.locator('[data-section-item="meds"]').first()).toContainText('Accepted fixture dose');
      await expect(page.locator('[data-edit-toggle="meds"]')).toBeVisible();
      await expect(page.locator('[data-bar-action="approve"]')).toBeEnabled();
    });
  }
}
