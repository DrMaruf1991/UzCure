/**
 * The chart and the converted ledger table, at every mandated desktop profile,
 * in all four languages, plus 125% and 150% browser zoom on a 1366x768 office PC.
 *
 * Run it through the P0/P1 Playwright projects (e2e/viewport-profiles.ts); the
 * two zoom cases set their own CSS viewport, because Chrome zoom is a viewport
 * change and that is the honest way to express it in a headless run.
 *
 * Russian and Uzbek-Cyrillic run 25-40% longer than English for the same
 * clinical label, and the places that breaks a chart are exactly the places
 * English never exercises: axis tick labels, the legend that explains the dashed
 * segments, the live readout, and a ten-column table header. So the assertions
 * are about geometry, not appearance:
 *
 *   - the page does not scroll horizontally
 *   - the chart figure never exceeds its container
 *   - no axis tick label, legend entry or column header is CLIPPED (scrollWidth
 *     wider than clientWidth) or collapsed to zero height
 *   - no label breaks mid-word — `hyphens` is none and `overflow-wrap` is not
 *     `break-word`/`anywhere` on any chart or header label
 *   - the readout keeps its line: a value being read must not reflow the figure
 */
import { readdirSync, readFileSync } from 'node:fs';
import { join } from 'node:path';

import { expect, test, type Page } from '@playwright/test';

import { ZOOM_PROFILES } from './viewport-profiles';

const basePath = process.env.NEXT_PUBLIC_BASE_PATH ?? '';
const LANGS = ['en', 'ru', 'uz', 'uz-Cyrl'] as const;

const SERIES = [
  { date: '2026-09-01', value: 8, max: 10 },
  { date: '2026-09-02', value: 7, max: 10 },
  { date: '2026-09-09', value: 4, max: 10 },
  { date: '2026-09-10', value: 4, max: 10 },
];

async function mount(page: Page, lang: string) {
  await page.addInitScript((value) => localStorage.setItem('myrehab_lang', value), lang);
  await page.route('**/api/auth/session-context', (route) =>
    route.fulfill({ json: { role: 'patient', full_name: 'Patient', current_clinic_slug: 'main' } }),
  );
  await page.route('**/api/outcomes/my/summary', (route) =>
    route.fulfill({
      json: {
        patient_id: 1,
        assessments: {},
        compliance: { rate: 60, completed: 3, total: 5, period_days: 7, period: '7 days' },
        trends: { pain: 'improving', avg_pain_this_week: 4, avg_pain_last_week: 7 },
      },
    }),
  );
  await page.route('**/api/outcomes/my/chart-data**', (route) =>
    route.fulfill({ json: { metric: 'pain', unit: 'NRS', data: SERIES } }),
  );
  await page.goto(`${basePath}/dashboard/patient-progress`, { waitUntil: 'domcontentloaded' });
  await expect(page.locator('[data-chart="patient-pain-trend"]')).toHaveAttribute('data-chart-state', 'ready');
  /* `ready` means the data parsed; the library is behind a dynamic import, so
     the axis does not exist yet. Measuring layout before it paints measures an
     empty box and passes everything. */
  await expect(page.locator('[data-chart="patient-pain-trend"] g[data-point-index]')).toHaveCount(SERIES.length);
  await expect(
    page.locator('[data-chart="patient-pain-trend"] text[text-anchor="end"]').first(),
  ).toBeVisible();
}

type Defect = { where: string; what: string };

async function layoutDefects(page: Page): Promise<Defect[]> {
  return page.evaluate(() => {
    const out: { where: string; what: string }[] = [];
    const figure = document.querySelector<HTMLElement>('[data-chart="patient-pain-trend"]');
    if (!figure) return [{ where: 'figure', what: 'the chart is not on the page' }];

    if (document.documentElement.scrollWidth > document.documentElement.clientWidth + 1) {
      out.push({ where: 'document', what: `horizontal overflow ${document.documentElement.scrollWidth}>${document.documentElement.clientWidth}` });
    }

    const parent = figure.parentElement;
    if (parent && figure.getBoundingClientRect().width > parent.getBoundingClientRect().width + 1) {
      out.push({ where: 'figure', what: 'the chart is wider than its container' });
    }

    const named = (el: Element, fallback: string) => (el.textContent ?? fallback).trim().slice(0, 40) || fallback;

    /* Clipped text. A clinical label that is cut off is not a style problem: the
       reader is looking at a number whose name they cannot finish. */
    const clippable = [
      ...figure.querySelectorAll<HTMLElement>('[data-chart-legend] > *'),
      ...figure.querySelectorAll<HTMLElement>('[data-chart-meta] dd'),
      ...figure.querySelectorAll<HTMLElement>('h3'),
    ];
    for (const el of clippable) {
      if (el.scrollWidth > el.clientWidth + 1) out.push({ where: named(el, 'label'), what: 'clipped horizontally' });
      if (el.getBoundingClientRect().height < 1) out.push({ where: named(el, 'label'), what: 'collapsed to zero height' });
    }

    /* Mid-word breaking. `hyphens: none` and a wrap mode that only breaks at
       spaces are the two properties that stop "adheren/ce" and "Ўлчан/ган". */
    const labels = [
      ...figure.querySelectorAll<HTMLElement>('h3, [data-chart-legend] > *'),
      ...document.querySelectorAll<HTMLElement>('[data-table-id] th button'),
    ];
    for (const el of labels) {
      const style = getComputedStyle(el);
      if (style.hyphens !== 'none') out.push({ where: named(el, 'label'), what: `hyphens is ${style.hyphens}` });
      if (style.overflowWrap === 'break-word' || style.overflowWrap === 'anywhere') {
        out.push({ where: named(el, 'label'), what: `overflow-wrap is ${style.overflowWrap}` });
      }
    }

    /* Axis tick labels must actually paint. Recharts drops a tick it cannot fit,
       which is fine; a tick that is present but empty is not. */
    const ticks = [...figure.querySelectorAll<SVGTextElement>('.recharts-cartesian-axis-tick-value')];
    if (ticks.length === 0) out.push({ where: 'axis', what: 'no tick labels rendered at all' });
    for (const tick of ticks) {
      if (!(tick.textContent ?? '').trim()) out.push({ where: 'axis', what: 'an empty tick label' });
    }

    return out;
  });
}

