import { expect, test } from '@playwright/test';
const apiBase = process.env.NEXT_PUBLIC_API_BASE_URL!.replace(/\/$/, '');
for (const capability of [true, false, 'true', null]) {
  test(`administrator entry requires boolean capability: ${JSON.stringify(capability)}`, async ({ page }) => {
    await page.route(`${apiBase}/public/client-config`, route => route.fulfill({
      contentType: 'application/json', body: JSON.stringify({ workspace_system_admin_access_enabled: capability }),
    }));
    const requests: unknown[] = [];
    await page.route(`${apiBase}/auth/workspace-access`, async route => {
      requests.push(route.request().postDataJSON());
      // Exercise the button's request without creating a real privileged session.
      await route.fulfill({ status: 503, contentType: 'application/json', body: '{}' });
    });
    await page.goto('/login', { waitUntil: 'domcontentloaded' });
    const entries = page.locator('[data-workspace-roles] [data-workspace-role]');
    const admin = page.locator('[data-workspace-role="system_admin"]');
    await expect(entries).toHaveCount(capability === true ? 7 : 6);
    if (capability === true) {
      await expect(admin).toHaveAccessibleName('System administrator');
      await admin.click();
      await expect.poll(() => requests).toEqual([{ role: 'system_admin' }]);
      await expect(page.getByRole('alert').filter({ hasText: 'That workspace is currently unavailable.' })).toBeVisible();
    } else {
      await expect(admin).toHaveCount(0);
      expect(requests).toEqual([]);
    }
  });
}
