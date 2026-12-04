import { expect, test } from '@playwright/test';
import { mockRehabApi, planJob, PLAN_JOB } from './fixtures/rehab-generation';

/* THE DOCTOR WORKSTATION SHELL (owner directive 2026-10-17): the at-a-glance
 * line under the header, the sticky review panel beside the plan from 1440 px,
 * the same panel as a drawer below, no horizontal overflow, the decision bar
 * still at the foot, in all four interface languages. Fixture job, no provider. */
test.describe.configure({ mode: 'parallel' });
const wide: Array<[number, number]> = [[1920, 1080], [1600, 900], [1440, 900]];
const narrow: Array<[number, number]> = [[1366, 768], [1280, 800]];

for (const language of ['en', 'ru', 'uz', 'uz-Cyrl']) {
  for (const [width, height] of [...wide, ...narrow]) {
    test(`workstation shell: ${language} ${width}x${height}`, async ({ page }) => {
      await page.setViewportSize({ width, height });
      await page.addInitScript((lang) => localStorage.setItem('myrehab_lang', lang), language);
      await mockRehabApi(page, { job: planJob() });
      await page.goto(`/dashboard/composer?job_id=${PLAN_JOB}`);
      await expect(page.locator('[data-screen="plan"]')).toBeVisible();
      await page.evaluate(() => document.fonts.ready);

      /* The glance line holds only the record's own fields (owner rule 2026-10-17):
         the fixture names goals, phases and a duration, so those cells exist, each
         with words; no cell carries a placeholder state. */
      const glance = page.locator('[data-plan-glance]');
      await expect(glance).toBeVisible();
      const cells = glance.locator('[data-plan-glance-cell]');
      await expect(glance.locator('[data-plan-glance-cell="duration"]')).toHaveCount(1);
      await expect(glance.locator('[data-plan-glance-state]')).toHaveCount(0);
      expect(await cells.count()).toBeGreaterThan(0);
      for (const value of await cells.locator('[data-plan-glance-text]').allInnerTexts()) expect(value.trim().length).toBeGreaterThan(0);

      const rail = page.locator('[data-plan-review-panel]');
      const toggle = page.locator('[data-plan-rail-toggle]');
      const isWide = width >= 1440;
      if (isWide) {
        /* Beside the plan: visible without any click, sticky under the strip, not overlapping the column. */
        await expect(rail).toBeVisible();
        await expect(toggle).toBeHidden();
        const geometry = await page.evaluate(() => {
          const rail = document.querySelector('[data-plan-review-panel]') as HTMLElement;
          const column = document.querySelector('[data-plan-column] > *') as HTMLElement | null;
          const main = document.querySelector('[data-plan-main]') as HTMLElement;
          const r = rail.getBoundingClientRect();
          const m = main.getBoundingClientRect();
          return { position: getComputedStyle(rail).position, railLeft: r.left, columnRight: column ? column.getBoundingClientRect().right : null, mainWidth: m.width, railWidth: r.width };
        });
        expect(geometry.position).toBe('sticky');
        expect(geometry.railWidth / geometry.mainWidth).toBeGreaterThan(0.22);
        expect(geometry.railWidth / geometry.mainWidth).toBeLessThan(0.36);
        if (geometry.columnRight !== null) expect(geometry.railLeft).toBeGreaterThanOrEqual(geometry.columnRight - 1);
      } else {
        /* A drawer: closed by default, opened from the strip, closed from its own button. */
        await expect(toggle).toBeVisible();
        await expect(rail).toHaveAttribute('data-plan-rail-open', 'false');
        await expect(rail).toBeHidden();
        await toggle.click();
        await expect(rail).toHaveAttribute('data-plan-rail-open', 'true');
        await expect(rail.locator('[data-rail-fact="status"]')).toBeVisible();
        await rail.locator('[data-plan-rail-close]').click();
        await expect(rail).toHaveAttribute('data-plan-rail-open', 'false');
      }

      /* The panel's records: status, completeness, languages, evidence, save, readiness; attention items jump. */
      for (const fact of ['status', 'completeness', 'languages', 'evidence', 'save', 'readiness']) {
        await expect(rail.locator(`[data-rail-fact="${fact}"] [data-rail-value]`)).not.toBeEmpty();
      }
      const items = rail.locator('[data-rail-task]');
      const count = await items.count();
      expect(Number(await rail.getAttribute('data-rail-unresolved'))).toBe(count);
      if (count) {
        if (!isWide) await toggle.click();
        const first = items.first();
        await first.locator('[data-rail-resolve]').click();
        await expect(page.locator('#plan-safety-bar')).toHaveAttribute('open', '');
      }

      /* No horizontal overflow; the decision bar stays at the foot. */
      const layout = await page.evaluate(() => ({
        viewport: document.documentElement.clientWidth,
        documentWidth: document.documentElement.scrollWidth,
        overflowing: [...document.querySelectorAll<HTMLElement>('[data-plan-workstation] *')]
          .filter(el => el.getBoundingClientRect().width && el.getBoundingClientRect().right > document.documentElement.clientWidth + 1 && getComputedStyle(el).position !== 'fixed')
          .slice(0, 10).map(el => `${el.tagName}.${el.className}`),
      }));
      expect(layout.overflowing, JSON.stringify(layout)).toEqual([]);
      expect(layout.documentWidth).toBeLessThanOrEqual(layout.viewport);
      await expect(page.locator('[data-plan-decision-bar]')).toBeVisible();
    });
  }
}
