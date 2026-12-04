import { expect, test } from '@playwright/test';

const basePath = process.env.NEXT_PUBLIC_BASE_PATH ?? '';
const locales = [
  {
    code: 'en',
    title: 'Recent verified execution',
    actual: 'Actual',
    source: 'Patient · offline sync',
    awaiting: 'Awaiting clinician review'
  },
  {
    code: 'uz',
    title: 'Soʻnggi tasdiqlangan bajarilish',
    actual: 'Amalda',
    source: 'Bemor · oflayn sinxronlash',
    awaiting: 'Shifokor koʻrigini kutmoqda'
  },
  {
    code: 'ru',
    title: 'Последнее подтверждённое выполнение',
    actual: 'Фактически',
    source: 'Пациент · офлайн-синхронизация',
    awaiting: 'Ожидает рассмотрения врачом'
  },
  {
    code: 'uz-Cyrl',
    title: 'Сўнгги тасдиқланган бажарилиш',
    actual: 'Амалда',
    source: 'Бемор · офлайн синхронлаш',
    awaiting: 'Шифокор кўригини кутмоқда'
  }
] as const;

for (const locale of locales) {
  test(`clinician sees persisted actual dose and completion provenance in ${locale.code}`, async ({
    page
  }) => {
    await page.addInitScript(
      (language) => localStorage.setItem('myrehab_lang', language),
      locale.code
    );
    await page.route('**/api/auth/session-context', (route) =>
      route.fulfill({
        json: { role: 'doctor', full_name: 'Dr Trace', current_clinic_slug: 'main' }
      })
    );
    await page.route('**/api/doctor-patient/my', (route) =>
      route.fulfill({
        json: [
          {
            patient_id: 42,
            name: 'Assigned Patient',
            diagnosis: 'Recorded diagnosis',
            assignment_role: 'primary'
          }
        ]
      })
    );
    await page.route('**/api/doctor-patient/patient/42/chart?lang=*', (route) =>
      route.fulfill({
        json: {
          patient_id: 42,
          medications: [],
          active_medication_count: 0,
          recent_symptoms: [],
          alerts: [],
          alert_count: 0,
          mdt_owner: null,
          recent_task_executions: [
            {
              task_id: 91,
              exercise_name: 'Registry exercise',
              scheduled_date: '2026-08-17',
              status: 'flagged',
              prescribed_sets: 3,
              prescribed_reps: 10,
              prescribed_duration_minutes: null,
              completed_sets: 2,
              completed_reps: 8,
              completed_duration_minutes: null,
              pain_level_before: 2,
              pain_level_after: 6,
              difficulty_rating: 3,
              completed_at: '2026-08-17T10:30:00Z',
              recording_source: 'offline_patient',
              assistance_level: null,
              red_flag_triggered: true,
              clinician_reviewed_at: null,
              clinician_review_disposition: null
            }
          ]
        }
      })
    );
    await page.route('**/api/plans/patient/42', (route) => route.fulfill({ json: [] }));

    await page.goto(`${basePath}/dashboard/patient-chart?patient_id=42`, {
      waitUntil: 'domcontentloaded'
    });
    /* The section and its table both carry the section title (the table is
       labelled by the heading it sits under); the rows are in the table. */
    const executions = page.getByRole('table', { name: locale.title });
    await expect(executions).toBeVisible();
    await expect(executions).toContainText(locale.actual);
    await expect(executions).toContainText('2');
    await expect(executions).toContainText('8');
    await expect(executions).toContainText(locale.source);
    await expect(executions).toContainText(locale.awaiting);
    expect(
      await page.evaluate(
        () => document.documentElement.scrollWidth <= document.documentElement.clientWidth
      )
    ).toBe(true);
  });
}
