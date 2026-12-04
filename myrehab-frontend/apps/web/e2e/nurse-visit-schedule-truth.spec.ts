import { expect, test, type Page } from '@playwright/test';

/**
 * Nurse caseload and home-visit surfaces describe each patient's actual visits.
 *
 * Reproduced on the local stack (seeded nurse +998901234503):
 *   GET /api/nurse/patients -> [{"patient_id":1,"patient_name":"Test Patient",...}]
 *   GET /api/nurse-visits/  -> one visit, scheduled_date 2026-09-18 (tomorrow), status scheduled
 *   /dashboard/nurse-patients: the patient card's status chip read "Assigned patients" (the page label);
 *   /dashboard/nurse-home-visits: requested only the UTC day and said "No visits" with a visit assigned.
 *
 * The device clock is fixed to 02:30 in Asia/Tashkent (UTC+5), when the UTC day is still
 * the previous calendar day — the window in which the UTC query diverged from Today.
 * Boundary-mocked (Layer B) with the local API's payload shapes.
 */
const basePath = process.env.NEXT_PUBLIC_BASE_PATH ?? '';

test.use({ timezoneId: 'Asia/Tashkent' });

const locales = [
  { code: 'en', assigned: 'Assigned patients', next: 'Next visit', scheduled: 'Scheduled', none: 'No open visit scheduled', upcoming: 'Upcoming visits', today: "Today's home visit schedule", patronage: 'Patronage', homeRehab: 'Home rehab' },
  { code: 'ru', assigned: 'Назначенные пациенты', next: 'Следующий визит', scheduled: 'Запланирован', none: 'Открытых запланированных визитов нет', upcoming: 'Предстоящие визиты', today: 'График визитов на дом на сегодня', patronage: 'Патронаж', homeRehab: 'Реабилитация на дому' },
  { code: 'uz', assigned: 'Biriktirilgan bemorlar', next: 'Keyingi tashrif', scheduled: 'Rejalashtirilgan', none: 'Ochiq rejalashtirilgan tashrif yoʻq', upcoming: 'Kelgusi tashriflar', today: 'Bugungi uyga tashrif jadvali', patronage: 'Patronaj', homeRehab: 'Uyda reabilitatsiya' },
  { code: 'uz-Cyrl', assigned: 'Бириктирилган беморлар', next: 'Кейинги ташриф', scheduled: 'Режалаштирилган', none: 'Очиқ режалаштирилган ташриф йўқ', upcoming: 'Келгуси ташрифлар', today: 'Бугунги уйга ташриф жадвали', patronage: 'Патронаж', homeRehab: 'Уйда реабилитация' },
] as const;

async function mockNurse(page: Page, language: string) {
  // 2026-09-18 02:30 in Tashkent is 2026-09-17 21:30 UTC.
  await page.clock.setFixedTime(new Date('2026-09-17T21:30:00Z'));
  await page.addInitScript((code) => localStorage.setItem('myrehab_lang', code), language);
  await page.route('**/api/auth/session-context', (route) => route.fulfill({ json: { role: 'nurse', full_name: 'O3 Nurse', current_clinic_slug: 'main', authenticated: true } }));
  await page.route('**/api/nurse/patients', (route) => route.fulfill({ json: [
    { patient_id: 1, patient_name: 'O3 Gulnora Rahmatullayeva-Saidaxmedova', full_name: 'O3 Gulnora Rahmatullayeva-Saidaxmedova' },
    { patient_id: 2, patient_name: 'O3 Евгения Станиславовна Добровольская', full_name: 'O3 Евгения Станиславовна Добровольская' },
  ] }));
  const visits = [
    { id: 11, patient_id: 1, patient_name: 'O3 Gulnora Rahmatullayeva-Saidaxmedova', patient_address: 'O3 Chilonzor 9-kvartal, 14-uy', visit_type: 'patronage', scheduled_date: '2026-09-18', scheduled_time: '10:00', status: 'scheduled', priority: 'medium' },
    { id: 12, patient_id: 1, patient_name: 'O3 Gulnora Rahmatullayeva-Saidaxmedova', patient_address: 'O3 Chilonzor 9-kvartal, 14-uy', visit_type: 'home_rehab', scheduled_date: '2026-09-21', scheduled_time: '09:30', status: 'scheduled', priority: 'low' },
    { id: 13, patient_id: 2, patient_name: 'O3 Евгения Станиславовна Добровольская', patient_address: 'O3 Yunusobod', visit_type: 'patronage', scheduled_date: '2026-09-10', scheduled_time: '11:00', status: 'completed', priority: 'medium' },
  ];
  await page.route('**/api/nurse-visits/**', (route) => {
    const url = new URL(route.request().url());
    const day = url.searchParams.get('date_filter');
    return route.fulfill({ json: day ? visits.filter((visit) => visit.scheduled_date === day) : visits });
  });
}

