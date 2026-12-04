import { expect, test } from '@playwright/test';
import { enterWorkspace } from "./support/workspace-entry";

const basePath = process.env.NEXT_PUBLIC_BASE_PATH ?? '';
const mojibake = new RegExp(
  ['\\u0420\\u045f', '\\u0420\\u040e', '\\u0420\\u0459', '\\u0432\\u0402'].join('|')
);

test('native MyHub keeps its specialty contract across locales', async ({ page }) => {
  const sessionRequests: string[] = [];
  page.on('request', (request) => {
    if (request.url().includes('/auth/session-context')) sessionRequests.push(request.url());
  });
  await page.addInitScript(() => {
    if (!localStorage.getItem('myrehab_lang')) localStorage.setItem('myrehab_lang', 'en');
  });
  await enterWorkspace(page, "doctor", new RegExp(`${basePath}/dashboard/today$`));
  sessionRequests.length = 0;
  await page.goto(`${basePath}/dashboard/news`, { waitUntil: 'domcontentloaded' });

  await expect(page.getByRole('heading', { name: 'MyHub' })).toBeVisible();
  await expect(page.getByRole('region', { name: 'Professional specialty' })).toBeVisible();
  /* USER-ADDENDUM 2026-09-17 ADD-SPEC-005 (superseded clarification): MyHub no
     longer asks the doctor to "Confirm your specialty". A doctor with a recorded
     specialty gets the six sections; one without gets no feed at all. */
  const recorded = await page.getByText(/^(Verified|Pending verification)$/).first().isVisible().catch(() => false);
  if (recorded) {
    for (const name of ['Today', 'News', 'Board Exams', 'Clinical Cases', 'Congress & CME', 'Saved']) {
      await expect(page.getByRole('tab', { name })).toBeVisible();
    }
  } else {
    await expect(page.getByRole('region', { name: 'Professional specialty' })).toContainText('Not recorded');
    await expect(page.getByRole('note')).toContainText('Your specialty is not recorded yet');
    await expect(page.locator('[role="tab"]')).toHaveCount(0);
    await expect(page.locator('main')).not.toContainText(/confirm your specialty/i);
  }
  await expect(page.locator('main')).not.toContainText(/API|backend|fake/i);
  await expect
    .poll(() => sessionRequests.length, {
      message: 'the shared workspace session provider must be the only session authority'
    })
    .toBe(1);

  const locales = [
    ['en', 'Today', 'Professional specialty'],
    ['uz', 'Bugun', 'Kasbiy mutaxassislik'],
    ['ru', 'Сегодня', 'Профессиональная специальность'],
    ['uz-Cyrl', 'Бугун', 'Касбий мутахассислик']
  ] as const;
  for (const [locale, today, specialty] of locales) {
    await page.evaluate((value) => localStorage.setItem('myrehab_lang', value), locale);
    await page.reload({ waitUntil: 'domcontentloaded' });
    await expect(page.locator('html')).toHaveAttribute('lang', locale);
    if (recorded) await expect(page.getByRole('tab', { name: today })).toBeVisible();
    await expect(page.getByRole('region', { name: specialty })).toBeVisible();
    await expect(page.locator('main')).not.toContainText(mojibake);
  }

  const geometry = await page.evaluate(() => {
    const tabs = [...document.querySelectorAll<HTMLElement>('[role="tab"]')].map((tab) => {
      const rect = tab.getBoundingClientRect();
      return { left: rect.left, right: rect.right, height: rect.height };
    });
    const cards = [...document.querySelectorAll<HTMLElement>('.myhub-grid .workflow-card')].map(
      (card) => {
        const rect = card.getBoundingClientRect();
        return { left: rect.left, right: rect.right, width: rect.width };
      }
    );
    return {
      documentWidth: document.documentElement.scrollWidth,
      viewportWidth: window.innerWidth,
      tabs,
      cards
    };
  });

  expect(
    geometry.documentWidth,
    'MyHub must not create page-level horizontal overflow at this viewport'
  ).toBeLessThanOrEqual(geometry.viewportWidth);
  expect(geometry.tabs).toHaveLength(recorded ? 6 : 0);
  geometry.tabs.forEach((tab, index) => {
    expect(tab.height, `tab ${index + 1} must retain a usable pointer target`).toBeGreaterThanOrEqual(
      40
    );
    if (index > 0) {
      expect(
        tab.left,
        `tab ${index + 1} must not overlap or visually concatenate with the previous tab`
      ).toBeGreaterThan(geometry.tabs[index - 1].right);
    }
  });
  geometry.cards.forEach((card, index) => {
    expect(card.width, `card ${index + 1} must remain readable`).toBeGreaterThanOrEqual(256);
    expect(card.left, `card ${index + 1} must stay inside the viewport`).toBeGreaterThanOrEqual(0);
    expect(card.right, `card ${index + 1} must stay inside the viewport`).toBeLessThanOrEqual(
      geometry.viewportWidth
    );
  });
});