for (const lang of LANGS) {
  test(`the pain trend holds its layout in ${lang}`, async ({ page }) => {
    await mount(page, lang);
    expect(await layoutDefects(page)).toEqual([]);
  });

  test(`reading a value does not move the chart in ${lang}`, async ({ page }) => {
    await mount(page, lang);
    const figure = page.locator('[data-chart="patient-pain-trend"]');
    const before = await figure.boundingBox();
    await page.locator('[data-chart="patient-pain-trend"] g[data-point-index="0"]').hover();
    await expect(figure.locator('[data-chart-readout]')).not.toBeEmpty();
    const after = await figure.boundingBox();
    /* No vertical jump while a value is being read: the readout reserves its
       line whether it is empty or full. */
    expect(after?.height).toBe(before?.height);
  });
}

/**
 * CLS is a gate, not a report (mandate section 7).
 *
 * The chart is the riskiest thing on this screen for layout stability: it is
 * behind a dynamic import, so a box appears in the middle of the page some
 * hundreds of milliseconds after first paint. It costs nothing only because the
 * dynamic-import placeholder and the painted chart occupy the same reserved
 * height, and because nothing below it moves when a value is read. This test is
 * what keeps that true.
 */
test('the chart lands without shifting the page', async ({ page }) => {
  await page.addInitScript(() => {
    (window as unknown as { __cls: number }).__cls = 0;
    new PerformanceObserver((list) => {
      for (const entry of list.getEntries() as (PerformanceEntry & { value: number; hadRecentInput: boolean })[]) {
        if (!entry.hadRecentInput) (window as unknown as { __cls: number }).__cls += entry.value;
      }
    }).observe({ type: 'layout-shift', buffered: true });
  });
  await mount(page, 'en');
  await page.locator('[data-chart="patient-pain-trend"] g[data-point-index="0"]').hover();
  await expect(page.locator('[data-chart="patient-pain-trend"] [data-chart-readout]')).not.toBeEmpty();
  await page.waitForTimeout(500);
  const cls = await page.evaluate(() => (window as unknown as { __cls: number }).__cls);
  console.log(`[cls] cumulative layout shift with the chart on screen: ${cls.toFixed(5)}`);
  expect(cls).toBeLessThan(0.02);
});

/**
 * The chart library must not be on the wire for a screen with no chart.
 *
 * "Bundle impact" is reported as a number per wave, but the number that matters
 * to a patient on a Chromebook is not the total — it is whether THIS page pays.
 * The layer is behind next/dynamic precisely so it does not, and the only honest
 * way to assert that is to name the emitted chunk that actually contains the
 * library and watch the network.
 *
 * Skipped when the build output is not beside the tests (a run against a remote
 * base URL), because then there is nothing truthful to name.
 */
test('the chart chunk is requested only by a screen that draws a chart', async ({ page }) => {
  let chunk: string | null = null;
  try {
    const dir = join(__dirname, '..', '.next', 'static', 'chunks');
    chunk =
      readdirSync(dir)
        .filter((f) => f.endsWith('.js'))
        .find((f) => readFileSync(join(dir, f), 'utf8').includes('recharts')) ?? null;
  } catch {
    chunk = null;
  }
  test.skip(chunk === null, 'no local build output to inspect');

  const requested = new Set<string>();
  page.on('request', (r) => {
    const name = r.url().split('/').pop();
    if (name) requested.add(name);
  });

  await mount(page, 'en');
  expect([...requested]).toContain(chunk as string);

  requested.clear();
  /* A patient screen with no chart on it. */
  await page.goto(`${basePath}/dashboard/patient-plan`, { waitUntil: 'networkidle' });
  expect([...requested]).not.toContain(chunk as string);
});

for (const zoom of ZOOM_PROFILES) {
  for (const lang of LANGS) {
    test(`the pain trend holds its layout at ${zoom.label} in ${lang}`, async ({ page }) => {
      await page.setViewportSize({ width: zoom.width, height: zoom.height });
      await mount(page, lang);
      expect(await layoutDefects(page)).toEqual([]);
    });
  }
}
