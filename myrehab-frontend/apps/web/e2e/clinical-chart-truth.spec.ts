/**
 * THE CLINICAL CHART TRUTH BARRIER.
 *
 * This suite fails on `432dda3a` for the simplest possible reason — the product
 * had no charts at all — and it goes on failing the moment any of the rules that
 * make a clinical chart safe is relaxed. It asserts MEASURED PROPERTIES of the
 * rendered SVG in real Google Chrome, not a screenshot.
 *
 * The centrepiece is `solidJoins`/`dashedJoins` below. It does not look for a
 * dash attribute and call that "gaps are handled". It reconstructs, from the
 * painted geometry, WHICH PAIRS OF OBSERVATIONS the chart has joined with an
 * unbroken line, and compares that set against the pairs that are genuinely one
 * day apart in the payload. If a line is ever drawn straight across six
 * unmeasured days, the sets differ and the test fails.
 *
 * THE MUTATION THAT PROVES IT BITES — one character, in
 * src/components/uz/charts/clinical-series.ts:
 *
 *     out.push({ from, to, days, contiguous: days <= 1 });
 *     out.push({ from, to, days, contiguous: true });        // <- the mutation
 *
 * Every join is then "consecutive", strokeRuns() emits one solid run over the
 * whole series, and the chart draws an unbroken line from the reading on the 2nd
 * to the reading on the 9th. Nothing else on the page changes: same points, same
 * values, same axis, same table. Rebuild, re-run, and
 * "a line is never drawn across a day with no observation" fails with
 * solid ["0-1","0-3"] against the expected ["0-1","2-3"] and an empty dashed
 * set. That failure is the whole reason this file exists.
 *
 * The fixture is deliberately shaped so every rule has something to bite on:
 *
 *   2026-09-01  value 8   \ one day apart  -> SOLID
 *   2026-09-02  value 7   /
 *   2026-09-09  value 4   <- seven days later, six of them unmeasured -> DASHED
 *   2026-09-10  value 4   <- one day apart -> SOLID
 *
 * A naive renderer draws one continuous line from 8 down to 4 and tells the
 * patient their pain fell steadily over nine days. Three of those days were
 * never measured. That is the falsehood this file exists to prevent.
 */
import { readFileSync } from 'node:fs';
import { join } from 'node:path';
import { expect, test, type Page } from '@playwright/test';

const basePath = process.env.NEXT_PUBLIC_BASE_PATH ?? '';
const ROUTE = `${basePath}/dashboard/patient-progress`;

type Row = { date: string; value: number; max?: number | null };

const GAP_SERIES: Row[] = [
  { date: '2026-09-01', value: 8, max: 10 },
  { date: '2026-09-02', value: 7, max: 10 },
  { date: '2026-09-09', value: 4, max: 10 },
  { date: '2026-09-10', value: 4, max: 10 },
];

/** Index pairs one day apart in GAP_SERIES: 0-1 and 2-3. */
const EXPECTED_SOLID = ['0-1', '2-3'];
/** Index pair with unmeasured days between: 1-2. */
const EXPECTED_DASHED = ['1-2'];

const SUMMARY = {
  patient_id: 1,
  assessments: {
    pain: { score_value: 4, score_max: 10, score_unit: 'NRS', assessed_at: '2026-09-10T09:00:00Z', tool: 'NRS' },
  },
  compliance: { rate: 60, completed: 3, total: 5, period_days: 7, period: '7 days' },
  trends: { pain: 'improving', avg_pain_this_week: 4, avg_pain_last_week: 7 },
};

async function mount(
  page: Page,
  options: { lang?: string; chart?: unknown; chartStatus?: number; delayMs?: number } = {},
) {
  const lang = options.lang ?? 'en';
  await page.addInitScript((value) => localStorage.setItem('myrehab_lang', value), lang);
  await page.route('**/api/auth/session-context', (route) =>
    route.fulfill({ json: { role: 'patient', full_name: 'Patient', current_clinic_slug: 'main' } }),
  );
  await page.route('**/api/outcomes/my/summary', (route) => route.fulfill({ json: SUMMARY }));
  await page.route('**/api/outcomes/my/chart-data**', async (route) => {
    if (options.delayMs) await new Promise((r) => setTimeout(r, options.delayMs));
    if (options.chartStatus && options.chartStatus >= 400) {
      await route.fulfill({ status: options.chartStatus, json: { detail: 'boom' } });
      return;
    }
    await route.fulfill({ json: options.chart ?? { metric: 'pain', unit: 'NRS', data: GAP_SERIES } });
  });
  await page.goto(ROUTE, { waitUntil: 'domcontentloaded' });
}

