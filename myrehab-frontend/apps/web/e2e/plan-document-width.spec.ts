import { test, expect } from '@playwright/test';
import { mockRehabApi, planJob, PLAN_JOB } from './fixtures/rehab-generation';
import result from './fixtures/audit-copd-generated-plan.json';

for (const viewport of [{width:1920,height:1080},{width:1440,height:900},{width:1366,height:768},{width:1280,height:800}]) {
  test(`Russian plan controls remain reachable at ${viewport.width}`, async ({ page }) => {
    await page.setViewportSize(viewport);
    await page.addInitScript(() => localStorage.setItem('myrehab_lang', 'ru'));
    await mockRehabApi(page, { job: planJob({ result, output_language: 'ru' }) });
    await page.goto(`/dashboard/composer?job_id=${PLAN_JOB}`);
    const expand = page.getByRole('button', { name: 'Развернуть всё', exact: true });
    await expect(expand).toBeVisible();
    /* The plan's figures name its phases and duration (the owner's stat strip). */
    await expect(page.locator('[data-plan-tile="phases"]')).toContainText('1');
    await expect(page.locator('[data-plan-tile="duration"]')).toContainText('12 нед.');
    const box = await expand.boundingBox();
    expect(box!.x + box!.width).toBeLessThanOrEqual(viewport.width);
    await expand.click({timeout:5000});
    await expect(page.getByRole('button', { name: 'Свернуть всё', exact: true })).toBeVisible();
    const oversized = await page.locator('[data-plan-main] > *').evaluateAll(els => els.filter(e => e.getBoundingClientRect().right > innerWidth + 1).map(e => e.className));
    expect(oversized).toEqual([]);
    // Prevent a real media request: this assertion tests keyboard ownership,
    // while the separate live audit verifies decoding of the registry video.
    await page.route('**/*.mp4*', route => route.abort());
    const watch = page.getByRole('button', { name: 'Посмотреть демонстрацию', exact: true });
    await watch.focus();
    await page.keyboard.press('Enter');
    await expect(page.locator('[data-media-frame]')).toBeFocused();
  });
}
