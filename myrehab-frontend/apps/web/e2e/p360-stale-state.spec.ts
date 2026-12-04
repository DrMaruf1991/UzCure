/**
 * Regression barrier for T2 (SR-P360-STALE / fe:p360-stale-state-on-param-change).
 *
 * Root finding (trace_rows_p1.json): patient-chart-gate.tsx's load effect
 * never reset `state`/`selected`/`chart`/`plans` when `patientId` changed —
 * only an `active` flag guarded the LATER `setState('ready', ...)` calls.
 * Browser Back into /dashboard/patient-chart (a same-document `popstate`
 * intercepted by next/navigation's client router, which updates the URL
 * synchronously while this component's own effect has not yet re-run) kept
 * rendering the previously-viewed patient's name, alerts, meds and actionable
 * controls under the NEW (patient-less, "select a patient") URL until the
 * effect's own fetches resolved — measured up to 1.5s under CPU throttle, and
 * reproducible unthrottled too. A plain full-page `goto()` for each step does
 * NOT exercise this: it discards the React tree every time, so the test
 * below reaches the "select" state via `goto`, then the target patient via an
 * in-app `next/link` click (a soft, same-document navigation — the only kind
 * that keeps the component instance alive), then samples the DOM through a
 * real browser Back.
 *
 * Fixed by resetting state synchronously at the top of the render whenever
 * the effect's own key (patientId/lang/role) changes, and aborting the
 * previous patientId's in-flight requests.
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

/** True when Patient 360's chart header is showing this patient: its `ID` term's value is the id. */
function chartShowsPatient(patientId: string | null): boolean {
  return [...document.querySelectorAll('main [data-fact-label]')].some(
    (term) => term.textContent?.trim() === 'ID' && term.nextElementSibling?.textContent?.trim() === patientId,
  );
}

test('Patient 360 never renders a previous patient under the select-a-patient URL after Back (throttled CPU)', async ({ page }) => {
  test.setTimeout(60_000);
  await page.setViewportSize({ width: 1366, height: 768 });
  await signInAsDoctor(page);

  // Reach the "select a patient" state with a real document load — this is
  // the URL Back must land on, and the state the original defect never
  // cleanly restored.
  await page.goto('/dashboard/patient-chart');
  const patientLinks = page.locator('main a[href^="/dashboard/patient-chart?patient_id="]');
  // The roster loads asynchronously after the route's first paint; `.count()`
  // does not wait for it, so wait for the roster itself before reading it.
  await expect(patientLinks.first()).toBeVisible({ timeout: 15_000 });

  const href = await patientLinks.first().getAttribute('href');
  const patientId = new URL(href!, 'https://x.invalid').searchParams.get('patient_id');
  expect(patientId).toBeTruthy();

  // CPU-throttle AFTER reaching the select state (matching the mandate audit's
  // Chromebook-class repro) so the click below is a genuine soft navigation
  // under load, not an artifact of an already-slow initial page load.
  const client = await page.context().newCDPSession(page);
  await client.send('Emulation.setCPUThrottlingRate', { rate: 6 });

  // A same-document `next/link` click — the router keeps this component
  // instance alive, which is what makes the popstate defect below possible.
  await patientLinks.first().click();
  await expect.poll(() => page.evaluate(chartShowsPatient, patientId), { timeout: 30_000 }).toBe(true);

  // Real browser Back to the select-a-patient URL (no patient_id). Sample the
  // DOM on every frame through the transition: from the instant the URL no
  // longer names this patient, the chart must not still show them either.
  // Measured STRUCTURALLY: the chart header's ID value is this patient. A text
  // search for the id ("main text contains '1'") matched digits in dates and
  // counts on every screen, so it reported a stale chart on a build that has
  // none, and could miss one for other ids.
  const samplingDone = page.evaluate(async ([id, detect]) => {
    const shows = new Function('id', `return (${detect})(id);`) as (pid: string) => boolean;
    const samples: Array<{ urlHasPatient: boolean; contentHasPatient: boolean }> = [];
    const start = performance.now();
    while (performance.now() - start < 5000) {
      const urlHasPatient = new URLSearchParams(window.location.search).get('patient_id') === id;
      const contentHasPatient = shows(id);
      samples.push({ urlHasPatient, contentHasPatient });
      await new Promise((resolve) => requestAnimationFrame(resolve));
    }
    return samples;
  }, [patientId!, chartShowsPatient.toString()] as const);

  await page.goBack();
  await expect(page).toHaveURL(/\/dashboard\/patient-chart$/, { timeout: 15_000 });
  const staleSamples = await samplingDone;

  const staleAfterUrlChanged = staleSamples.filter((s) => !s.urlHasPatient && s.contentHasPatient);
  expect(
    staleAfterUrlChanged.length,
    `the chart kept showing patient ${patientId} for ${staleAfterUrlChanged.length} sampled frames after Back had already changed the URL to the select-a-patient state`,
  ).toBe(0);
});
