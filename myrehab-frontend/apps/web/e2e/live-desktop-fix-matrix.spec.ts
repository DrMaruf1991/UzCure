import { expect, test, type Browser, type BrowserContext, type Page } from '@playwright/test';
import { LIVE_READ, LIVE_READ_SKIP_REASON, LIVE_SITE_PATTERN, guardLiveReadOnly, liveReadSession, liveReadSessionSkipReason, requireApiBase } from "./support/production-barrier";

/* LIVE probe against the deployed site. Production network barrier
   (e2e/support/production-barrier.ts): skipped unless the integrator names this
   run with UZCURE_LIVE_READ=1, and even then every non-GET request to the live
   host is aborted, so this probe can never sign in or write. Each role's
   session is an integrator-exported storageState file
   (UZCURE_LIVE_READ_SESSION_DOCTOR / _PATIENT / _CLINIC_ADMIN); the probe never
   opens one itself. */
type Role = 'doctor' | 'patient' | 'clinic_admin';
const ROLES: Role[] = ['doctor', 'patient', 'clinic_admin'];
const sessions = LIVE_READ ? Object.fromEntries(ROLES.map(role => [role, liveReadSession(role)])) as Record<Role, string | undefined> : ({} as Record<Role, string | undefined>);
const missingRole = ROLES.find(role => !sessions[role]);
test.skip(!LIVE_READ, LIVE_READ_SKIP_REASON);
test.skip(LIVE_READ && missingRole !== undefined, liveReadSessionSkipReason(missingRole ?? 'doctor'));

// This suite uses the real demo API. It never intercepts requests or mutates
// clinical records; deployed verification runs the same paths against UzCure.
const apiBase = requireApiBase();
const locales = [
  { code: 'en', audit: 'Doctor audit trail', progress: '7 days', trend: 'Stable', weeks: 'Weeks shown', delivered: 'Approved and delivered' },
  { code: 'uz', audit: 'Shifokor qarorlari tarixi', progress: '7 kun', trend: 'Barqaror', weeks: 'Koʻrsatilgan haftalar', delivered: 'Tasdiqlangan va yetkazilgan' },
  { code: 'ru', audit: 'История решений врача', progress: '7 дней', trend: 'Стабильно', weeks: 'Показано недель', delivered: 'Утверждён и доставлен' },
  { code: 'uz-Cyrl', audit: 'Шифокор қарорлари тарихи', progress: '7 кун', trend: 'Барқарор', weeks: 'Кўрсатилган ҳафталар', delivered: 'Тасдиқланган ва етказилган' },
] as const;
const widths = [1024, 1280, 1366, 1440, 1920];

const baseHost = (() => { try { return new URL(process.env.PLAYWRIGHT_BASE_URL ?? '').hostname; } catch { return ''; } })();

test.afterEach(async () => {
  // All locales deliberately use the same doctor record. Leave room in the
  // deployed per-user request window before the next locale starts; a burst
  // previously made its chart and monitoring calls return HTTP 429.
  if (LIVE_SITE_PATTERN.test(baseHost)) {
    await new Promise(resolve => setTimeout(resolve, 20_000));
  }
});

/** A page in the integrator-supplied read-only session for `role`. A probe
 *  never signs in: guardLiveReadOnly would (correctly) abort that POST. */
async function rolePage(browser: Browser, role: Role, lang: string, contexts: BrowserContext[]): Promise<Page> {
  const context = await browser.newContext({ storageState: sessions[role], viewport: { width: 1366, height: 768 } });
  contexts.push(context);
  await guardLiveReadOnly(context);
  await context.addInitScript(code => localStorage.setItem('myrehab_lang', code), lang);
  return context.newPage();
}

async function open(page: Page, route: string) {
  await page.goto(route, { waitUntil: 'domcontentloaded' });
  await expect(page.locator('html')).toHaveAttribute('lang', /^(en|uz|ru|uz-Cyrl)$/);
  await page.waitForFunction(() => !document.querySelector('main [aria-busy="true"], main[aria-busy="true"]'));
  await expect(page.locator('main')).toBeVisible();
}

async function assertDesktopFit(page: Page) {
  const layout = await page.evaluate(() => {
    const header = document.querySelector('[data-workspace-topbar]')?.getBoundingClientRect();
    const main = document.querySelector('main')?.getBoundingClientRect();
    return {
      overflow: document.documentElement.scrollWidth > document.documentElement.clientWidth,
      headerBottom: header?.bottom ?? null,
      mainTop: main?.top ?? null,
    };
  });
  expect.soft(layout.overflow, 'document must fit desktop viewport').toBe(false);
  expect(layout.headerBottom).not.toBeNull();
  expect(layout.mainTop).not.toBeNull();
  expect.soft(layout.headerBottom!, 'global controls must clear page content').toBeLessThanOrEqual(layout.mainTop! + 1);
}

