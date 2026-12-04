/**
 * Regression barrier for T3 (SR-SHELL-CHROME, SR-SHELL-BREAKPOINT).
 *
 * Root findings this guards against (trace_rows_p1.json):
 *   shell:session-gated-chrome — every desktop rail click was a full document
 *     reload (native <a>), remounting SessionProvider and showing zero nav
 *     links for ~320ms, then shifting the header 44px when the sign-out
 *     control appeared. Fixed by a same-document Link with a navigation
 *     watchdog (app-shell.tsx) plus a SessionProvider mounted once at
 *     app/dashboard/layout.tsx that survives client-side navigation.
 *   shell:nav-pending-sronly-overflow / shell:breakpoint (w3/z3) — the
 *     sr-only "Opening page" status span had no positioned ancestor inside
 *     the compact nav's overflow-x:auto strip, so it escaped the strip's
 *     clipping and grew document.scrollWidth past the viewport below the
 *     1024px desktop breakpoint (911x512 = 1366@150%, and 390px wide).
 */
import { expect, test, type Page } from '@playwright/test';
import { requireApiBase } from "./support/production-barrier";

const apiBase = requireApiBase();

async function signInAsDoctor(page: Page) {
  await page.goto('/login');
  const status = await page.evaluate(async (base) => {
    const response = await fetch(`${base}/auth/workspace-access`, {
      method: 'POST',
      credentials: 'include',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ role: 'doctor' }),
    });
    return response.status;
  }, apiBase);
  expect(status).toBe(200);
}

const NARROW_VIEWPORTS = [
  { label: '1366@150% (911x512)', width: 911, height: 512, deviceScaleFactor: 1.5 },
  { label: '1366@125% (1093x614)', width: 1093, height: 614, deviceScaleFactor: 1.25 },
  { label: 'mobile 390x844', width: 390, height: 844, deviceScaleFactor: 2 },
] as const;

const OVERFLOW_PAGES = ['/dashboard/today', '/dashboard/inbox', '/dashboard/mdt', '/dashboard/patients'];

// All 9 doctor destinations (nav.ts doctorNav) — used by the compact-strip
// mount wait below and by the 1366@150% reachability test. DD-3 removed
// "Patient chart" as a global sidebar destination (it stays reachable from
// Patients and by deep link, see nav.ts), which is why this is 9 and not the
// 10 the earlier round shipped.
const DOCTOR_NAV_COUNT = 9;

for (const viewport of NARROW_VIEWPORTS) {
  test(`no document horizontal overflow at ${viewport.label}`, async ({ browser }) => {
    test.setTimeout(60_000);
    const context = await browser.newContext({
      viewport: { width: viewport.width, height: viewport.height },
      deviceScaleFactor: viewport.deviceScaleFactor,
    });
    const page = await context.newPage();
    await signInAsDoctor(page);
    for (const path of OVERFLOW_PAGES) {
      await page.goto(path);
      await expect(page.locator('main h1').first()).toBeVisible();
      // Below the desktop breakpoint the navigation lives in a drawer
      // (Align UI: desktop sidebar → mobile drawer). Its trigger turns
      // visible once the session role is known, and the rail's links are in
      // the DOM from then on; waiting for both is what makes this measure a
      // page WITH its navigation rather than one still loading.
      await expect(page.getByRole('button', { name: 'Open menu' })).toBeVisible();
      await expect(page.locator('[data-sidebar-rail] [data-nav-link]')).toHaveCount(DOCTOR_NAV_COUNT);
      const metrics = await page.evaluate(() => {
        // Every sr-only NavPendingHint span must stay inside the clipping box
        // of the link it belongs to (the element class the root finding
        // named). This is deliberately relative to the LINK, not the
        // viewport: a link further along the strip's own overflow-x:auto
        // scroller is legitimately positioned beyond the visible viewport —
        // that is what "scroll to reach it" means — and is not the escape
        // this barrier exists to catch. The pre-fix defect was the status
        // span breaking out of its link's clipping via the initial
        // containing block (no `relative` on the link), which this measures
        // directly instead of conflating it with ordinary horizontal scroll.
        const escapees = [...document.querySelectorAll('[data-nav-pending]')]
          .map((slot) => {
            const link = slot.closest('[data-nav-link]');
            if (!link) return null;
            const slotRect = slot.getBoundingClientRect();
            const linkRect = link.getBoundingClientRect();
            return Math.round(slotRect.right - linkRect.right);
          })
          .filter((overshoot): overshoot is number => overshoot !== null);
        return {
          scrollWidth: document.documentElement.scrollWidth,
          clientWidth: document.documentElement.clientWidth,
          escapees,
        };
      });
      expect(metrics.scrollWidth, `${path} at ${viewport.label}: scrollWidth ${metrics.scrollWidth} > clientWidth ${metrics.clientWidth}`).toBeLessThanOrEqual(metrics.clientWidth);
      for (const overshoot of metrics.escapees) {
        expect(overshoot, `${path} at ${viewport.label}: a nav status span breaks out of its link's box by ${overshoot}px`).toBeLessThanOrEqual(2);
      }
    }
    await context.close();
  });
}