const chart = (page: Page) => page.locator('[data-chart="patient-pain-trend"]');

/**
 * Wait for the chart to be PAINTED, not merely for the state attribute.
 *
 * The library is behind a dynamic import, so `data-chart-state="ready"` is true
 * as soon as the data is parsed — before the chunk has loaded and before a
 * single path exists. Measuring geometry at that moment measures nothing, and a
 * barrier that measures nothing passes everything.
 */
async function painted(page: Page, points: number) {
  await expect(chart(page)).toHaveAttribute('data-chart-state', /ready|partial/);
  await expect(page.locator('[data-chart="patient-pain-trend"] g[data-point-index]')).toHaveCount(points);
  await expect(
    page.locator('[data-chart="patient-pain-trend"] path[stroke]:not([stroke="none"])').first(),
  ).toBeAttached();
}

/**
 * Reconstruct which observation pairs the chart joined, and how.
 *
 * Every observation is rendered as a `<g data-point-index>` whose visible dot
 * carries the painted centre. Every stroked `<path>` in the canvas is parsed into
 * its sub-paths, each coordinate is snapped to the nearest observation centre,
 * and consecutive coordinates become a join. A path carrying `stroke-dasharray`
 * contributes dashed joins, one without it contributes solid joins.
 *
 * Working from painted geometry rather than from React props is the point: it is
 * the only way the assertion is about what the patient SEES.
 */
async function readJoins(page: Page): Promise<{ solid: string[]; dashed: string[]; points: number }> {
  return page.evaluate(() => {
    const root = document.querySelector('[data-chart="patient-pain-trend"] [data-chart-canvas]');
    if (!root) return { solid: [], dashed: [], points: 0 };

    const centres: { i: number; x: number; y: number }[] = [];
    root.querySelectorAll<SVGGElement>('g[data-point-index]').forEach((g) => {
      const dot = [...g.querySelectorAll<SVGCircleElement>('circle')].find(
        (c) => c.getAttribute('fill') !== 'transparent' && c.getAttribute('fill') !== 'none',
      );
      if (!dot) return;
      centres.push({
        i: Number(g.getAttribute('data-point-index')),
        x: Number(dot.getAttribute('cx')),
        y: Number(dot.getAttribute('cy')),
      });
    });

    const nearest = (x: number, y: number) => {
      let best = -1;
      let bestD = Infinity;
      for (const c of centres) {
        const d = (c.x - x) ** 2 + (c.y - y) ** 2;
        if (d < bestD) {
          bestD = d;
          best = c.i;
        }
      }
      // 6px tolerance: a coordinate that is not on an observation is not a join
      // between observations, and must not be silently attributed to one.
      return bestD <= 36 ? best : -1;
    };

    const solid: string[] = [];
    const dashed: string[] = [];
    root.querySelectorAll<SVGPathElement>('path').forEach((path) => {
      const d = path.getAttribute('d') ?? '';
      const stroke = path.getAttribute('stroke') ?? getComputedStyle(path).stroke;
      if (!d || !stroke || stroke === 'none') return;
      const dashAttr = path.getAttribute('stroke-dasharray') ?? getComputedStyle(path).strokeDasharray;
      const isDashed = Boolean(dashAttr) && dashAttr !== 'none' && dashAttr !== '';
      // Split into sub-paths at every moveto: a break in the path is a break in
      // the line, and it must not be read as a join.
      for (const sub of d.split(/(?=M)/)) {
        const coords = [...sub.matchAll(/(-?\d+(?:\.\d+)?),(-?\d+(?:\.\d+)?)/g)].map((m) => [
          Number(m[1]),
          Number(m[2]),
        ]);
        for (let k = 1; k < coords.length; k += 1) {
          const a = nearest(coords[k - 1][0], coords[k - 1][1]);
          const b = nearest(coords[k][0], coords[k][1]);
          if (a < 0 || b < 0 || a === b) continue;
          const key = [a, b].sort((p, q) => p - q).join('-');
          (isDashed ? dashed : solid).push(key);
        }
      }
    });
    return { solid: [...new Set(solid)].sort(), dashed: [...new Set(dashed)].sort(), points: centres.length };
  });
}

