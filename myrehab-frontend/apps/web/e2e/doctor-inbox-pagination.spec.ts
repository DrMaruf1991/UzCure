import { expect, test, type Page } from '@playwright/test';

const basePath = process.env.NEXT_PUBLIC_BASE_PATH ?? '';

type RequestLog = {
  inboxPages: number[];
  severities: Array<string | null>;
  jobCursors: Array<string | null>;
  summary: number;
  jobs: number;
  inboxLangs: Array<string | null>;
};

function item(id: number, source: 'alert' | 'notification', overrides: Record<string, unknown> = {}) {
  return {
    item_id: `${source}:${id}`,
    source,
    raw_id: id,
    title: id === 1 ? 'Oxygen saturation decline' : 'Reja koʻrib chiqishga tayyor',
    body: id === 1 ? 'SpO₂ fell below the configured threshold.' : 'Yangi reja tayyor.',
    type: id === 1 ? 'vitals_threshold' : 'plan_pending_approval',
    severity: id === 1 ? 'critical' : 'normal',
    category: id === 1 ? 'safety' : 'general',
    is_read: false,
    is_resolved: false,
    patient_id: 17,
    ...overrides
  };
}

async function mockInbox(page: Page, jobs: unknown[] = []): Promise<RequestLog> {
/* Intercepted by PATH, never by origin: `NEXT_PUBLIC_API_BASE_URL` lives in the
   dev server's env and not in the Playwright process, so an origin-bound
   pattern registers against the fallback host, no mock ever fires, the page
   makes real unauthenticated requests and renders "Sign in to continue" - the
   assertions below are then never reached rather than failing. */
  const log: RequestLog = { inboxPages: [], severities: [], jobCursors: [], summary: 0, jobs: 0, inboxLangs: [] };
  await page.route('**/api/**', async (route) => {
    const request = route.request();
    const url = new URL(request.url());
    const path = url.pathname.replace(/^\/api/, '');
    const json = (body: unknown, status = 200) =>
      route.fulfill({ status, contentType: 'application/json', body: JSON.stringify(body) });
    if (path === '/auth/session-context')
      return json({ role: 'doctor', current_clinic_slug: 'qa', workspace_read_only: false });
    if (path === '/inbox/summary') {
      log.summary += 1;
      return json({ alerts: 1, notifications: 1, total: 25, scope: { role: 'doctor', clinic_id: 1 } });
    }
    if (path === '/inbox/unread-count')
      return json({ unread_count: 25, unresolved_alert_count: 1, by_severity: { critical: 1, normal: 24 } });
    if (path === '/inbox/' && request.method() === 'GET') {
      const pageNumber = Number(url.searchParams.get('page'));
      log.inboxPages.push(pageNumber);
      log.severities.push(url.searchParams.get('severity'));
      log.inboxLangs.push(url.searchParams.get('lang'));
      expect(url.searchParams.get('limit')).toBe('24');
      if (pageNumber === 2) {
        await new Promise((resolve) => setTimeout(resolve, 350));
        return json({
          total: 25, unread_count: 25, unresolved_count: 1, page: 2, limit: 24, has_more: false,
          // The feed states its own severity census (inbox-severity-truth.spec.ts):
          // one entry per severity IN THIS FEED, not in the unread subset.
          severity_totals: [
            { severity: 'critical', total: 1, unread: 1 },
            { severity: 'normal', total: 24, unread: 24 }
          ],
          // Repeated id proves overlapping backend windows cannot duplicate a card.
          items: [item(1, 'alert'), item(25, 'notification', { severity: 'future_band', category: 'future_category' })]
        });
      }
      return json({
        total: 25, unread_count: 25, unresolved_count: 1, page: 1, limit: 24, has_more: true,
        // The feed states its own severity census (inbox-severity-truth.spec.ts):
        // one entry per severity IN THIS FEED, not in the unread subset.
        severity_totals: [
          { severity: 'critical', total: 1, unread: 1 },
          { severity: 'normal', total: 24, unread: 24 }
        ],
        items: [item(1, 'alert')]
      });
    }
    if (path === '/plans/jobs') {
      log.jobs += 1;
      expect(url.searchParams.get('status')).toBe('succeeded');
      expect(url.searchParams.get('limit')).toBe('24');
      const cursor = url.searchParams.get('cursor');
      log.jobCursors.push(cursor);
      if (cursor === 'page-2') await new Promise((resolve) => setTimeout(resolve, 200));
      const start = cursor === 'page-2' ? 24 : 0;
      const items = jobs.slice(start, start + 24);
      const hasNext = start + items.length < jobs.length;
      return json({
        items,
        total: jobs.length,
        limit: 24,
        has_next: hasNext,
        next_cursor: hasNext ? 'page-2' : null
      });
    }
    return json({ detail: `Unhandled test endpoint: ${path}` }, 404);
  });
  return log;
}