test('desktop rail navigation is same-document, the rail is never empty, and there is no header layout shift', async ({ page }) => {
  test.setTimeout(45_000);
  await page.setViewportSize({ width: 1366, height: 768 });

  // Layout-shift observer armed BEFORE sign-in, so it also catches the
  // header's own first-paint shift (the sign-out control's slot resolving
  // from "reserved but invisible" to "shown", per app-shell.tsx:277-289).
  await page.addInitScript(() => {
    (window as unknown as { __cls: number }).__cls = 0;
    try {
      new PerformanceObserver((list) => {
        for (const entry of list.getEntries() as unknown as { hadRecentInput: boolean; value: number }[]) {
          if (!entry.hadRecentInput) (window as unknown as { __cls: number }).__cls += entry.value;
        }
      }).observe({ type: 'layout-shift', buffered: true });
    } catch {
      /* layout-shift unsupported in this engine; not exercised on Chromium CI */
    }
  });

  await signInAsDoctor(page);
  await page.goto('/dashboard/today');
  await expect(page.locator('[data-sidebar-rail] [data-nav-link]').first()).toBeVisible();
  await page.waitForTimeout(500); // let the session settle and any shift register

  const clsAfterLoad = await page.evaluate(() => (window as unknown as { __cls: number }).__cls);
  expect(clsAfterLoad, 'the workspace header shifted after first paint (shell:session-gated-chrome)').toBe(0);

  // A marker on `window` only a full document reload would clear. A
  // same-document (client router) navigation preserves the JS realm; the
  // pre-fix native <a> on the desktop rail did not.
  await page.evaluate(() => { (window as unknown as { __shellProbe?: boolean }).__shellProbe = true; });

  const railLinksBeforeClick = await page.locator('[data-sidebar-rail] [data-nav-link]').count();
  expect(railLinksBeforeClick).toBe(DOCTOR_NAV_COUNT);

  await page.locator('[data-sidebar-rail] [data-nav-link][href="/dashboard/patients"]').click();
  await expect(page).toHaveURL(/\/dashboard\/patients$/, { timeout: 10_000 });
  await expect(page.locator('main h1').first()).toBeVisible();

  const markerSurvived = await page.evaluate(() => (window as unknown as { __shellProbe?: boolean }).__shellProbe === true);
  expect(markerSurvived, 'the desktop rail click reloaded the document instead of navigating in place (shell:session-gated-chrome)').toBe(true);

  // The rail must be populated on arrival — not empty while a fresh
  // /auth/session-context resolves, and not partial — because SessionProvider
  // now persists across this navigation (app/dashboard/layout.tsx) instead of
  // remounting per WorkspaceShell.
  const railLinksAfterClick = await page.locator('[data-sidebar-rail] [data-nav-link]').count();
  expect(railLinksAfterClick, `${DOCTOR_NAV_COUNT} rail links must be present at first paint of the destination route`).toBe(DOCTOR_NAV_COUNT);

  const clsAfterClick = await page.evaluate(() => (window as unknown as { __cls: number }).__cls);
  expect(clsAfterClick, 'a same-document rail navigation shifted the header (shell:session-gated-chrome)').toBe(0);
});