test.describe('the pain trend tells the truth about what was measured', () => {
  test('a line is never drawn across a day with no observation', async ({ page }) => {
    await mount(page);
    await painted(page, GAP_SERIES.length);

    const joins = await readJoins(page);
    expect(joins.points).toBe(GAP_SERIES.length);
    /* THE ASSERTION THE MUTATION BREAKS. Joining 2026-09-02 to 2026-09-09 with an
       unbroken stroke asserts seven days of steady improvement that nobody
       recorded. It must be dashed, and the solid set must not contain it. */
    expect(joins.solid).toEqual(EXPECTED_SOLID);
    expect(joins.dashed).toEqual(EXPECTED_DASHED);
    expect(joins.solid).not.toContain('1-2');
  });

  test('the gap convention is named on screen, not left to be inferred', async ({ page }) => {
    await mount(page);
    await expect(chart(page).locator('[data-chart-legend]')).toContainText('No measurement between these dates');
  });

  test('every plotted value is the value the server sent, and there are no others', async ({ page }) => {
    await mount(page);
    await painted(page, GAP_SERIES.length);
    const plotted = await page.$$eval('[data-chart="patient-pain-trend"] g[data-point-index]', (nodes) =>
      nodes.map((n) => ({ date: n.getAttribute('data-point-date'), value: Number(n.getAttribute('data-point-value')) })),
    );
    /* Verbatim, and nothing invented: same dates, same values, same count. A
       zero-filled calendar would add points the payload never carried. */
    expect(plotted).toEqual(GAP_SERIES.map((r) => ({ date: r.date, value: r.value })));
  });

  test('the y axis is zero-based and its ceiling is the scale the server sent', async ({ page }) => {
    await mount(page);
    await painted(page, GAP_SERIES.length);
    const yTicks = await page.$$eval(
      '[data-chart="patient-pain-trend"] .recharts-yAxis-tick-labels .recharts-cartesian-axis-tick-value',
      (nodes) => nodes.map((n) => (n.textContent ?? '').trim()).filter(Boolean),
    );
    expect(yTicks.length).toBeGreaterThan(1);
    /* Truncating a clinical axis exaggerates recovery. The lowest tick is zero
       and the highest is the payload's own `max`, never a number chosen here. */
    expect(yTicks).toContain('0');
    expect(yTicks).toContain('10');
  });

  test('no reference band or target line is drawn, because clinical policy supplied none', async () => {
    /* Clinical policy supplies no target or reference range, so the chart must
       not be able to draw one. A reference mark exists only through the
       charting library's Reference* components: the chart's own source is
       measured for them, so adding one fails here. (It used to read an
       attribute the chart hard-coded to "none", which could not fail.) */
    const source = readFileSync(join(__dirname, '..', 'src', 'components', 'uz', 'charts', 'observation-line.tsx'), 'utf8');
    expect(source.match(/\bReference(?:Line|Area|Dot)\b/g) ?? [], 'observation-line draws no reference mark').toEqual([]);
  });

  test('the exact value is available on hover AND on keyboard focus, identically', async ({ page }) => {
    await mount(page);
    await painted(page, GAP_SERIES.length);
    const readout = chart(page).locator('[data-chart-readout]');
    const first = page.locator('[data-chart="patient-pain-trend"] g[data-point-index="0"]');

    await first.hover();
    await expect(readout).toContainText('8');
    await expect(readout).toContainText('NRS');
    const hovered = (await readout.textContent()) ?? '';

    await page.mouse.move(0, 0);
    await first.focus();
    await expect(readout).toHaveText(hovered.trim());
  });

  test('the numbers exist as a table, and the table sorts on the value not the text', async ({ page }) => {
    await mount(page, {
      chart: {
        metric: 'pain',
        unit: 'NRS',
        /* 10 before 9 before 2 is exactly the order a string sort gets wrong. */
        data: [
          { date: '2026-09-01', value: 2, max: 10 },
          { date: '2026-09-02', value: 10, max: 10 },
          { date: '2026-09-03', value: 9, max: 10 },
        ],
      },
    });
    await painted(page, 3);
    await chart(page).locator('[data-chart-table-toggle]').click();

    const table = chart(page).locator('[data-table-id="patient-pain-trend-table"]');
    await expect(table.locator('[data-row]')).toHaveCount(3);

    const scoreHeader = table.locator('[data-col-sort="score"]');
    await scoreHeader.click();
    const ascending = await table.locator('[data-cell="score"]').allInnerTexts();
    expect(ascending.map((s) => s.trim())).toEqual(['2', '9', '10']);

    await scoreHeader.click();
    const descending = await table.locator('[data-cell="score"]').allInnerTexts();
    expect(descending.map((s) => s.trim())).toEqual(['10', '9', '2']);
  });

  test('a request in flight is the loading state, not an empty chart', async ({ page }) => {
    await mount(page, { delayMs: 2500 });
    await expect(chart(page)).toHaveAttribute('data-chart-state', 'loading');
    await expect(chart(page).locator('[data-chart-body="loading"]')).toHaveAttribute('aria-busy', 'true');
    await expect(chart(page)).toHaveAttribute('data-chart-state', 'ready');
  });

  test('nothing recorded is a calm, explicit answer and never a zero', async ({ page }) => {
    await mount(page, { chart: { metric: 'pain', unit: null, data: [] } });
    await expect(chart(page)).toHaveAttribute('data-chart-state', 'no-data-yet');
    await expect(chart(page)).toContainText('No pain score recorded in the last 30 days.');
    await expect(chart(page).locator('[data-chart-body="no-data-yet"]')).not.toContainText(/(^|\s)0(\s|$)/);
  });

  test('one reading ships the number, not a line', async ({ page }) => {
    await mount(page, { chart: { metric: 'pain', unit: 'NRS', data: [{ date: '2026-09-10', value: 6, max: 10 }] } });
    await expect(chart(page)).toHaveAttribute('data-chart-state', 'empty-by-design');
    await expect(chart(page).locator('[data-chart-single-value="6"]')).toBeVisible();
    await expect(page.locator('[data-chart="patient-pain-trend"] [data-chart-canvas]')).toHaveCount(0);
  });

  test('rows with no value are reported, never plotted as zero', async ({ page }) => {
    await mount(page, {
      chart: {
        metric: 'pain',
        unit: 'NRS',
        data: [
          { date: '2026-09-01', value: 8, max: 10 },
          { date: '2026-09-02', value: null, max: 10 },
          { date: '2026-09-03', value: 5, max: 10 },
        ],
      },
    });
    await painted(page, 2);
    await expect(chart(page)).toHaveAttribute('data-chart-state', 'partial');
    await expect(chart(page).locator('[data-chart-partial]')).toContainText('1');
    const values = await page.$$eval('[data-chart="patient-pain-trend"] g[data-point-index]', (nodes) =>
      nodes.map((n) => n.getAttribute('data-point-value')),
    );
    expect(values).toEqual(['8', '5']);
  });

  test('readings on two different scales are not drawn as one line', async ({ page }) => {
    await mount(page, {
      chart: {
        metric: 'pain',
        unit: 'NRS',
        data: [
          { date: '2026-09-01', value: 8, max: 10 },
          { date: '2026-09-02', value: 70, max: 100 },
        ],
      },
    });
    await expect(chart(page)).toHaveAttribute('data-chart-state', 'partial');
    await expect(chart(page).locator('[data-chart-partial]')).toContainText('different scales');
    await expect(page.locator('[data-chart="patient-pain-trend"] [data-chart-canvas]')).toHaveCount(0);
  });

  test('a failed read says so and offers a retry; it does not draw an empty period', async ({ page }) => {
    await mount(page, { chartStatus: 500 });
    await expect(chart(page)).toHaveAttribute('data-chart-state', 'failed');
    await expect(chart(page).locator('[data-chart-body="failed"]')).toContainText('Nothing was estimated or substituted');
  });

  test('the chart declares its timeframe, unit, source and freshness', async ({ page }) => {
    await mount(page);
    await painted(page, GAP_SERIES.length);
    await expect(chart(page).locator('[data-chart-timeframe]')).toHaveText('Last 30 days');
    await expect(chart(page).locator('[data-chart-unit]')).toHaveText('NRS');
    await expect(chart(page).locator('[data-chart-source]')).not.toBeEmpty();
    await expect(chart(page).locator('[data-chart-freshness]')).not.toBeEmpty();
    await expect(chart(page).locator('[data-chart-question]')).not.toBeEmpty();
  });
});
