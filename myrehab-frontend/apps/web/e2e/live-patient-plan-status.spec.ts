import { expect, test } from '@playwright/test';
import { LIVE_READ, LIVE_READ_SKIP_REASON, guardLiveReadOnly, liveReadSession, liveReadSessionSkipReason } from "./support/production-barrier";

/* LIVE probe against the deployed site. Production network barrier
   (e2e/support/production-barrier.ts): skipped unless the integrator names this
   run with UZCURE_LIVE_READ=1, and even then every non-GET request to a
   live host is aborted, so this probe can never sign in or write. The patient
   session is therefore read from an integrator-exported storageState file
   (UZCURE_LIVE_READ_SESSION_PATIENT); the probe never opens one itself. */
const session = LIVE_READ ? liveReadSession('patient') : undefined;
test.skip(!LIVE_READ, LIVE_READ_SKIP_REASON);
test.skip(LIVE_READ && !session, liveReadSessionSkipReason('patient'));
test.use({ storageState: session });
test.beforeEach(async ({ context }) => {
  await guardLiveReadOnly(context);
});

const cases = [
  ['en', 'Approved and delivered'],
  ['uz', 'Tasdiqlangan va yetkazilgan'],
  ['ru', 'Утверждён и доставлен'],
  ['uz-Cyrl', 'Тасдиқланган ва етказилган'],
] as const;

for (const [locale, expectedStatus] of cases) {
  test(`delivered patient plan states its status in ${locale}`, async ({ page }) => {
    test.setTimeout(45_000);
    await page.addInitScript(code => localStorage.setItem('myrehab_lang', code), locale);
    await page.goto('/dashboard/patient-plan?plan=7');
    await expect(page.locator('main [data-delivery-status]')).toBeVisible();
    await expect(page.locator('main [data-delivery-status]')).toHaveText(expectedStatus);
    await expect(page.locator('main').getByText('delivered', { exact: true })).toHaveCount(0);
    await expect(page.locator('main').getByText(expectedStatus, { exact: true })).toHaveCount(2);
  });
}