for (const path of ['/dashboard/today', '/dashboard/inbox']) {
  test(`a focused element is never obscured by the sticky top bar (real Shift+Tab traversal, ${path})`, async ({ page }) => {
    test.setTimeout(30_000);
    await page.setViewportSize({ width: 1366, height: 768 });
    await signInAsDoctor(page);
    await page.goto(path);
    await expect(page.locator('main h1').first()).toBeVisible();
    // Wait past the loading skeleton (aria-busy) — it has no focusable
    // controls at all, so traversing while it is still up would tab straight
    // through the chrome and back to the skip link, checking nothing inside
    // <main>.
    await expect(page.locator('main [aria-busy="true"]')).toHaveCount(0, { timeout: 15_000 });

    // Focus the LAST focusable control in <main> first, then walk UP with
    // Shift+Tab. A forward Tab from the top of the page can never exercise
    // `scroll-padding-top`: nothing above the viewport has to scroll up
    // under the header. Starting from the bottom and going backward is what
    // reaches controls that sit below the fold and forces the browser to
    // scroll them up toward the header — the exact case scroll-padding-top
    // exists to correct. Not scrollIntoViewIfNeeded()+focus(): the browser's
    // own "scroll a newly-focused element into view" behavior IS the
    // mechanism under test, and pre-scrolling before focusing would make the
    // overlap check read zero on both the broken and fixed build.
    // Verified discriminating (tmp/probe/focus.mjs) on the pre-fix cc4b378
    // build: /dashboard/today has 2 of 15 reached Shift+Tab stops covered by
    // the header (worst 40px) and /dashboard/inbox has 1 of 24 covered
    // (14px); this build has 0 covered on both routes.
    await page.evaluate(() => {
      const focusables = [...document.querySelectorAll<HTMLElement>('main a[href], main button, main input, main select, main textarea')].filter(
        (el) => el.offsetParent !== null,
      );
      focusables[focusables.length - 1]?.focus();
    });
    const checked: number[] = [];
    for (let i = 0; i < 40; i += 1) {
      await page.keyboard.press('Shift+Tab');
      const result = await page.evaluate(() => {
        const active = document.activeElement as HTMLElement | null;
        const header = document.querySelector('[data-workspace-topbar]') as HTMLElement | null;
        if (!active || !header || !document.querySelector('main')?.contains(active)) return null;
        const a = active.getBoundingClientRect();
        const h = header.getBoundingClientRect();
        const ix = Math.min(a.right, h.right) - Math.max(a.left, h.left);
        const iy = Math.min(a.bottom, h.bottom) - Math.max(a.top, h.top);
        return { overlap: ix > 2 && iy > 2 ? Math.min(ix, iy) : 0, top: a.top };
      });
      if (result === null) continue;
      checked.push(checked.length);
      expect(result.overlap, `Shift+Tab stop #${i} inside <main> is covered by the sticky header by ${result.overlap}px (top=${result.top})`).toBe(0);
    }
    expect(checked.length, 'no focusable control inside <main> was reached to check').toBeGreaterThan(0);
  });
}

test(`all ${DOCTOR_NAV_COUNT} destinations are reachable at 1366@150% (911x512)`, async ({ browser }) => {
  test.setTimeout(45_000);
  const context = await browser.newContext({ viewport: { width: 911, height: 512 }, deviceScaleFactor: 1.5 });
  const page = await context.newPage();
  await signInAsDoctor(page);
  await page.goto('/dashboard/today');
  // Below the desktop breakpoint the destinations are in the navigation
  // drawer; every one of them must be reachable from it.
  await page.getByRole('button', { name: 'Open menu' }).click();
  const drawer = page.getByRole('dialog');
  await expect(drawer.locator('[data-nav] [data-nav-link]')).toHaveCount(DOCTOR_NAV_COUNT);
  const links = drawer.locator('[data-nav] [data-nav-link]');
  for (let i = 0; i < DOCTOR_NAV_COUNT; i += 1) {
    const link = links.nth(i);
    // The drawer body scrolls when the list is taller than a short viewport:
    // scrolling a destination into view must land on a visible element.
    await link.scrollIntoViewIfNeeded();
    await expect(link).toBeVisible();
    const box = await link.boundingBox();
    expect(box, `destination #${i} has no layout box after scrolling into view`).not.toBeNull();
  }
  await context.close();
});