const queuePositionLabels = [
  { code: 'en', first: 'Queue item 1 of 2', second: 'Queue item 2 of 2' },
  { code: 'uz', first: 'Navbatdagi element: 1 / 2', second: 'Navbatdagi element: 2 / 2' },
  { code: 'ru', first: 'Элемент очереди 1 из 2', second: 'Элемент очереди 2 из 2' },
  { code: 'uz-Cyrl', first: 'Навбатдаги элемент: 1 / 2', second: 'Навбатдаги элемент: 2 / 2' }
] as const;

const planPagerLabels = [
  { code: 'en', first: 'Queue item 1 of 25', last: 'Queue item 25 of 25', next: 'Next plans', previous: 'Previous plans', page: 'Showing plan review page 2.' },
  { code: 'uz', first: 'Navbatdagi element: 1 / 25', last: 'Navbatdagi element: 25 / 25', next: 'Keyingi rejalar', previous: 'Oldingi rejalar', page: 'Rejalarni koʻrib chiqish navbatining 2-sahifasi koʻrsatilmoqda.' },
  { code: 'ru', first: 'Элемент очереди 1 из 25', last: 'Элемент очереди 25 из 25', next: 'Следующие планы', previous: 'Предыдущие планы', page: 'Показана страница 2 очереди проверки планов.' },
  { code: 'uz-Cyrl', first: 'Навбатдаги элемент: 1 / 25', last: 'Навбатдаги элемент: 25 / 25', next: 'Кейинги режалар', previous: 'Олдинги режалар', page: 'Режаларни кўриб чиқиш навбатининг 2-саҳифаси кўрсатилмоқда.' }
] as const;

function planJob(index: number) {
  return {
    job_id: `job-${String(index).padStart(3, '0')}`,
    patient_id: 1000 + index,
    status: 'succeeded',
    created_at: '2026-07-28T08:00:00Z',
    verdict: 'caution',
    escalation_level: 'escalated'
  };
}

for (const locale of queuePositionLabels) {
  test(`indistinguishable plan jobs receive a localized visible queue position in ${locale.code}`, async ({ page }) => {
    await page.addInitScript((language) => localStorage.setItem('uzcure.lang', language), locale.code);
    await mockInbox(page, [
      { job_id: 'aaaaaaaaaaaaaaaa', patient_id: 148, status: 'succeeded', created_at: '2026-07-28T08:00:00Z', verdict: 'caution', escalation_level: 'escalated' },
      { job_id: 'bbbbbbbbbbbbbbbb', patient_id: 148, status: 'succeeded', created_at: '2026-07-28T08:00:00Z', verdict: 'caution', escalation_level: 'escalated' }
    ]);
    await page.goto(`${basePath}/dashboard/inbox?view=alerts`, { waitUntil: 'domcontentloaded' });
    await expect(page.getByText(locale.first, { exact: true })).toBeVisible();
    await expect(page.getByText(locale.second, { exact: true })).toBeVisible();
    await expect(page.getByText(/aaaaaaaa|bbbbbbbb/)).toHaveCount(0);
  });
}

for (const locale of planPagerLabels) {
  test(`plan queue is bounded, semantic, cursor-paged, and focus-managed in ${locale.code}`, async ({ page }) => {
    await page.addInitScript((language) => localStorage.setItem('uzcure.lang', language), locale.code);
    const log = await mockInbox(page, Array.from({ length: 25 }, (_, index) => planJob(index + 1)));
    await page.goto(`${basePath}/dashboard/inbox?view=alerts`, { waitUntil: 'domcontentloaded' });

    const queue = page.locator('section[aria-labelledby="plan-review-queue"]');
    await expect(queue.locator('tbody > tr')).toHaveCount(24); // the queue is a table (Part 7 cycle 2)
    await expect(queue.getByText(locale.first, { exact: true })).toBeVisible();
    await queue.getByRole('button', { name: locale.next }).dblclick();
    await expect(queue.locator('tbody > tr')).toHaveCount(1);
    await expect(queue.getByText(locale.last, { exact: true })).toBeVisible();
    await expect(queue.getByRole('heading')).toBeFocused();
    await expect(queue.getByRole('status')).toContainText(locale.page);
    await expect(queue.getByRole('button', { name: locale.previous })).toBeEnabled();
    expect(log.jobCursors).toEqual([null, 'page-2']);
  });
}

test('plan pagination survives Inbox severity filtering and can return to its first cursor', async ({ page }) => {
  const log = await mockInbox(page, Array.from({ length: 25 }, (_, index) => planJob(index + 1)));
  await page.goto(`${basePath}/dashboard/inbox?view=alerts`, { waitUntil: 'domcontentloaded' });
  await page.getByRole('button', { name: 'Next plans' }).click();
  await expect(page.getByText('Queue item 25 of 25', { exact: true })).toBeVisible();
  await page.getByRole('button', { name: 'Routine · 24 · 24 unread' }).click();
  await expect(page.getByText('Queue item 25 of 25', { exact: true })).toBeVisible();
  await page.getByRole('button', { name: 'Previous plans' }).click();
  await expect(page.getByText('Queue item 1 of 25', { exact: true })).toBeVisible();
  expect(log.jobCursors).toEqual([null, 'page-2', null]);
});