for (const locale of locales) {
  test(`nurse patient cards state each patient's own next visit (${locale.code})`, async ({ page }) => {
    await mockNurse(page, locale.code);
    await page.goto(`${basePath}/dashboard/nurse-patients`, { waitUntil: 'domcontentloaded' });
    // One table row per patient (the roster was rebuilt from cards into the workbench list card).
    const rows = page.locator('tr[data-patient-id]');
    await expect(rows).toHaveCount(2);
    await expect(page.locator('main').getByRole('columnheader', { name: locale.next })).toBeVisible();
    const cells = page.getByTestId('nurse-patient-next-visit');
    for (const cell of [cells.nth(0), cells.nth(1)]) {
      await expect(cell).not.toHaveText(locale.assigned);
    }
    const first = rows.filter({ hasText: 'O3 Gulnora' });
    await expect(first.getByTestId('nurse-patient-next-visit')).toContainText('10:00');
    await expect(first).toContainText(locale.scheduled);
    await expect(rows.filter({ hasText: 'O3 Евгения' }).getByTestId('nurse-patient-next-visit')).toHaveText(locale.none);
  });

  test(`nurse home visits show the device day, upcoming and completed visits (${locale.code})`, async ({ page }) => {
    await mockNurse(page, locale.code);
    const dayFilters: string[] = [];
    page.on('request', (request) => {
      const day = request.url().includes('/api/nurse-visits') ? new URL(request.url()).searchParams.get('date_filter') : null;
      if (day) dayFilters.push(day);
    });
    const visitsRead = page.waitForResponse((response) => response.url().includes('/api/nurse-visits'));
    await page.goto(`${basePath}/dashboard/nurse-home-visits`, { waitUntil: 'domcontentloaded' });
    await visitsRead;
    // The UTC day (2026-09-17) is not this nurse's day.
    expect(dayFilters).not.toContain('2026-09-17');
    const today = page.locator('[data-visit-group="today"]');
    await expect(today).toContainText(locale.today);
    await expect(today.locator('[data-visit-id]')).toHaveCount(1);
    await expect(today.locator('[data-visit-id]')).toContainText('10:00');
    const upcoming = page.locator('[data-visit-group="upcoming"]');
    await expect(upcoming).toContainText(locale.upcoming);
    await expect(upcoming.locator('[data-visit-id]')).toHaveCount(1);
    await expect(page.locator('[data-visit-group="closed"] [data-visit-id]')).toHaveCount(1);
    // Visit types come from the corpus, not the enum with underscores removed.
    await expect(page.locator('main')).not.toContainText(/home rehab|\bpatronage\b/);
    await expect(today.locator('[data-visit-type]')).toHaveText(locale.patronage);
    await expect(upcoming.locator('[data-visit-type]')).toHaveText(locale.homeRehab);
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= document.documentElement.clientWidth)).toBe(true);
  });
}