test('DD-3: Patient 360 highlights "Patients" in the rail, and no "Patient chart" item exists', async ({ page }) => {
  test.setTimeout(30_000);
  await page.setViewportSize({ width: 1366, height: 768 });
  await signInAsDoctor(page);
  await page.goto('/dashboard/patients');
  await expect(page.locator('[data-sidebar-rail] [data-nav-link]')).toHaveCount(DOCTOR_NAV_COUNT);
  // DD-3: Patient 360 has no sidebar item of its own; it is reached from a
  // Patients row link, and the rail must highlight "Patients" while on it.
  expect(await page.locator('[data-sidebar-rail] [data-nav-link]', { hasText: 'Patient chart' }).count()).toBe(0);
  const chartLink = page.locator('main a[href^="/dashboard/patient-chart?patient_id="]').first();
  await expect(chartLink).toBeVisible({ timeout: 15_000 });
  await chartLink.click();
  await expect(page).toHaveURL(/\/dashboard\/patient-chart\?patient_id=\d+/, { timeout: 10_000 });
  await expect(page.locator('[data-sidebar-rail] [data-nav-link]')).toHaveCount(DOCTOR_NAV_COUNT);
  await expect(page.locator('[data-sidebar-rail] [data-nav-link][href="/dashboard/patients"]')).toHaveAttribute('aria-current', 'page');
});

const METRIC_LOCALES = ['en', 'ru', 'uz', 'uz-Cyrl'] as const;
const METRIC_VIEWPORTS = [
  { width: 1366, height: 768 },
  { width: 911, height: 512 },
  { width: 390, height: 844 },
] as const;

for (const lang of METRIC_LOCALES) {
  for (const viewport of METRIC_VIEWPORTS) {
    test(`MetricTile labels wrap, never truncate with ellipsis (SR-DESIGN-PRIMITIVES, ${lang}, ${viewport.width}x${viewport.height})`, async ({ browser }) => {
      test.setTimeout(30_000);
      const context = await browser.newContext({ viewport: { width: viewport.width, height: viewport.height } });
      const page = await context.newPage();
      await page.addInitScript((language) => localStorage.setItem('myrehab_lang', language), lang);
      await signInAsDoctor(page);
      await page.goto('/dashboard/today');
      await expect(page.locator('main [aria-busy="true"]')).toHaveCount(0, { timeout: 15_000 });
      const labels = page.locator('[data-uz-metric-label]');
      const count = await labels.count();
      expect(count, 'no MetricTile labels found to check').toBeGreaterThan(0);
      for (let i = 0; i < count; i += 1) {
        const label = labels.nth(i);
        const metrics = await label.evaluate((el) => ({
          textOverflow: getComputedStyle(el).textOverflow,
          overflowsBox: el.scrollWidth > el.clientWidth + 1,
        }));
        expect(metrics.textOverflow, 'a KPI label truncates with an ellipsis instead of wrapping').not.toBe('ellipsis');
        expect(metrics.overflowsBox, 'a KPI label overflows its own box instead of wrapping onto another line').toBe(false);
      }
      const docWidth = await page.evaluate(() => ({ scrollWidth: document.documentElement.scrollWidth, clientWidth: document.documentElement.clientWidth }));
      expect(docWidth.scrollWidth, 'a KPI label pushed the document wider than the viewport').toBeLessThanOrEqual(docWidth.clientWidth);
      await context.close();
    });
  }
}

const TITLE_LOCALES = ['en', 'ru', 'uz', 'uz-Cyrl'] as const;
const TITLE_VIEWPORTS = [
  { width: 1366, height: 768 },
  { width: 911, height: 512 },
] as const;