test('plan queue failure is isolated and retry restores a valid empty state', async ({ page }) => {
  await mockInbox(page);
  let attempts = 0;
  await page.route('**/api/plans/jobs?**', async (route) => {
    attempts += 1;
    if (attempts === 1) {
      return route.fulfill({ status: 503, contentType: 'application/json', body: '{"detail":"unavailable"}' });
    }
    return route.fulfill({
      status: 200,
      contentType: 'application/json',
      body: JSON.stringify({ items: [], total: 0, limit: 24, has_next: false, next_cursor: null })
    });
  });
  await page.goto(`${basePath}/dashboard/inbox?view=alerts`, { waitUntil: 'domcontentloaded' });
  await expect(page.getByText('Oxygen saturation decline')).toBeVisible();
  await expect(page.getByText('Plans awaiting review could not be loaded.', { exact: true })).toBeVisible();
  await page.getByRole('button', { name: 'Try loading plans again' }).click();
  await expect(page.getByText('No generated plans currently require review.')).toBeVisible();
  await expect(page.getByText('Oxygen saturation decline')).toBeVisible();
  expect(attempts).toBe(2);
});

const locales = [
  { code: 'en', label: 'Clinical alert | Critical | Safety' },
  { code: 'uz', label: 'Klinik ogohlantirish | Kritik | Xavfsizlik' },
  { code: 'ru', label: 'Клиническое оповещение | Критическая | Безопасность' },
  { code: 'uz-Cyrl', label: 'Клиник огоҳлантириш | Критик | Хавфсизлик' }
] as const;

for (const locale of locales) {
  test(`controlled inbox vocabulary is localized in ${locale.code}`, async ({ page }) => {
    await page.addInitScript((language) => localStorage.setItem('myrehab_lang', language), locale.code);
    await mockInbox(page);
    await page.goto(`${basePath}/dashboard/inbox?view=alerts`, { waitUntil: 'domcontentloaded' });
    await expect(page.getByText(locale.label, { exact: true })).toBeVisible();
    await expect(page.getByText('alert | critical | safety', { exact: true })).toHaveCount(0);
  });
}

test('load more is server-backed, race-safe, de-duplicated, and preserves supporting requests', async ({ page }) => {
  const log = await mockInbox(page);
  await page.goto(`${basePath}/dashboard/inbox?view=alerts`, { waitUntil: 'domcontentloaded' });
  const more = page.getByRole('button', { name: 'Show 24 more' });
  await expect(more).toBeVisible();
  await more.dblclick();
  await expect(page.getByRole('button', { name: 'Loading more notifications…' })).toBeDisabled();
  await expect(page.getByText('Reja koʻrib chiqishga tayyor')).toBeVisible();
  await expect(page.getByText('Notification | Unspecified severity | Other category')).toBeVisible();
  await expect(page.getByText('Oxygen saturation decline')).toHaveCount(1);
  await expect(page.getByText('Showing 1 of 25.')).toHaveCount(0);
  expect(log.inboxPages).toEqual([1, 2]);
  expect(log.summary).toBe(1);
  expect(log.jobs).toBe(1);
});

/* The API renders notification templates for the reader's script: inbox.py takes
   lang=uz-Cyrl and notification_templates.render() transliterates the Uzbek
   template (all 95 templates come back with no Latin words). A note telling a
   Cyrillic reader that templates arrive in Latin script would be false, so the
   screen must ask for uz-Cyrl on every page and must not make that claim. */
test('Uzbek Cyrillic requests its own script on every page and makes no false Latin-template claim', async ({ page }) => {
  await page.addInitScript(() => localStorage.setItem('myrehab_lang', 'uz-Cyrl'));
  const log = await mockInbox(page);
  await page.goto(`${basePath}/dashboard/inbox?view=alerts`, { waitUntil: 'domcontentloaded' });
  await page.getByRole('button', { name: /Яна 24 тасини кўрсатиш/ }).click();
  await expect.poll(() => log.inboxPages).toEqual([1, 2]);
  expect(log.inboxLangs).toEqual(['uz-Cyrl', 'uz-Cyrl']);
  await expect(page.getByText(/лотин ёзувида/)).toHaveCount(0);
});

test('severity selection and subsequent pages retain one server-side filter', async ({ page }) => {
  const log = await mockInbox(page);
  await page.goto(`${basePath}/dashboard/inbox?view=alerts`, { waitUntil: 'domcontentloaded' });
  await page.getByRole('button', { name: 'Routine · 24 · 24 unread' }).click();
  await expect(page.getByRole('button', { name: 'Routine · 24 · 24 unread' })).toHaveAttribute('aria-pressed', 'true');
  await page.getByRole('button', { name: 'Show 24 more' }).click();
  await expect(page.getByText('Reja koʻrib chiqishga tayyor')).toBeVisible();
  expect(log.inboxPages).toEqual([1, 1, 2]);
  expect(log.severities).toEqual([null, 'normal', 'normal']);
  expect(log.summary).toBe(1);
  expect(log.jobs).toBe(1);
});
