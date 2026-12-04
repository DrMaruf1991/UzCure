/* The acute-alert safety message (`intakeAcuteReviewBody`) is the doctor's only
 * explanation of what Generate does with a safety flag (rendered nowhere
 * else in the codebase). It must never be cut to a fragment readable only
 * by hovering a mouse (P3-T5 fix round 2 review). Checked directly on the
 * rendered title and body — a string match on the visible text would still
 * pass if the DOM held only the fragment before an ellipsis — at the same
 * five desktop viewports layout-contract.spec.ts uses, in all four
 * languages. */
import { expect, test, type Page } from '@playwright/test';

import { PATIENT_ID, ROSTER, SESSION } from './fixtures/rehab-generation';
import { API_GLOB, apiPath } from './support/local-api';

const basePath = process.env.NEXT_PUBLIC_BASE_PATH ?? '';

const VIEWPORTS = [
  { label: '1366x768 at 100 %', width: 1366, height: 657 },
  { label: '1366x768 at 125 % (Chromebook)', width: 1093, height: 526 },
  { label: '1536x864 at 100 %', width: 1536, height: 753 },
  { label: '1920x1080 at 100 %', width: 1920, height: 969 },
  { label: '1920x1080 at 150 %', width: 1280, height: 646 },
] as const;

const LANGS = ['en', 'ru', 'uz', 'uz-Cyrl'] as const;

/* One high-priority alert alone makes summariseRecord(...).acute true
 * (src/components/uz/intake-patient-record.ts: acuteAlerts > 0 ||
 * redFlags > 0); nothing else about the chart matters for this check. */
const ACUTE_CHART = {
  patient_id: PATIENT_ID,
  alerts: [{ id: 1, title: 'Blood pressure above range', body: '168/98 recorded', priority: 'high' }],
};

async function mockAcuteIntake(page: Page) {
  await page.route(API_GLOB, async (route) => {
    const path = apiPath(route.request().url());
    const method = route.request().method();
    const json = (body: unknown, status = 200) =>
      route.fulfill({ status, contentType: 'application/json', body: JSON.stringify(body) });
    if (path === '/auth/session-context') return json(SESSION);
    if (path === '/doctor-patient/my') return json(ROSTER);
    if (path.startsWith(`/doctor-patient/patient/${PATIENT_ID}/chart`)) return json(ACUTE_CHART);
    if (path === '/plans/jobs' && method === 'GET') return json({ items: [] });
    return json({}, 404);
  });
}

test.describe.configure({ mode: 'parallel' });

for (const vp of VIEWPORTS) {
  for (const lang of LANGS) {
    test(`the acute safety message is not clipped at ${vp.label} in ${lang}`, async ({ page }) => {
      await page.setViewportSize({ width: vp.width, height: vp.height });
      await page.addInitScript((value) => {
        try {
          localStorage.setItem('myrehab_lang', value);
        } catch {
          /* storage unavailable; the default language applies */
        }
      }, lang);
      await mockAcuteIntake(page);
      await page.goto(`${basePath}/dashboard/composer?patient_id=${PATIENT_ID}`, { waitUntil: 'domcontentloaded' });
      // The acute alert in the readiness card (was `.rg-stateline.rg-tone-danger`).
      const stateline = page.locator('[data-composer-readiness] [data-composer-acute]');
      await stateline.waitFor({ state: 'visible', timeout: 20_000 });

      const clip = await stateline.evaluate((el) => {
        const rect = (node: Element | null) =>
          node
            ? {
                scrollWidth: node.scrollWidth,
                clientWidth: node.clientWidth,
                scrollHeight: node.scrollHeight,
                clientHeight: node.clientHeight,
                text: node.textContent ?? '',
              }
            : null;
        // The kit Alert names its title and its body.
        return { title: rect(el.querySelector('[data-alert-title]')), body: rect(el.querySelector('[data-alert-body]')) };
      });

      expect(clip.title, `title element missing: ${JSON.stringify(clip)}`).toBeTruthy();
      expect(clip.body, `body element missing: ${JSON.stringify(clip)}`).toBeTruthy();
      // A one-line ellipsis (the round-1 bug) makes scrollWidth (the full
      // unwrapped line) far exceed clientWidth (the rendered column) —
      // that is exactly the fragment-not-sentence failure mode.
      expect(clip.title!.scrollWidth, `title clipped: ${JSON.stringify(clip.title)}`).toBeLessThanOrEqual(clip.title!.clientWidth + 1);
      expect(clip.title!.scrollHeight, `title clipped: ${JSON.stringify(clip.title)}`).toBeLessThanOrEqual(clip.title!.clientHeight + 1);
      expect(clip.body!.scrollWidth, `body clipped: ${JSON.stringify(clip.body)}`).toBeLessThanOrEqual(clip.body!.clientWidth + 1);
      expect(clip.body!.scrollHeight, `body clipped: ${JSON.stringify(clip.body)}`).toBeLessThanOrEqual(clip.body!.clientHeight + 1);
      // The full sentence (134-160 characters in every locale), not a
      // fragment ending before an ellipsis, is actually in the DOM.
      expect(clip.body!.text.length, `body text too short to be the full sentence: ${JSON.stringify(clip.body)}`).toBeGreaterThan(100);
    });
  }
}