for (const path of ['/dashboard/composer', '/dashboard/mdt']) {
  for (const lang of TITLE_LOCALES) {
    for (const viewport of TITLE_VIEWPORTS) {
      test(`visible page title on a hidden-header route (${path}, ${lang}, ${viewport.width}x${viewport.height})`, async ({ browser }) => {
        test.setTimeout(30_000);
        const context = await browser.newContext({ viewport: { width: viewport.width, height: viewport.height } });
        const page = await context.newPage();
        await page.addInitScript((language) => localStorage.setItem('myrehab_lang', language), lang);
        await signInAsDoctor(page);
        await page.goto(path);
        const title = page.locator('#uz-route-title');
        await expect(title).toBeAttached({ timeout: 15_000 });
        const metrics = await title.evaluate((el) => {
          const style = getComputedStyle(el);
          const rect = el.getBoundingClientRect();
          return {
            height: rect.height,
            fontSize: style.fontSize,
            visuallyHidden: style.position === 'absolute' && parseFloat(style.width) <= 1 && parseFloat(style.height) <= 1,
          };
        });
        expect(metrics.visuallyHidden, `${path} title is visually hidden (sr-only) instead of shown`).toBe(false);
        expect(metrics.height, `${path} title rendered with height ${metrics.height} (${lang}, ${viewport.width}x${viewport.height})`).toBeGreaterThan(10);
        // .uz-app h1 type scale (uzcure-theme.css): 1.5rem = 24px at >=640px.
        expect(metrics.fontSize, `${path} title font-size is ${metrics.fontSize}, not the shell's h1 scale`).toBe('24px');
        await context.close();
      });
    }
  }
}

