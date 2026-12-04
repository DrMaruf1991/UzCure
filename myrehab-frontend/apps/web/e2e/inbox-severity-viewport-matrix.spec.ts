import { expect, test, type Page } from '@playwright/test';

import { ZOOM_PROFILES } from './viewport-profiles';
import { workspaceStorageState } from './support/workspace-session';

/**
 * The severity strip and the inbox cards at every P0/P1 desktop profile, in all
 * four languages, in real Google Chrome.
 *
 * The strip gained a second number per chip when defect 11 was fixed (the count
 * the filter selects, and the unread share when the server reported one), and
 * uz-Cyrl runs 25–40% longer than English for the same clinical label — so the
 * control that carries the fix is exactly the one most likely to overflow. This
 * measures it rather than assuming, on the ONE profile list the product has
 * (e2e/viewport-profiles.ts), driven by the Playwright project's own viewport.
 *
 * Asserted per profile × language:
 *   * no horizontal page overflow,
 *   * no chip or card clipped by its own box (scrollWidth > clientWidth),
 *   * no mid-word break inside a chip label,
 *   * no console error.
 */

const apiBase = (process.env.NEXT_PUBLIC_API_BASE_URL ?? 'http://127.0.0.1:8123/api').replace(/\/$/, '');
const LANGUAGES = ['en', 'ru', 'uz', 'uz-Cyrl'] as const;

async function authorize(page: Page, lang: string) {
  await page.addInitScript((code) => {
    window.localStorage.setItem('uzcure.lang', code as string);
  }, lang);
  const browser = page.context().browser();
  if (!browser) throw new Error('Playwright browser is unavailable');
  const storageState = await workspaceStorageState(browser, 'doctor', apiBase, process.env.NEXT_PUBLIC_BASE_PATH ?? '');
  await page.context().addCookies(storageState.cookies);
}

for (const lang of LANGUAGES) {
  test(`inbox severity strip and cards fit at this profile in ${lang}`, async ({ page }, testInfo) => {
    test.setTimeout(120_000);
    const consoleErrors: string[] = [];
    page.on('console', (message) => {
      if (message.type() === 'error') consoleErrors.push(message.text());
    });

    await authorize(page, lang);
    await page.goto('/dashboard/inbox?view=alerts', { waitUntil: 'domcontentloaded' });
    await expect(page.locator('[data-alert-row]').first()).toBeVisible({ timeout: 20_000 });
    await expect(page.locator('[aria-busy="true"]')).toHaveCount(0, { timeout: 15_000 });

    const viewport = page.viewportSize();
    const where = `${testInfo.project.name} ${viewport?.width}x${viewport?.height} ${lang}`;

    // 1. No horizontal page overflow.
    const overflow = await page.evaluate(() => {
      const doc = document.documentElement;
      return { scrollWidth: doc.scrollWidth, clientWidth: doc.clientWidth };
    });
    expect(overflow.scrollWidth, `${where}: no horizontal page overflow`).toBeLessThanOrEqual(
      overflow.clientWidth + 1,
    );

    // 2. No chip clips its own label, and none breaks mid-word.
    const chips = await page.locator('[data-severity-filter] [aria-pressed]').evaluateAll((buttons) =>
      buttons.map((b) => ({
        text: (b.textContent ?? '').trim(),
        clipped: b.scrollWidth > b.clientWidth + 1,
        hyphens: getComputedStyle(b).hyphens,
        overflowWrap: getComputedStyle(b).overflowWrap,
        width: Math.round(b.getBoundingClientRect().width),
        height: Math.round(b.getBoundingClientRect().height),
      })),
    );
    expect(chips.length, `${where}: the severity strip rendered`).toBeGreaterThan(0);
    for (const chip of chips) {
      expect(chip.clipped, `${where}: chip "${chip.text}" is clipped (${chip.width}px)`).toBe(false);
      // A severity label is a word, not prose: it may wrap between words but
      // never inside one. `hyphens: auto` or `overflow-wrap: break-word` on a
      // label is how "Критическая" became "Критиче/ская" elsewhere.
      expect(chip.hyphens, `${where}: chip "${chip.text}" must not hyphenate`).not.toBe('auto');
      expect(chip.overflowWrap, `${where}: chip "${chip.text}" must not break inside a word`).not.toBe(
        'break-word',
      );
      // Mandate §13: interactive targets meet the 40px floor.
      expect(chip.height, `${where}: chip "${chip.text}" target height`).toBeGreaterThanOrEqual(40);
    }

    // 3. No card clips its own severity eyebrow or status word.
    const clippedParts = await page
      .locator('[data-alert-row] [data-alert-kind], [data-alert-row] [data-alert-handling]')
      .evaluateAll((nodes) =>
        nodes
          .filter((n) => n.scrollWidth > n.clientWidth + 1 || n.scrollHeight > n.clientHeight + 1)
          .map((n) => (n.textContent ?? '').trim().slice(0, 60)),
      );
    expect(clippedParts, `${where}: no clipped severity or status text`).toEqual([]);

    // 4. No console error.
    expect(consoleErrors, `${where}: console errors`).toEqual([]);
  });
}

