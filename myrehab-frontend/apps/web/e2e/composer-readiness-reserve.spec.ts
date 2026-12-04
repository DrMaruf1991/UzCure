import { expect, test } from '@playwright/test';
import { SESSION, ROSTER, PATIENT_ID } from './fixtures/rehab-generation';
import { API_GLOB, apiPath } from './support/local-api';

for (const language of ['en', 'uz', 'uz-Cyrl', 'ru']) {
  test(`the readiness state changes without shifting Generate in ${language}`, async ({ page }) => {
    await page.setViewportSize({ width: 1280, height: 800 });
    await page.addInitScript(lang => localStorage.setItem('myrehab_lang', lang), language);
    await page.route(API_GLOB, route => {
      const p = apiPath(route.request().url());
      const body = p === '/auth/session-context' ? SESSION
        : p === '/eb-feed/profession' ? { specialty: 'physical_medicine_rehabilitation', status: 'verified' }
        : p === '/doctor-patient/my' ? ROSTER
        : p.includes('/chart') ? { patient_id: PATIENT_ID }
        : p === '/plans/jobs' ? { items: [] } : {};
      return route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify(body) });
    });
    await page.goto(`/dashboard/composer?patient_id=${PATIENT_ID}`);
    const history = page.locator('#composer-history');
    const generate = page.getByTestId('composer-generate');
    const blocked = page.locator('#composer-generate-blocked');
    await expect(history).toBeVisible();
    await expect(page.locator('html')).toHaveAttribute('lang', language);
    await expect(generate).toBeDisabled();
    // Why Generate is unavailable is said, visibly, beside it.
    await expect(blocked).toBeVisible();
    // The readiness state: the status badge in the rail's readiness section
    // (the rebuilt intake, 8c863cd1; `data-composer-status` names it).
    const status = page.locator('[data-composer-readiness] [data-composer-status]');
    await expect(status).toBeVisible();
    const statusBefore = (await status.textContent())?.trim();
    expect(statusBefore).toBeTruthy();
    const before = await generate.boundingBox();
    // At least 20 words: the case history is 20 to 900 words (a2d0b065).
    await history.fill('Post-stroke patient with gait instability, mild right-sided weakness and fatigue on stairs; walks 20 m with a frame, one near-fall last week, goal: climb the home stairs safely.');
    await expect(generate).toBeEnabled();
    // The rebuilt intake (2026-09-28) keeps no hidden reserve line: the reason
    // is simply absent once there is none. The contract that matters is
    // unchanged: typing never moves Generate (db2ee737), and the readiness
    // state is stated in the readiness card's header.
    await expect(blocked).toHaveCount(0);
    const after = await generate.boundingBox();
    expect(Math.abs(after!.y - before!.y)).toBeLessThanOrEqual(2);
    expect(Math.abs(after!.x - before!.x)).toBeLessThanOrEqual(2);
    await expect(status).toBeVisible();
    await expect(status).not.toHaveText(statusBefore!);
    /* The ceiling is 900 words (a2d0b065): at it the case is sendable; one word
       past it Generate closes and the text is kept whole. Under 20 words it is
       closed too. */
    const word = 'restriction';
    await history.fill(Array.from({ length: 900 }, () => word).join(' '));
    await expect(generate).toBeEnabled();
    const oversized = Array.from({ length: 901 }, () => word).join(' ');
    await history.fill(oversized);
    await expect(history).toHaveValue(oversized);
    await expect(generate).toBeDisabled();
    await history.fill(Array.from({ length: 19 }, () => word).join(' '));
    await expect(generate).toBeDisabled();
    await history.fill('');
    await expect(generate).toBeDisabled();
  });
}
