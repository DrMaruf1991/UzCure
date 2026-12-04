import { expect, test, type Page } from '@playwright/test';

/**
 * F8-monitoring (DD-10). Barriers for the rebuilt population MONITORING
 * screen: the six views, the Patient | Parameter/event | Current value/state
 * | Trend | Clinical context | Last update | Action row model, deep links
 * into Patient 360, the no-data presentation (a quiet badge, never a
 * headline-weight claim), four locales, and two viewports + one 125% scale.
 *
 * doctor-monitoring-safety-review.spec.ts and monitoring-no-data-as-stable.spec.ts
 * already cover the task-safety-flag review workflow and the
 * never-'stable'-unless-observed rule on the landing (All active monitoring)
 * view; this spec covers the rest of DD-10 that unit added on top of it.
 */

const basePath = process.env.NEXT_PUBLIC_BASE_PATH ?? '';

type MockOptions = {
  role?: string;
  workload?: Record<string, unknown>;
  openAlerts?: Record<string, unknown>;
  resolvedAlerts?: Record<string, unknown>;
  triageToday?: Record<string, unknown>;
  lang?: string;
};

const EMPTY_WORKLOAD = {
  total_patients: 0,
  critical_count: 0,
  high_count: 0,
  moderate_count: 0,
  low_count: 0,
  patients: [],
};

const EMPTY_ALERTS = { total: 0, limit: 200, items: [] };
const EMPTY_TRIAGE = { date: '2026-09-14', adherence_concerns: [], alerts_to_review: [] };

async function mockMonitoring(page: Page, options: MockOptions = {}) {
  const {
    role = 'doctor',
    workload = EMPTY_WORKLOAD,
    openAlerts = EMPTY_ALERTS,
    resolvedAlerts = EMPTY_ALERTS,
    triageToday = EMPTY_TRIAGE,
    lang = 'en',
  } = options;
  await page.addInitScript((language) => localStorage.setItem('myrehab_lang', language), lang);
  await page.route('**/api/auth/session-context', (route) =>
    route.fulfill({ json: { role, full_name: 'Dr Review', current_clinic_slug: 'main' } }),
  );
  await page.route('**/api/doctor-workload/', (route) => route.fulfill({ json: workload }));
  await page.route('**/api/alerts/resolved*', (route) => route.fulfill({ json: resolvedAlerts }));
  await page.route('**/api/alerts/?*', (route) => route.fulfill({ json: openAlerts }));
  await page.route('**/api/alerts/', (route) => route.fulfill({ json: openAlerts }));
  await page.route('**/api/triage/today', (route) => route.fulfill({ json: triageToday }));
}

const ONE_PATIENT_WORKLOAD = {
  total_patients: 1,
  critical_count: 0,
  high_count: 1,
  moderate_count: 0,
  low_count: 0,
  patients: [
    {
      patient_id: 501,
      patient_name: 'Row Model Patient',
      risk_score: 3,
      risk_level: 'high',
      unresolved_alerts: 1,
      abnormal_labs: 0,
      avg_pain_7d: null,
      adherence_rate_7d: null,
      active_plan: true,
      top_concern: '1 unresolved alert(s)',
      top_concern_code: 'unresolved_alerts',
      top_concern_count: 1,
    },
  ],
};

test.describe('monitoring row model and deep links', () => {
  test('every column of DD-10 appears and Action deep-links into Patient 360', async ({ page }) => {
    await mockMonitoring(page, { workload: ONE_PATIENT_WORKLOAD });
    await page.goto(`${basePath}/dashboard/monitoring`, { waitUntil: 'domcontentloaded' });

    await expect(page.getByRole('columnheader', { name: 'Patient' })).toBeVisible();
    await expect(page.getByRole('columnheader', { name: 'Parameter / event' })).toBeVisible();
    await expect(page.getByRole('columnheader', { name: 'Current value / state' })).toBeVisible();
    await expect(page.getByRole('columnheader', { name: 'Trend' })).toBeVisible();
    await expect(page.getByRole('columnheader', { name: 'Clinical context' })).toBeVisible();
    await expect(page.getByRole('columnheader', { name: 'Last update' })).toBeVisible();

    await expect(page.getByText('Row Model Patient')).toBeVisible();
    const link = page.getByRole('link', { name: 'Open patient chart' });
    await expect(link).toBeVisible();
    await expect(link).toHaveAttribute('href', /\/dashboard\/patient-chart\?patient_id=501/);
  });

  test('duplicates are suppressed: a flagged patient shows the flag event, not a second generic summary row', async ({ page }) => {
    await mockMonitoring(page, {
      workload: {
        total_patients: 1,
        critical_count: 0,
        high_count: 1,
        moderate_count: 0,
        low_count: 0,
        patients: [
          {
            patient_id: 77,
            patient_name: 'Flagged Patient',
            risk_score: 3,
            risk_level: 'high',
            unresolved_alerts: 1,
            unreviewed_task_safety_flags: 1,
            task_safety_flags: [
              {
                task_id: 909,
                scheduled_date: '2026-09-10',
                exercise_name: 'Approved exercise',
                reason: 'Patient-specific plan threshold exceeded',
                patient_acknowledged: true,
              },
            ],
            abnormal_labs: 0,
            active_plan: true,
            top_concern: '1 unreviewed task safety flag',
            top_concern_code: 'task_safety_flags',
            top_concern_count: 1,
          },
        ],
      },
    });
    await page.goto(`${basePath}/dashboard/monitoring`, { waitUntil: 'domcontentloaded' });
    await expect(page.getByRole('row', { name: /Flagged Patient/ })).toHaveCount(1);
  });
});

