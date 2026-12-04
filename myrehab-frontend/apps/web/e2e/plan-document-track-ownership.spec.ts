import { expect, test } from '@playwright/test';
import { mockRehabApi, planJob, PLAN_JOB } from './fixtures/rehab-generation';

// Regression from the real staging job 761d6130: at 1920px a legacy grid put
// the document into a 212px track. The plan now sits in the composer's frame
// (composer-shell.tsx): from xl a rail on the left (stepper, section index,
// review summary) and the plan's panel beside it; below xl one column, the
// panel first. Neither may starve the other, and nothing scrolls sideways.
for (const language of ['en', 'ru', 'uz', 'uz-Cyrl']) {
  test(`clinical document keeps its reading width: ${language}`, async ({ page }) => {
    await page.addInitScript((l) => localStorage.setItem('myrehab_lang', l), language);
    await mockRehabApi(page, { job: planJob({ output_language: language }) });
    await page.goto(`/dashboard/composer?job_id=${PLAN_JOB}`);
    await expect(page.getByTestId('plan-workspace')).toBeVisible();
    for (const width of [1920, 1864, 1600, 1440, 1366, 1280, 1024, 768, 390]) {
      await page.setViewportSize({ width, height: 900 });
      const geometry = await page.evaluate(() => {
        const box = (selector: string) => document.querySelector(selector)!.getBoundingClientRect();
        const main = box('[data-plan-main]'), rail = box('[data-composer-rail]');
        return { mainWidth: main.width, mainX: main.x, railX: rail.x, railRight: rail.right, railWidth: rail.width,
          documentWidth: document.documentElement.scrollWidth, viewport: innerWidth };
      });
      const at = `${width}px: ${JSON.stringify(geometry)}`;
      expect(geometry.mainWidth, at).toBeGreaterThanOrEqual(Math.min(600, geometry.viewport - 64));
      expect(geometry.documentWidth, at).toBeLessThanOrEqual(geometry.viewport + 1);
      if (width >= 1280) {
        expect(geometry.railRight, `${at} — the rail is docked to the left of the plan`).toBeLessThanOrEqual(geometry.mainX + 1);
        /* 13.5rem since 30 Sep 2026: the rail is an index, not a second column
           of content. */
        expect(geometry.railWidth, at).toBeGreaterThanOrEqual(200);
      }
      /* THE PLAN GETS THE WIDTH (30 Sep 2026). Measured live, the plan was
         ~720px at 1366x768 beside the expanded app navigation and a 17.5rem
         rail. The app navigation now shows as its icon rail on this screen
         below 1600px, so an office screen gives the plan at least 880px. */
      if (width >= 1280 && width < 1600) expect(geometry.mainWidth, at).toBeGreaterThanOrEqual(880);
      await expect(page.locator('[data-plan-nav-strip]:visible')).toHaveCount(1);
    }
  });
}
