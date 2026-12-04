import { expect, test, type Page } from '@playwright/test';

/**
 * Caregiver surfaces state what the server measured, in the reader's language.
 *
 * Reproduced on the local stack (seeded caregiver +998901234504, patient 1):
 *   GET /api/caregivers/patient/1/progress ->
 *     {"recent_compliance":{"completed":0,"total":0,"rate":0.0}}
 *   /dashboard/caregiver-progress rendered "0% recent completion";
 *   GET /api/caregivers/dashboard -> "relationship":"family"
 *   /dashboard/caregiver rendered "family" while /dashboard/caregiver-today rendered "Family".
 *
 * Boundary-mocked (Layer B): the API payloads are the exact shapes the local API returned.
 */
const basePath = process.env.NEXT_PUBLIC_BASE_PATH ?? '';

const locales = [
  { code: 'en', family: 'Family', notMeasured: 'No tasks scheduled yet — completion is not measured', completedOf: '3 of 4 recent tasks completed', completion: '75% recent completion', notRecorded: 'Relationship not recorded' },
  { code: 'ru', family: 'Семья', notMeasured: 'Запланированных задач пока нет — выполнение не измеряется', completedOf: 'Выполнено 3 из 4 недавних задач', completion: '75% недавнее выполнение', notRecorded: 'Отношение не указано' },
  { code: 'uz', family: 'Oila', notMeasured: 'Hali rejalashtirilgan vazifa yoʻq — bajarilish oʻlchanmaydi', completedOf: 'Soʻnggi 4 ta vazifadan 3 tasi bajarilgan', completion: '75% soʻnggi bajarilish', notRecorded: 'Munosabat koʻrsatilmagan' },
  { code: 'uz-Cyrl', family: 'Оила', notMeasured: 'Ҳали режалаштирилган вазифа йўқ — бажарилиш ўлчанмайди', completedOf: 'Сўнгги 4 та вазифадан 3 таси бажарилган', completion: '75% сўнгги бажарилиш', notRecorded: 'Муносабат кўрсатилмаган' },
] as const;

const linked = [
  { patient_id: 1, patient_name: 'O3 Nodira Abdurahmonova-Karimova', relationship: 'family', permissions: { can_view_progress: true, can_view_exercises: true, can_view_pain_reports: true, can_message_doctor: false } },
  { patient_id: 2, patient_name: 'O3 Александр Константинович Верещагин', relationship: 'qizi', permissions: { can_view_progress: true, can_view_exercises: false, can_view_pain_reports: false, can_message_doctor: false } },
  { patient_id: 3, patient_name: 'O3 Patient without relationship', relationship: null, permissions: { can_view_progress: true, can_view_exercises: false, can_view_pain_reports: false, can_message_doctor: false } },
];

async function mockCaregiver(page: Page, language: string) {
  await page.addInitScript((code) => localStorage.setItem('myrehab_lang', code), language);
  await page.route('**/api/auth/session-context', (route) => route.fulfill({ json: { role: 'caregiver', full_name: 'O3 Caregiver', current_clinic_slug: 'main', authenticated: true } }));
  await page.route('**/api/caregivers/dashboard', (route) => route.fulfill({ json: { patients: linked, alerts: null } }));
  // Patient 1: nothing scheduled — the exact local-API payload (rate 0.0 with total 0).
  await page.route('**/api/caregivers/patient/1/progress', (route) => route.fulfill({ json: { patient_id: 1, current_streak: 0, total_points: 0, level: 1, recent_compliance: { completed: 0, total: 0, rate: 0.0 } } }));
  // Patient 2: a real measurement.
  await page.route('**/api/caregivers/patient/2/progress', (route) => route.fulfill({ json: { patient_id: 2, current_streak: 2, total_points: 40, level: 1, recent_compliance: { completed: 3, total: 4, rate: 75.0 } } }));
  // Patient 3: the corrected contract (PR #94 class): rate null when nothing was scheduled.
  await page.route('**/api/caregivers/patient/3/progress', (route) => route.fulfill({ json: { patient_id: 3, current_streak: 0, total_points: 0, level: 1, recent_compliance: { completed: 0, total: 0, rate: null } } }));
}

for (const locale of locales) {
  test(`caregiver progress never prints a completion rate without scheduled tasks (${locale.code})`, async ({ page }) => {
    await mockCaregiver(page, locale.code);
    await page.goto(`${basePath}/dashboard/caregiver-progress`, { waitUntil: 'domcontentloaded' });
    // Each person is one `[data-caregiver-progress]` card (2026-09-25 rebuild);
    // the legacy `workflow-card` / `.eyebrow` hook classes are gone.
    const cards = page.locator('[data-caregiver-progress]');
    await expect(cards).toHaveCount(3);
    const unscheduled = cards.filter({ hasText: 'O3 Nodira' });
    await expect(unscheduled).toContainText(locale.notMeasured);
    await expect(unscheduled).not.toContainText('%');
    await expect(cards.filter({ hasText: 'O3 Patient without relationship' })).toContainText(locale.notMeasured);
    await expect(cards.filter({ hasText: 'O3 Patient without relationship' })).not.toContainText('%');
    const measured = cards.filter({ hasText: 'O3 Александр' });
    // The rate is its own figure on the card (2026-09-25), named by the field it came from.
    await expect(measured.locator('[data-uz-source="recent_compliance.rate"]')).toHaveText('75%');
    await expect(measured).toContainText(locale.completedOf);
    // Relationship: the recorded word in the reader's language; free text as recorded.
    await expect(unscheduled.locator('[data-relationship]')).toHaveText(locale.family);
    await expect(measured.locator('[data-relationship]')).toHaveText('Qizi');
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= document.documentElement.clientWidth)).toBe(true);
  });

  test(`caregiver overview and today's care render one relationship label (${locale.code})`, async ({ page }) => {
    await mockCaregiver(page, locale.code);
    await page.goto(`${basePath}/dashboard/caregiver`, { waitUntil: 'domcontentloaded' });
    // The overview lists each patient as a card (2026-09-25 redesign), each
    // carrying its relationship line under `data-relationship`.
    const rows = page.locator('[data-caregiver-patient]');
    await expect(rows).toHaveCount(3);
    await expect(rows.nth(0).locator('[data-relationship]')).toHaveText(locale.family);
    await expect(rows.nth(1).locator('[data-relationship]')).toHaveText('Qizi');
    await expect(rows.nth(2).locator('[data-relationship]')).toContainText('—');
    await expect(page.locator('main')).not.toContainText(/\bfamily\b/);

    await page.goto(`${basePath}/dashboard/caregiver-today`, { waitUntil: 'domcontentloaded' });
    const cards = page.locator('main [data-caregiver-patient]');
    await expect(cards).toHaveCount(3);
    await expect(cards.nth(0)).toContainText(locale.family);
    await expect(cards.nth(1)).toContainText('Qizi');
    await expect(cards.nth(2)).toContainText(locale.notRecorded);
  });
}