test.describe('monitoring views', () => {
  test('Missing important data shows a quiet neutral state, not a headline claim', async ({ page }) => {
    await mockMonitoring(page, {
      workload: {
        total_patients: 1,
        critical_count: 0,
        high_count: 0,
        moderate_count: 0,
        low_count: 1,
        patients: [
          {
            patient_id: 61,
            patient_name: 'No Observation Patient',
            risk_score: 0,
            risk_level: 'low',
            unresolved_alerts: 0,
            abnormal_labs: 0,
            avg_pain_7d: null,
            adherence_rate_7d: null,
            active_plan: false,
            top_concern: 'No explicit alert',
            top_concern_code: 'none',
          },
        ],
      },
    });
    await page.goto(`${basePath}/dashboard/monitoring`, { waitUntil: 'domcontentloaded' });
    await page.getByRole('tab', { name: 'Missing important data' }).click();
    await expect(page.getByText('No Observation Patient').first()).toBeVisible();
    await expect(page.getByText('No data logged')).toBeVisible();
    await expect(page.getByText('No active plan')).toBeVisible();
    // The absence is a quiet inline badge, never rendered as a page heading.
    await expect(page.getByRole('heading', { name: 'No data logged' })).toHaveCount(0);
    await expect(page.getByRole('heading', { name: 'No active plan' })).toHaveCount(0);
  });

  test('Recently resolved lists a resolved alert with its patient and deep link', async ({ page }) => {
    await mockMonitoring(page, {
      workload: ONE_PATIENT_WORKLOAD,
      resolvedAlerts: {
        total: 1,
        limit: 200,
        items: [
          {
            id: 5001,
            patient_id: 501,
            type: 'pain_escalation',
            severity: 'high',
            message: 'Pain escalation resolved after clinician review',
            is_resolved: true,
            resolved_at: '2026-09-12T10:00:00Z',
            created_at: '2026-09-11T08:00:00Z',
          },
        ],
      },
    });
    await page.goto(`${basePath}/dashboard/monitoring`, { waitUntil: 'domcontentloaded' });
    await page.getByRole('tab', { name: 'Recently resolved' }).click();
    const row = page.getByRole('row', { name: 'Pain escalation resolved after clinician review' });
    await expect(row).toContainText('Row Model Patient');
    await expect(row.getByText('Resolved', { exact: true })).toBeVisible();
    await expect(row.getByRole('link', { name: 'Open patient chart' })).toHaveAttribute(
      'href',
      /patient_id=501/,
    );
  });

  test('Trends shows the adherence level truthfully as text, never an invented trajectory or a decorative chart', async ({ page }) => {
    await mockMonitoring(page, {
      workload: ONE_PATIENT_WORKLOAD,
      triageToday: {
        date: '2026-09-14',
        adherence_concerns: [
          {
            patient_id: 501,
            patient_name: 'Row Model Patient',
            // The backend's own hardcoded-English concern string must never
            // reach the screen -- the row is built from adherence_percent only.
            concern: 'Adherence dropped to 30%',
            severity: 'high',
            adherence_percent: 30,
          },
        ],
        alerts_to_review: [],
      },
    });
    await page.goto(`${basePath}/dashboard/monitoring`, { waitUntil: 'domcontentloaded' });
    await page.getByRole('tab', { name: 'Trends' }).click();
    await expect(page.getByText('30%', { exact: true })).toBeVisible();
    // Truthful: the server gives one 14-day completion rate, not a slope --
    // no "Declining" claim, no directional icon, and never the backend's raw
    // English sentence (which would also break ru/uz/uz-Cyrl doctors).
    await expect(page.getByText('Declining', { exact: true })).toHaveCount(0);
    await expect(page.getByRole('cell', { name: 'Adherence dropped to 30%' })).toHaveCount(0);
    await expect(page.getByText('No trend data (single snapshot)')).toBeVisible();
    await expect(page.getByText('30% of scheduled tasks completed in the last 14 days.')).toBeVisible();
    // No chart/canvas/svg plot is rendered for this signal — text only.
    // Every plot the product draws is a ChartFrame ([data-chart], its drawn
    // surface [data-chart-canvas]) or the generation dial's canvas.
    await expect(page.locator('main [data-chart], main [data-chart-canvas], main [data-generation-dial]')).toHaveCount(0);
  });

  test('Trends renders localized clinical context, never the backend English sentence, in ru', async ({ page }) => {
    await mockMonitoring(page, {
      workload: ONE_PATIENT_WORKLOAD,
      triageToday: {
        date: '2026-09-14',
        adherence_concerns: [
          {
            patient_id: 501,
            patient_name: 'Row Model Patient',
            concern: 'Adherence dropped to 30%',
            severity: 'high',
            adherence_percent: 30,
          },
        ],
        alerts_to_review: [],
      },
    });
    await page.addInitScript(() => window.localStorage.setItem('myrehab_lang', 'ru'));
    await page.goto(`${basePath}/dashboard/monitoring`, { waitUntil: 'domcontentloaded' });
    await page.getByRole('tab', { name: 'Динамика' }).click();
    await expect(page.getByText('За последние 14 дней выполнено 30% запланированных заданий.')).toBeVisible();
    await expect(page.getByRole('cell', { name: 'Adherence dropped to 30%' })).toHaveCount(0);
    await expect(page.getByText('Снижается', { exact: true })).toHaveCount(0);
  });

  test('Review today merges adherence concerns and open alerts without repeating an identical row', async ({ page }) => {
    await mockMonitoring(page, {
      workload: ONE_PATIENT_WORKLOAD,
      triageToday: {
        date: '2026-09-14',
        adherence_concerns: [],
        alerts_to_review: [
          {
            alert_id: 9001,
            patient_id: 501,
            patient_name: 'Row Model Patient',
            message: 'New critical lab result',
            severity: 'critical',
            type: 'lab_result',
            created_at: '2026-09-14T06:00:00Z',
          },
        ],
      },
    });
    await page.goto(`${basePath}/dashboard/monitoring`, { waitUntil: 'domcontentloaded' });
    await page.getByRole('tab', { name: 'Review today' }).click();
    await expect(page.getByText('New critical lab result')).toBeVisible();
    await expect(page.getByText('Row Model Patient')).toBeVisible();
  });

  test('an empty view names what was checked rather than showing a bare blank panel', async ({ page }) => {
    await mockMonitoring(page, { workload: ONE_PATIENT_WORKLOAD });
    await page.goto(`${basePath}/dashboard/monitoring`, { waitUntil: 'domcontentloaded' });
    await page.getByRole('tab', { name: 'Recently resolved' }).click();
    await expect(page.getByText('No resolved alerts are on record yet.')).toBeVisible();
  });
});

