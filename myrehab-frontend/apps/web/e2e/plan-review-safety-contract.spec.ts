import { expect, test, type Locator, type Page } from '@playwright/test';
import { serveJobRecord } from './fixtures/job-records';
import { SESSION } from './fixtures/rehab-generation';
import { safetyAtomicExchange, zeroPhaseSafetyExchange } from './fixtures/zero-phase-safety';

const basePath = process.env.NEXT_PUBLIC_BASE_PATH ?? '';
const locales = [
  { code: 'en', approve: 'Approve Rehabilitation Plan', reject: 'Reject', note: 'Note (optional)', reason: 'Reason for rejection', closed: 'This plan was rejected and closed, so no decision is open here.' },
  { code: 'uz', approve: 'Reabilitatsiya rejasini tasdiqlash', reject: 'Rad etish', note: 'Izoh (ixtiyoriy)', reason: 'Rad etish sababi', closed: 'Bu reja rad etilgan va yopilgan, shuning uchun bu yerda qaror ochiq emas.' },
  { code: 'ru', approve: 'Утвердить план реабилитации', reject: 'Отклонить', note: 'Комментарий (необязательно)', reason: 'Причина отклонения', closed: 'План отклонён и закрыт, поэтому здесь решение недоступно.' },
  { code: 'uz-Cyrl', approve: 'Реабилитация режасини тасдиқлаш', reject: 'Рад этиш', note: 'Изоҳ (ихтиёрий)', reason: 'Рад этиш сабаби', closed: 'Бу режа рад этилган ва ёпилган, шунинг учун бу ерда қарор очиқ эмас.' },
] as const;

/** Open the real document sections containing a decision field before filling it. */
async function reveal(page: Page, field: Locator) {
  await expect(field).toHaveCount(1);
  if (!(await field.isVisible())) {
    const safety = page.locator('[data-plan-safety-bar]');
    await expect(safety).not.toHaveAttribute('open', '');
    await safety.locator('[data-plan-safety-toggle]').click();
  }
  await expect(field).toBeVisible();
}

/* Four interface languages share each complete English clinical exchange.
 * No translated clinical body, readiness, signature, patient or revision is
 * fabricated by these tests. The whole captures come from the real PG owners. */