/**
 * Browser zoom on a 1366x768 office screen, expressed as the CSS viewport
 * Chrome lays out (ZOOM_PROFILES, the product's one definition of it).
 *
 * Bound to a single project so the browser-slot cost is 8 runs, not 64: the
 * viewport is set explicitly here, so which project hosts it is irrelevant.
 */
test.describe('1366x768 under browser zoom', () => {
  for (const zoom of ZOOM_PROFILES) {
    for (const lang of LANGUAGES) {
      test(`${zoom.label} in ${lang}`, async ({ page }, testInfo) => {
        test.skip(
          testInfo.project.name !== 'p0-common-1366x768',
          'CSS viewport is set explicitly; one host project is enough',
        );
        test.setTimeout(120_000);
        const consoleErrors: string[] = [];
        page.on('console', (message) => {
          if (message.type() === 'error') consoleErrors.push(message.text());
        });
        await page.setViewportSize({ width: zoom.width, height: zoom.height });
        await authorize(page, lang);
        await page.goto('/dashboard/inbox?view=alerts', { waitUntil: 'domcontentloaded' });
        await expect(page.locator('[data-alert-row]').first()).toBeVisible({ timeout: 20_000 });
        await expect(page.locator('[aria-busy="true"]')).toHaveCount(0, { timeout: 15_000 });

        const where = `${zoom.label} ${lang}`;
        const overflow = await page.evaluate(() => ({
          scrollWidth: document.documentElement.scrollWidth,
          clientWidth: document.documentElement.clientWidth,
        }));
        expect(overflow.scrollWidth, `${where}: no horizontal page overflow`).toBeLessThanOrEqual(
          overflow.clientWidth + 1,
        );

        const chips = await page.locator('[data-severity-filter] [aria-pressed]').evaluateAll((buttons) =>
          buttons.map((b) => ({
            text: (b.textContent ?? '').trim(),
            clipped: b.scrollWidth > b.clientWidth + 1,
            height: Math.round(b.getBoundingClientRect().height),
          })),
        );
        expect(chips.length, `${where}: the severity strip rendered`).toBeGreaterThan(0);
        for (const chip of chips) {
          expect(chip.clipped, `${where}: chip "${chip.text}" is clipped`).toBe(false);
          expect(chip.height, `${where}: chip "${chip.text}" target height`).toBeGreaterThanOrEqual(40);
        }

        const clippedParts = await page
          .locator('[data-alert-row] [data-alert-kind], [data-alert-row] [data-alert-handling]')
          .evaluateAll((nodes) =>
            nodes
              .filter((n) => n.scrollWidth > n.clientWidth + 1 || n.scrollHeight > n.clientHeight + 1)
              .map((n) => (n.textContent ?? '').trim().slice(0, 60)),
          );
        expect(clippedParts, `${where}: no clipped severity or status text`).toEqual([]);
        expect(consoleErrors, `${where}: console errors`).toEqual([]);
      });
    }
  }
});