for (const locale of locales) {
  test(`live-data desktop fix matrix in ${locale.code}`, async ({ browser }) => {
    test.setTimeout(360_000);
    const contexts: BrowserContext[] = [];
    try {
    let page = await rolePage(browser, 'doctor', locale.code, contexts);
    await page.goto('/');
    await expect(page.locator('html')).toHaveAttribute('lang', locale.code);
    if (locale.code === 'uz-Cyrl') {
      const descriptions = await page.locator('[data-pricing-plan] [data-plan-description]').allInnerTexts();
      expect(descriptions.length, 'the pricing plans were found').toBe(4);
      expect.soft(new Set(descriptions).size, 'each Cyrillic plan must have a distinct description').toBe(4);
    }

    await open(page, '/dashboard/audit');
    await expect.soft(page.getByRole('heading', { level: 1 })).toHaveText(locale.audit);
    await page.locator('[data-nav] [data-nav-link][href="/dashboard/news"]').first().click();
    const transition = await page.evaluate(() => ({
      path: location.pathname,
      pending: !!document.querySelector('[data-nav] [data-link-pending="true"]'),
    }));
    if (transition.path !== '/dashboard/news') {
      expect.soft(transition.pending, 'the clicked navigation link must state its pending condition').toBe(true);
    }
    await page.waitForURL('**/dashboard/news', { timeout: 15_000 });
    await page.waitForFunction(() => !document.querySelector('main [aria-busy="true"], main[aria-busy="true"]'));
    const firstJournal = page.locator('[data-myhub-grid] [data-myhub-item]').first();
    await expect(firstJournal).toBeVisible();
    await expect.soft(firstJournal).not.toContainText(/Date not recorded|Sana kiritilmagan|Дата не указана|Сана киритилмаган/);
    await open(page, '/dashboard/inbox?view=alerts');
    if (locale.code === 'uz-Cyrl') {
      await expect.soft(page.locator('main')).not.toContainText(/ruxsat darajasidan|videosiz|unverifiable clinical claims|clinical gaps disclosed|case obligations not covered/);
    }
    const matchingItems = await page.evaluate(async endpoint => {
      const response = await fetch(`${endpoint}/inbox/?limit=1`, { credentials: 'include' });
      if (!response.ok) throw new Error(`inbox feed ${response.status}`);
      return (await response.json()).total as number;
    }, apiBase);
    await expect.soft(page.locator('[data-inbox-counter="matching"]')).toHaveText(String(matchingItems));
    async function phoneLines() { return page.evaluate(() => {
      const value = document.querySelector('[data-term="phone"] [data-term-value]');
      if (!value?.textContent?.startsWith('+998')) return null;
      if (!value) return null;
      const range = document.createRange(); range.selectNodeContents(value);
      return new Set([...range.getClientRects()].map(rect => Math.round(rect.y))).size;
    }); }

    // Resize the same live page for each desktop width. Reloading every route
    // at every width previously generated enough clinical API calls to hit the
    // production per-user limit and falsely report empty Monitoring cards.
    await open(page, '/dashboard/patient-chart?patient_id=189');
    await expect(page.locator('[data-term="phone"] [data-term-value]').filter({ hasText: '+998' }).first()).toBeVisible();
    for (const width of widths) {
      await page.setViewportSize({ width, height: 768 });
      expect.soft(await phoneLines(), `phone wraps at ${width}px`).toBe(1);
    }
    await open(page, '/dashboard/mdt');
    for (const width of widths) {
      await page.setViewportSize({ width, height: 768 });
      await assertDesktopFit(page);
    }
    await open(page, '/dashboard/monitoring');
    await expect(page.locator('main [data-uz-metric-value]').first()).toBeVisible();
    for (const width of widths) {
      await page.setViewportSize({ width, height: 768 });
      await assertDesktopFit(page);
      const metricWidths = await page.locator('main [data-uz-metric-value]').evaluateAll(elements =>
        elements.map(element => element.getBoundingClientRect().width));
      expect(metricWidths.length).toBeGreaterThan(0);
      expect.soft(Math.min(...metricWidths), `monitoring metric width at ${width}px`).toBeGreaterThan(120);
    }

    page = await rolePage(browser, 'patient', locale.code, contexts);
    await open(page, '/dashboard/patient-plan?plan=7');
    await expect(page.locator('main [data-delivery-status]')).toHaveText(locale.delivered);
    await open(page, '/dashboard/patient-progress');
    await expect.soft(page.locator('main')).toContainText(locale.progress);
    await expect.soft(page.locator('main')).toContainText(locale.trend);
    if (locale.code !== 'en') await expect.soft(page.locator('main')).not.toContainText(/\b7 days\b|\bstable\b/);

    page = await rolePage(browser, 'clinic_admin', locale.code, contexts);
    await open(page, '/dashboard/clinic-reports');
    // clinic-reports moved off the legacy .dashboard-session-summary card (max-width:380px,
    // globals.css:560) onto OperationsRouteGate's full-width MetricTile summary strip
    // (SR-STATE-PRIMITIVES, mandate/roles f8a4083); the "Weeks shown" stat now renders
    // as a MetricTile inside main instead.
    await expect.soft(page.locator('main')).toContainText(locale.weeks);
    if (locale.code !== 'en') await expect.soft(page.locator('[data-table]')).not.toContainText(/\b(Jun|Jul|Aug|Sep)\b/);
    } finally {
      for (const context of contexts) await context.close();
    }
  });
}
