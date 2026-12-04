import { expect, test } from '@playwright/test';
import { RUN_JOB, runningJob, mockRehabApi } from './fixtures/rehab-generation';
import en from '../src/locales/en.json';
import ru from '../src/locales/ru.json';
import uz from '../src/locales/uz.json';
import uzCyrl from '../src/locales/uz-Cyrl.json';

const LOCALES: Record<string, Record<string, string>> = { en, ru, uz, 'uz-Cyrl': uzCyrl };

// Job 88d03c7e, actual Chrome 1280x617: the 501px progress panel clipped
// its entire elapsed/timing footer at y=576, below its y=533 bottom edge.
// DOM presence and page-viewport intersection alone missed this ancestor clip.
const recordedTimeline = [
  { stage: 'assess_patient_context', state: 'complete', started_at: '2026-09-09T15:12:24.843112Z', ended_at: '2026-09-09T15:13:28.651507Z', seconds: 63.77, calls: 1 },
  { stage: 'author_grounded_rehabilitation_plan', state: 'complete', started_at: '2026-09-09T15:13:47.713993Z', ended_at: '2026-09-09T15:16:53.451688Z', seconds: 185.67, calls: 1 },
  { stage: 'verify_complete_artifact', state: 'complete', started_at: '2026-09-09T15:16:53.915408Z', ended_at: '2026-09-09T15:18:50.020042Z', seconds: 116.08, calls: 1 },
  { stage: 'repair_rejected_artifact_paths', state: 'running', started_at: '2026-09-09T15:18:50.471047Z', ended_at: null, seconds: null, calls: 1 },
];

for (const [width, height] of [[1280, 617], [911, 512], [1366, 768], [1365, 768], [1440, 900], [1280, 800], [1180, 720], [1536, 864], [1600, 900], [1920, 1080]]) {
  for (const lang of ['en', 'ru', 'uz', 'uz-Cyrl']) {
    test(`live timing remains inside the panel at ${width}x${height} in ${lang}`, async ({ page }, testInfo) => {
      await page.setViewportSize({ width, height });
      await page.clock.setFixedTime(new Date('2026-09-09T15:19:00Z'));
      await page.addInitScript((language) => localStorage.setItem('myrehab_lang', language), lang);
      await mockRehabApi(page, { job: runningJob('repair_rejected_artifact_paths', {
        stage_timeline: recordedTimeline,
        created_at: '2026-09-09T15:12:23.193560Z', started_at: '2026-09-09T15:12:23.698880Z',
      }) });
      await page.goto(`/dashboard/composer?job_id=${RUN_JOB}`);
      /* Read against the rebuilt progress screen (8c863cd1, 9134b069): the
         progress panel carries the title, the patient line, the dial and its
         clock; the stages, with each phase's time, moved to the composer's
         rail. The retired layout's spacing between a top bar, the instrument
         and a milestone row has no counterpart; what stays is the intent:
         everything inside its container, the dial and clock in view, no dead
         space, and every phase name written out. */
      const times = page.locator('[data-progression-phases] [data-phase-time]');
      await expect(times).toHaveCount(3);
      // This record carries a call timeline only. A call-only record cannot
      // establish a clinical wall duration (4c8b5897), so each phase says so
      // rather than printing a sum of provider calls; the clinical clock is
      // proven on a clinical-stage record in reference-plan-design.spec.ts.
      const unrecorded = LOCALES[lang]['prog.times.unrecorded'];
      await expect(times).toHaveText([unrecorded, unrecorded, unrecorded]);
      // Only identity belongs in the non-translatable patient strip. The
      // source chart diagnosis has its own language and remains in the case
      // and plan; it must not appear as an untranslated progress UI label.
      await expect(page.locator('[data-progression-patient]')).toContainText('Dilshod Karimov');
      await expect(page.locator('[data-progression-patient]')).not.toContainText('Post-stroke gait rehabilitation');
      /* Inside its container: within the box, or, for a container that
         scrolls by design (the composer rail scrolls from xl), within what
         scrolling it reaches. */
      const inside = async (container: string, parts: string[]) =>
        page.locator(container).evaluate((panel, selectors) => {
          const parent = panel.getBoundingClientRect();
          const scrolls = ['auto', 'scroll'].includes(getComputedStyle(panel).overflowY);
          const reach = scrolls ? panel.scrollHeight - panel.clientHeight - panel.scrollTop : 0;
          return selectors.flatMap((selector) => [...panel.querySelectorAll(selector)].map((element) => {
            const rect = element.getBoundingClientRect();
            return { part: selector, top: rect.top - parent.top + panel.scrollTop, bottom: rect.bottom - parent.bottom - reach, left: rect.left - parent.left, right: rect.right - parent.right };
          }));
        }, parts);
      const boxes = [
        ...(await inside('[data-screen="progress"]', ['#gen-progress-title', '[data-progression-patient]', '[data-progression-instrument]', '[data-rg-clock]'])),
        ...(await inside('[data-composer-rail]', ['[data-progression-phases]', '[data-phase-time]'])),
      ];
      expect(boxes.length, 'every part of the live screen was found').toBeGreaterThanOrEqual(6);
      for (const box of boxes) {
        expect(box.top, JSON.stringify(box)).toBeGreaterThanOrEqual(0);
        expect(box.bottom, JSON.stringify(box)).toBeLessThanOrEqual(0.5);
        expect(box.left, JSON.stringify(box)).toBeGreaterThanOrEqual(0);
        expect(box.right, JSON.stringify(box)).toBeLessThanOrEqual(0.5);
      }
      await expect(page.locator('[data-rg-clock]')).toBeInViewport({ ratio: 1 });
      await expect(page.locator('[data-generation-dial]')).toBeInViewport({ ratio: 1 });
      /* No dead space: between the title, the patient line and the dial no
         vertical gap exceeds 48px (the retired layout's own ceiling). */
      const gaps = await page.evaluate(() => {
        const rect = (selector: string) => document.querySelector(selector)!.getBoundingClientRect();
        const title = rect('#gen-progress-title');
        const patient = rect('[data-progression-patient]');
        const dial = rect('[data-generation-dial]');
        return { titleToPatient: patient.top - title.bottom, patientToDial: dial.top - patient.bottom };
      });
      expect(gaps.titleToPatient, JSON.stringify(gaps)).toBeLessThanOrEqual(48);
      expect(gaps.patientToDial, JSON.stringify(gaps)).toBeLessThanOrEqual(48);
      /* Every phase name is written out: a 22ch ellipsis once cut them in
         Russian and both Uzbek scripts (live run, 2026-09-17). */
      const names = await page.locator('[data-progression-phases] [data-phase-name]').evaluateAll((els) =>
        els.map((el) => ({ text: el.textContent, clipped: el.scrollWidth > el.clientWidth + 1 || getComputedStyle(el).textOverflow === 'ellipsis' })));
      expect(names.length).toBeGreaterThanOrEqual(3);
      expect(names.filter((n) => n.clipped), JSON.stringify(names)).toEqual([]);
      await page.screenshot({ path: testInfo.outputPath('live-layout-pass.png') });
    });
  }
}
