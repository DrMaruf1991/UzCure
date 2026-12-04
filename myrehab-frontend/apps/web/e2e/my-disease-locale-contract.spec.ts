import { expect, test } from '@playwright/test';

const basePath = process.env.NEXT_PUBLIC_BASE_PATH ?? '';

test('MyDisease requests the authoritative four-language locale', async ({ page }) => {
  await page.addInitScript(() => localStorage.setItem('myrehab_lang', 'uz-Cyrl'));
  await page.goto(`${basePath}/login`, { waitUntil: 'domcontentloaded' });
  // The passwordless entries are inline on the sign-in page, one named group,
  // each entry carrying its workspace key (workspace-role-access.tsx); the
  // key is the contract, since the labels are localized and this spec runs in
  // uz-Cyrl.
  const workspaces = page.locator('[data-workspace-roles]');
  await expect(workspaces).toBeVisible();
  await workspaces.locator('[data-workspace-role="patient"]').click();
  await expect(page).toHaveURL(new RegExp(`${basePath}/dashboard/patient-today$`));
  const educationRequest = page.waitForRequest((request) =>
    request.url().includes('/patient/education')
  );
  await page.goto(`${basePath}/dashboard/patient-mydisease`, { waitUntil: 'domcontentloaded' });
  await expect((await educationRequest).url()).toContain('lang=uz-Cyrl');
  await expect(page.locator('html')).toHaveAttribute('lang', 'uz-Cyrl');
});
