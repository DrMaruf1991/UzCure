import { expect, test } from '@playwright/test';

const accounts = JSON.parse(process.env.NEXT_PUBLIC_PREVIEW_DEMO_ACCOUNTS ?? '[]') as Array<{ role: string; phone: string; password: string }>;
test('all seven preview accounts fill the ordinary password sign-in form without a passwordless request', async ({ page }) => {
  expect(accounts).toHaveLength(7);
  const posts: Array<{ path: string; body: { phone: string; password: string } }> = [];
  await page.addInitScript(() => localStorage.setItem('uzcure.lang', 'en'));
  await page.route('**/api/**', async route => {
    if (route.request().method() === 'POST') posts.push({ path: new URL(route.request().url()).pathname, body: route.request().postDataJSON() });
    return route.fulfill({ status: route.request().method() === 'POST' ? 401 : 200, contentType: 'application/json', body: '{}' });
  });
  await page.goto('/login');
  await expect(page.locator('[data-demo-account]')).toHaveCount(7);
  await expect(page.locator('[data-workspace-roles]')).toHaveCount(0);
  for (const account of accounts) {
    await page.locator(`[data-demo-account="${account.role}"]`).click();
    expect(posts).toHaveLength(0);
    await expect(page.locator('#sign-in-form input[type="password"]')).toHaveValue(account.password);
    const phone = await page.locator('#sign-in-form input[autocomplete="tel"]').inputValue();
    expect('+998' + phone.replace(/\D/g, '')).toBe(account.phone);
  }
  await page.locator('[data-sign-in-submit]').click();
  await expect(page.locator('#sign-in-form').getByRole('alert')).toBeVisible();
  expect(posts).toHaveLength(1);
  expect(posts[0].path).toBe('/api/auth/login');
  expect(posts[0].body.phone.replace(/\s/g, '')).toBe(accounts[6].phone);
  expect(posts[0].body.password).toBe(accounts[6].password);
});

for (const language of ['en', 'ru', 'uz', 'uz-Cyrl']) {
  test(`seven preview accounts remain readable without overflow in ${language}`, async ({ page }) => {
    await page.addInitScript(lang => localStorage.setItem('uzcure.lang', lang), language);
    await page.route('**/api/**', route => route.fulfill({ contentType: 'application/json', body: '{}' }));
    await page.setViewportSize({ width: 1024, height: 820 });
    await page.goto('/login');
    await expect(page.locator('[data-demo-account]')).toHaveCount(7);
    for (const account of accounts) await expect(page.locator(`[data-demo-account="${account.role}"]`)).toContainText(account.password);
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);
  });
}