test.describe('navigation watchdog regressions', () => {
  test('Brand click to /dashboard is not force-reloaded after the redirect it causes', async ({ page }) => {
    test.setTimeout(20_000);
    await page.setViewportSize({ width: 1366, height: 768 });
    await signInAsDoctor(page);
    await page.goto('/dashboard/inbox');
    await expect(page.locator('main h1').first()).toBeVisible();
    await page.evaluate(() => { (window as unknown as { __shellProbe?: boolean }).__shellProbe = true; });

    await page.locator('[data-sidebar-rail] [href="/dashboard"]').first().click();
    // DashboardGate immediately redirects an authorised doctor to /today.
    await expect(page).toHaveURL(/\/dashboard\/today$/, { timeout: 10_000 });

    // Outlive NAV_WATCHDOG_MS (4s) by a margin, then confirm the JS realm
    // (and therefore the URL) never got clobbered by a spurious full reload.
    await page.waitForTimeout(5_500);
    await expect(page).toHaveURL(/\/dashboard\/today$/);
    const markerSurvived = await page.evaluate(() => (window as unknown as { __shellProbe?: boolean }).__shellProbe === true);
    expect(markerSurvived, 'Brand -> /dashboard -> (redirect to /today) was force-reloaded by the stale watchdog').toBe(true);
  });

  test('clicking rail item A then B within the watchdog window keeps B, not A', async ({ page }) => {
    test.setTimeout(20_000);
    await page.setViewportSize({ width: 1366, height: 768 });
    await signInAsDoctor(page);
    await page.goto('/dashboard/today');
    await expect(page.locator('main h1').first()).toBeVisible();
    await page.evaluate(() => { (window as unknown as { __shellProbe?: boolean }).__shellProbe = true; });

    await page.locator('[data-sidebar-rail] [data-nav-link][href="/dashboard/patients"]').click();
    await expect(page).toHaveURL(/\/dashboard\/patients$/, { timeout: 10_000 });
    await page.locator('[data-sidebar-rail] [data-nav-link][href="/dashboard/inbox"]').click();
    await expect(page).toHaveURL(/\/dashboard\/inbox$/, { timeout: 10_000 });

    // Outlive A's watchdog window; it must not throw the tab back to /patients.
    await page.waitForTimeout(5_500);
    await expect(page).toHaveURL(/\/dashboard\/inbox$/);
    const markerSurvived = await page.evaluate(() => (window as unknown as { __shellProbe?: boolean }).__shellProbe === true);
    expect(markerSurvived, "A's stale watchdog force-reloaded the tab back onto A after B had already landed").toBe(true);
  });

  test('Ctrl+click on a rail link opens a new tab and never navigates the current one', async ({ page, context }) => {
    test.setTimeout(20_000);
    await page.setViewportSize({ width: 1366, height: 768 });
    await signInAsDoctor(page);
    await page.goto('/dashboard/today');
    await expect(page.locator('main h1').first()).toBeVisible();
    await page.evaluate(() => { (window as unknown as { __shellProbe?: boolean }).__shellProbe = true; });

    const [popup] = await Promise.all([
      context.waitForEvent('page'),
      page.locator('[data-sidebar-rail] [data-nav-link][href="/dashboard/mdt"]').click({ modifiers: ['Control'] }),
    ]);
    await popup.waitForLoadState('domcontentloaded');
    expect(popup.url()).toContain('/dashboard/mdt');

    // Outlive the watchdog window; the CURRENT tab must still be untouched.
    await page.waitForTimeout(5_500);
    await expect(page).toHaveURL(/\/dashboard\/today$/);
    const markerSurvived = await page.evaluate(() => (window as unknown as { __shellProbe?: boolean }).__shellProbe === true);
    expect(markerSurvived, 'Ctrl+click also force-reloaded the current tab onto the rail href').toBe(true);
    await popup.close();
  });

  test('clicking the already-active rail item never force-reloads, and text typed afterward survives', async ({ page }) => {
    test.setTimeout(20_000);
    await page.setViewportSize({ width: 1366, height: 768 });
    await signInAsDoctor(page);
    await page.goto('/dashboard/patients');
    await expect(page.locator('main h1').first()).toBeVisible();
    await page.evaluate(() => { (window as unknown as { __shellProbe?: boolean }).__shellProbe = true; });

    // A click on the item that is ALREADY the active page's href is not a
    // navigation at all — nothing will ever move — so this must never arm a
    // reload in the first place (rereview probe tmp/probe/wd2.mjs case 1).
    await page.locator('[data-sidebar-rail] [data-nav-link][href="/dashboard/patients"]').click();
    await page.waitForTimeout(1_000);
    // Type into a synthetic input the instant after the click: a same-
    // document click preserves it forever; a full document reload (the
    // regression) would wipe it out the moment the reload lands, well before
    // the watchdog window elapses.
    await page.evaluate(() => {
      const input = document.createElement('input');
      input.id = '__probeInput';
      document.body.appendChild(input);
      input.focus();
    });
    await page.locator('#__probeInput').fill('draft-text');

    await page.waitForTimeout(5_500); // outlive NAV_WATCHDOG_MS (4s)
    await expect(page).toHaveURL(/\/dashboard\/patients$/);
    const markerSurvived = await page.evaluate(() => (window as unknown as { __shellProbe?: boolean }).__shellProbe === true);
    expect(markerSurvived, 'clicking the active rail item force-reloaded the document').toBe(true);
    const inputValue = await page.locator('#__probeInput').inputValue().catch(() => '');
    expect(inputValue, 'a delayed spurious reload destroyed text typed after clicking the active rail item').toBe('draft-text');
  });

  test('navigating away from a URL with a query string that shares the target pathname is not force-reloaded', async ({ page }) => {
    test.setTimeout(20_000);
    await page.setViewportSize({ width: 1366, height: 768 });
    await signInAsDoctor(page);
    // The current URL's pathname equals the rail item's own href pathname,
    // but the search differs (?probe=1 vs none) — a pathname-only compare at
    // fire time cannot tell this apart from "never moved" and force-reloads
    // after the navigation (which clears the query) already succeeded
    // (rereview probe tmp/probe/wd2.mjs case 2, generalised beyond the now-
    // removed global "Patient chart" destination that originally surfaced it).
    await page.goto('/dashboard/inbox?probe=1');
    await expect(page.locator('main h1').first()).toBeVisible();
    await page.evaluate(() => { (window as unknown as { __shellProbe?: boolean }).__shellProbe = true; });

    await page.locator('[data-sidebar-rail] [data-nav-link][href="/dashboard/inbox"]').click();
    await expect(page).toHaveURL(/\/dashboard\/inbox$/, { timeout: 10_000 });

    await page.waitForTimeout(5_500); // outlive NAV_WATCHDOG_MS (4s)
    await expect(page).toHaveURL(/\/dashboard\/inbox$/);
    const markerSurvived = await page.evaluate(() => (window as unknown as { __shellProbe?: boolean }).__shellProbe === true);
    expect(markerSurvived, 'a same-pathname, different-search navigation was force-reloaded after it already succeeded').toBe(true);
  });
});
