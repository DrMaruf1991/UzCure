/* WHOM GENERATE IS FOR, BESIDE GENERATE (2026-09-25).
 * The patient field can be retyped; the last thing read before generating
 * must name the patient. The line sits in the action card with Generate and
 * takes no room from the case: the case editor and Generate keep exactly the
 * boxes they have without it. Earlier versions that gave the line its own row
 * or cell took 21 px from the editor with a long case at 1024x820.
 *
 * Migrated to the rebuilt intake (2026-09-28, 8c863cd1): the action card is
 * `[data-composer-action]`, the footer pinned to the panel's foot (and to the
 * viewport's foot below xl) as one row at every width, the line BESIDE
 * Generate on its left. (The earlier note here - "from xl a column in the
 * rail, the line under Generate" - described a layout that commit never
 * built; the product's pinned footer is the decision.) The line is whole,
 * inside the card, never over the button, and it sits in a slot the footer
 * reserves whether or not a patient is bound, so removing it moves neither
 * the editor nor Generate - measured at 1024x820 before the slot: the line
 * made the readiness sentence wrap and moved Generate 5-13px. */
import { expect, test, type Page } from '@playwright/test';

import { PATIENT_ID, mockRehabApi } from './fixtures/rehab-generation';

const SIZES = [
  { width: 1024, height: 820 },
  { width: 1366, height: 768 },
  { width: 1440, height: 900 },
  { width: 1920, height: 1080 },
] as const;

const boxes = (page: Page) =>
  page.evaluate(() => {
    const r = (selector: string) => {
      const b = document.querySelector(selector)!.getBoundingClientRect();
      return [b.top, b.left, b.width, b.height].map((v) => Math.round(v * 10) / 10);
    };
    return {
      editor: r('#composer-history'),
      editorCard: r('[data-composer-editor]'),
      generate: r('[data-testid="composer-generate"]'),
    };
  });

for (const size of SIZES) {
  for (const lang of ['en', 'ru', 'uz', 'uz-Cyrl'] as const) {
    test(`Generate names its patient visibly and it takes no room — ${size.width}x${size.height}, ${lang}`, async ({ page }) => {
      await page.setViewportSize(size);
      await page.addInitScript((l) => localStorage.setItem('myrehab_lang', l), lang);
      await mockRehabApi(page);
      await page.goto(`/dashboard/composer?patient_id=${PATIENT_ID}`, { waitUntil: 'domcontentloaded' });
      const target = page.locator('#composer-generate-target');
      const generate = page.getByTestId('composer-generate');
      await expect(target).toBeVisible();
      await page.waitForTimeout(800);

      // Shown: visible text naming the patient and the ID, whole ID, in view,
      // inside the action card, and never over the button.
      await expect(target).toContainText(String(PATIENT_ID));
      await expect(target).toBeInViewport({ ratio: 1 });
      await expect(generate).toBeInViewport({ ratio: 1 });
      const geometry = await page.evaluate(() => {
        const t = document.querySelector('#composer-generate-target')!;
        const id = t.querySelector('[data-composer-target-id]');
        const b = t.getBoundingClientRect();
        const g = document.querySelector('[data-testid="composer-generate"]')!.getBoundingClientRect();
        const f = document.querySelector('[data-composer-action]')!.getBoundingClientRect();
        return {
          height: b.height, width: b.width,
          belowButton: b.top >= g.bottom - 0.5,
          besideButton: b.right <= g.left + 0.5 && b.top < g.bottom && b.bottom > g.top,
          overlapsButton: b.left < g.right && b.right > g.left && b.top < g.bottom && b.bottom > g.top,
          insideCard: b.top >= f.top && b.bottom <= f.bottom + 0.5 && b.left >= f.left - 0.5 && b.right <= f.right + 0.5,
          idWhole: id ? id.scrollWidth <= id.clientWidth + 1 : true,
        };
      });
      expect(geometry.height, 'a real line of text, not a screen-reader stub').toBeGreaterThanOrEqual(14);
      expect(geometry.overlapsButton, JSON.stringify(geometry)).toBe(false);
      expect(geometry.besideButton, JSON.stringify(geometry)).toBe(true);
      expect(geometry.belowButton, JSON.stringify(geometry)).toBe(false);
      expect(geometry.insideCard, JSON.stringify(geometry)).toBe(true);
      expect(geometry.idWhole, 'the ID is never shortened').toBe(true);
      await expect(generate).toHaveAccessibleDescription(new RegExp(String(PATIENT_ID)));

      // Costs nothing: the case editor and Generate keep their boxes with the line removed.
      const withLine = await boxes(page);
      await page.addStyleTag({ content: '#composer-generate-target { display: none !important; }' });
      await page.waitForTimeout(200);
      expect(await boxes(page), 'naming the patient moved nothing').toEqual(withLine);
    });
  }
}