for (const locale of locales) {
  test(`nonactionable zero-phase plan closes truthfully in ${locale.code}`, async ({ page }) => {
    const exchange = zeroPhaseSafetyExchange();
    const job = exchange.succeededJob;
    let currentJob = job;
    const posts: Array<{ path: string; body: unknown }> = [];
    await serveJobRecord(page, job, async (route, path, method) => {
      const json = async (body: unknown, status = 200) => {
        await route.fulfill({ status, contentType: 'application/json', body: JSON.stringify(body) });
        return true;
      };
      if (path === '/auth/me') return json({ id: 7, full_name: 'Synthetic contract doctor' });
      if (path === '/auth/session-context') return json({ ...SESSION, user_id: 7 });
      if (method === 'POST') posts.push({ path, body: route.request().postDataJSON() });
      if (path === `/plans/jobs/${job.job_id}/approve-activate` && method === 'POST') {
        return json(exchange.approveResponse.body, exchange.approveResponse.status);
      }
      if (path === `/plans/jobs/${job.job_id}/reject` && method === 'POST') {
        currentJob = exchange.rejectedJob;
        return json(exchange.rejectResponse.body, exchange.rejectResponse.status);
      }
      if (path === `/plans/jobs/${job.job_id}/activation`) return json(exchange.activationResponse.body, exchange.activationResponse.status);
      if (path === `/plans/jobs/${job.job_id}` && method === 'GET') return json(currentJob);
      return false;
    }, locale.code);

    await page.goto(`${basePath}/dashboard/composer?job_id=${job.job_id}`, { waitUntil: 'domcontentloaded' });
    await expect(page.locator('html')).toHaveAttribute('lang', locale.code);
    await expect(page.locator('[data-review-contract="available"]')).toBeVisible();
    await expect(page.locator('[data-plan-duration]')).toHaveCount(0);
    await expect(page.locator('[data-exercise-row]')).toHaveCount(0);
    await expect(page.locator('[data-bar-action="approve"]')).toBeDisabled();
    expect(exchange.approveResponse.status).toBe(409);
    expect(exchange.approveResponse.body.reason).toBe('DRAFT_HAS_NO_PLAN');

    const reason = page.getByLabel(locale.reason, { exact: true });
    await reveal(page, reason);
    await reason.fill(`  ${exchange.rejectRequest.reason}  `);
    const reject = page.locator('[data-bar-action="reject"]');
    await expect(reject).toHaveText(locale.reject);
    await reject.click();
    await page.locator('[data-dialog-confirm]').click();
    await expect.poll(() => posts).toEqual([{ path: `/plans/jobs/${job.job_id}/reject`, body: exchange.rejectRequest }]);
    await expect(page.locator('[data-decision-note]')).toHaveText(locale.closed);
    await expect(page.getByTestId('activation-receipt')).toHaveCount(0);

    // Reopen the actual rejected server record, never a locally relabelled plan.
    await page.reload({ waitUntil: 'domcontentloaded' });
    await expect(page.locator('[data-decision-note]')).toHaveText(locale.closed);
    await expect(page.locator('[data-plan-duration]')).toHaveCount(0);
    await expect(page.locator('[data-bar-action="approve"]')).toHaveCount(0);
    await expect(page.getByTestId('activation-receipt')).toHaveCount(0);
    expect(posts).toHaveLength(1);
  });

  test(`actionable approval sends the reviewed revision with the doctor's note in ${locale.code}`, async ({ page }) => {
    const exchange = safetyAtomicExchange();
    const job = exchange.succeededJob;
    let currentJob = job;
    const posts: Array<{ path: string; body: unknown }> = [];
    await serveJobRecord(page, job, async (route, path, method) => {
      const json = async (body: unknown, status = 200) => {
        await route.fulfill({ status, contentType: 'application/json', body: JSON.stringify(body) });
        return true;
      };
      if (path === '/auth/me') return json({ id: 7, full_name: 'Synthetic contract doctor' });
      if (path === '/auth/session-context') return json({ ...SESSION, user_id: 7 });
      if (method === 'POST') posts.push({ path, body: route.request().postDataJSON() });
      if (path === `/plans/jobs/${job.job_id}/approve-activate` && method === 'POST') {
        currentJob = exchange.approvedJob;
        return json(exchange.activationReceipt, 201);
      }
      if (path === `/plans/jobs/${job.job_id}/activation`) return json(exchange.replayReceipt);
      if (path === `/plans/jobs/${job.job_id}` && method === 'GET') return json(currentJob);
      return false;
    }, locale.code);

    await page.goto(`${basePath}/dashboard/composer?job_id=${job.job_id}`, { waitUntil: 'domcontentloaded' });
    await expect(page.locator('html')).toHaveAttribute('lang', locale.code);
    const note = page.getByLabel(locale.note, { exact: true });
    await reveal(page, note);
    await note.fill(`  ${exchange.approveRequest.note}  `);
    const approve = page.locator('[data-bar-action="approve"]');
    await expect(approve).toContainText(locale.approve);
    await expect(approve).toBeEnabled();
    await approve.click();
    await page.locator('[data-dialog-confirm]').click();
    await expect.poll(() => posts).toEqual([{ path: `/plans/jobs/${job.job_id}/approve-activate`, body: exchange.approveRequest }]);
    await expect(page.getByTestId('activation-receipt')).toHaveAttribute('data-plan-id', String(exchange.activationReceipt.plan_id));
    await page.reload({ waitUntil: 'domcontentloaded' });
    await expect(page.getByTestId('activation-receipt')).toHaveAttribute('data-plan-id', String(exchange.replayReceipt.plan_id));
    expect(posts).toHaveLength(1);
  });
}
