import { expect, test } from '@playwright/test';
import { LIVE_READ, LIVE_READ_SKIP_REASON, guardLiveReadOnly, liveReadSession, liveReadSessionSkipReason } from "./support/production-barrier";

/* LIVE probe against the deployed site. Production network barrier
   (e2e/support/production-barrier.ts): skipped unless the integrator names this
   run with UZCURE_LIVE_READ=1, and even then every non-GET request to a
   live host is aborted, so this probe can never sign in or write. The doctor
   session is therefore read from an integrator-exported storageState file
   (UZCURE_LIVE_READ_SESSION_DOCTOR); the probe never opens one itself. */
const session = LIVE_READ ? liveReadSession('doctor') : undefined;
test.skip(!LIVE_READ, LIVE_READ_SKIP_REASON);
test.skip(LIVE_READ && !session, liveReadSessionSkipReason('doctor'));
test.use({ storageState: session });
test.beforeEach(async ({ context }) => {
  await guardLiveReadOnly(context);
});

test('live Chrome today to inbox navigation completes', async ({ page }) => {
  test.setTimeout(45_000);
  const diagnostics: string[] = [];
  page.on('console', message => { if (message.type() === 'error') diagnostics.push(`console ${message.text()}`); });
  page.on('requestfailed', request => diagnostics.push(`failed ${request.url()} ${request.failure()?.errorText}`));
  page.on('response', response => {
    if (response.url().includes('/dashboard/inbox') || response.status() >= 400) {
      diagnostics.push(`response ${response.status()} ${response.url()}`);
    }
  });
  await page.goto('/dashboard/today');
  await expect(page.locator('[data-nav] [data-nav-link][href="/dashboard/inbox"]').first()).toBeVisible();
  await page.locator('[data-nav] [data-nav-link][href="/dashboard/inbox"]').first().click();
  try {
    await expect(page).toHaveURL(/\/dashboard\/inbox$/, { timeout: 10_000 });
    await expect(page.locator('main h1')).toBeVisible();
  } finally {
    console.log(JSON.stringify({ finalUrl: page.url(), diagnostics }));
  }
});