const LOCALE_TABS: Record<string, string[]> = {
  en: ['Needs attention', 'Review today', 'Trends', 'Missing important data', 'Recently resolved', 'All active monitoring'],
  ru: ['Требует внимания', 'На рассмотрение сегодня', 'Динамика', 'Не хватает важных данных', 'Недавно разрешённые', 'Весь активный мониторинг'],
  uz: ['Eʼtibor talab qiladi', 'Bugun koʻrib chiqish', 'Dinamika', 'Muhim maʼlumot yetishmayapti', 'Yaqinda hal qilingan', 'Barcha faol kuzatuv'],
  'uz-Cyrl': ['Эътибор талаб қилади', 'Бугун кўриб чиқиш', 'Динамика', 'Муҳим маълумот етишмаяпти', 'Яқинда ҳал қилинган', 'Барча фаол кузатув'],
};

for (const [lang, tabs] of Object.entries(LOCALE_TABS)) {
  test(`monitoring views are named in ${lang}`, async ({ page }) => {
    await mockMonitoring(page, { workload: ONE_PATIENT_WORKLOAD, lang });
    await page.goto(`${basePath}/dashboard/monitoring`, { waitUntil: 'domcontentloaded' });
    await expect(page.locator('html')).toHaveAttribute('lang', lang);
    for (const label of tabs) {
      await expect(page.getByRole('tab', { name: label })).toBeVisible();
    }
    expect(
      await page.evaluate(() => document.documentElement.scrollWidth <= document.documentElement.clientWidth),
    ).toBe(true);
  });
}

const VIEWPORTS = [
  { name: '1366x768', width: 1366, height: 768, scale: 1 },
  { name: '1920x1080', width: 1920, height: 1080, scale: 1 },
  { name: '1366x768@125', width: 1093, height: 614, scale: 1.25 },
];

for (const viewport of VIEWPORTS) {
  test(`monitoring row model has no horizontal page scroll at ${viewport.name}`, async ({ page }) => {
    await page.setViewportSize({ width: viewport.width, height: viewport.height });
    await mockMonitoring(page, {
      workload: ONE_PATIENT_WORKLOAD,
      resolvedAlerts: {
        total: 1,
        limit: 200,
        items: [
          {
            id: 1,
            patient_id: 501,
            type: 'pain_escalation',
            severity: 'high',
            message: 'A long clinical message describing exactly what happened and how it was resolved by the care team after review',
            is_resolved: true,
            resolved_at: '2026-09-12T10:00:00Z',
          },
        ],
      },
    });
    await page.goto(`${basePath}/dashboard/monitoring`, { waitUntil: 'domcontentloaded' });
    for (const tabName of ['All active monitoring', 'Needs attention', 'Missing important data', 'Recently resolved']) {
      await page.getByRole('tab', { name: tabName }).click();
      await page.waitForTimeout(150);
      expect(
        await page.evaluate(() => document.documentElement.scrollWidth <= document.documentElement.clientWidth + 1),
      ).toBe(true);
    }
  });
}
