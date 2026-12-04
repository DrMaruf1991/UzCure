/* NOTHING ON THE PROGRESSION SCREEN IS CLIPPED — the fixture form of
 * scripts/check-stage-budget.mjs (#209): the same ten viewports, four
 * languages and three phases, with no deployed app and no production record.
 * The API is served by path from the recorded job records, so the spec also
 * runs against a preview environment (PLAYWRIGHT_BASE_URL=<preview>): page.route
 * intercepts there too and no request leaves the browser. */
import { expect, test } from '@playwright/test';

import { jobRecord, serveJobRecord } from './fixtures/job-records';
import { expectProgression, rowStates } from './support/progression';

const basePath = process.env.NEXT_PUBLIC_BASE_PATH ?? '';
const VIEWPORTS = [
  { w: 1920, h: 1080 }, { w: 1600, h: 900 }, { w: 1536, h: 864 }, { w: 1440, h: 900 }, { w: 1366, h: 768 },
  { w: 1280, h: 800 }, { w: 1200, h: 811 }, { w: 1093, h: 614 }, { w: 911, h: 512 }, { w: 1280, h: 720 },
];
const LANGS = ['en', 'ru', 'uz', 'uz-Cyrl'];
const PHASES = [
  ['assess-running', 'current,todo,todo'],
  ['author-running', 'done,current,todo'],
  ['verify-running', 'done,done,current'],
] as const;

/** check-stage-budget.mjs MEASURE: every child inside the stage box, no element hiding its own content, and a stage that does not scroll inside itself. */
const MEASURE = () => {
  const stage = document.querySelector<HTMLElement>('[data-progression-stage]');
  if (!stage) return { cut: ['no stage'], overflow: 0 };
  const box = stage.getBoundingClientRect();
  const cut: string[] = [];
  for (const child of Array.from(stage.children)) {
    const r = child.getBoundingClientRect();
    if (r.height < 2) continue;
    const over = Math.round(r.bottom - box.bottom);
    if (over > 1) cut.push(`${String((child as HTMLElement).className).split(' ')[0]} cut off by ${over}px`);
  }
  for (const el of Array.from(stage.querySelectorAll<HTMLElement>('*'))) {
    if (getComputedStyle(el).overflow === 'visible' || el.scrollHeight <= el.clientHeight + 2 || el.clientHeight < 2) continue;
    if ((el.textContent || '').trim().length < 3) continue;
    cut.push(`${String(el.className).split(' ')[0]} hides ${el.scrollHeight - el.clientHeight}px of its own content`);
  }
  return { cut: [...new Set(cut)], overflow: stage.scrollHeight - Math.round(box.height) };
};

test.describe.configure({ mode: 'parallel' });

for (const vp of VIEWPORTS) {
  for (const lang of LANGS) {
    test(`nothing is clipped at ${vp.w}x${vp.h} in ${lang}, in any phase`, async ({ page }) => {
      await page.setViewportSize({ width: vp.w, height: vp.h });
      const job = jobRecord('assess-running', { poll_after_ms: 300 });
      await serveJobRecord(page, job, undefined, lang);
      await page.goto(`${basePath}/dashboard/composer?job_id=${job.job_id}`, { waitUntil: 'domcontentloaded' });
      for (const [name, states] of PHASES) {
        Object.assign(job, jobRecord(name, { job_id: job.job_id, poll_after_ms: 300 }));
        await expectProgression(page, rowStates, states, 30_000);
        await page.evaluate(() => document.fonts.ready);
        const measured = await page.evaluate(MEASURE);
        expect(measured.cut, `${name}: ${JSON.stringify(measured)}`).toEqual([]);
        expect(measured.overflow, `${name}: the stage scrolls inside itself`).toBeLessThanOrEqual(1);
      }
    });
  }
}
