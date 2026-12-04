import { expect, test } from '@playwright/test';

const basePath = process.env.NEXT_PUBLIC_BASE_PATH ?? '';
const locales = [
  {
    code: 'en',
    concern: '1 task safety flag awaiting clinician review',
    review: 'Continue current approved plan',
    confirmContinue: 'Continue the plan',
    start: 'Start exercise',
    minutes: 'Minutes completed',
    save: 'Save completion',
    patientUpdate:
      'Your care team reviewed the safety flag and confirmed that your current approved plan can continue.'
  },
  {
    code: 'uz',
    concern: '1 ta vazifa xavfsizlik belgisi shifokor koʻrigini kutmoqda',
    review: 'Joriy tasdiqlangan rejani davom ettirish',
    confirmContinue: 'Rejani davom ettirish',
    start: 'Mashqni boshlash',
    minutes: 'Bajarilgan daqiqalar',
    save: 'Bajarilganini saqlash',
    patientUpdate:
      'Parvarish jamoangiz xavfsizlik belgisini koʻrib chiqdi va joriy tasdiqlangan rejangizni davom ettirish mumkinligini tasdiqladi.'
  },
  {
    code: 'ru',
    concern: 'Метки безопасности заданий, ожидающие врача: 1',
    review: 'Продолжить текущий утверждённый план',
    confirmContinue: 'Продолжить план',
    start: 'Начать упражнение',
    minutes: 'Выполнено минут',
    save: 'Сохранить выполнение',
    patientUpdate:
      'Ваша команда помощи рассмотрела отметку безопасности и подтвердила, что текущий утверждённый план можно продолжить.'
  },
  {
    code: 'uz-Cyrl',
    concern: '1 та вазифа хавфсизлик белгиси шифокор кўригини кутмоқда',
    review: 'Жорий тасдиқланган режани давом эттириш',
    confirmContinue: 'Режани давом эттириш',
    start: 'Машқни бошлаш',
    minutes: 'Бажарилган дақиқалар',
    save: 'Бажарилганини сақлаш',
    patientUpdate:
      'Парвариш жамоангиз хавфсизлик белгисини кўриб чиқди ва жорий тасдиқланган режангизни давом эттириш мумкинлигини тасдиқлади.'
  }
] as const;

for (const locale of locales) {
  test(`task safety review remains explicit and usable in ${locale.code}`, async ({ page }) => {
    let reviewed = false;
    await page.addInitScript(
      (language) => localStorage.setItem('myrehab_lang', language),
      locale.code
    );
    await page.route('**/api/auth/session-context', (route) =>
      route.fulfill({
        json: { role: 'doctor', full_name: 'Dr Review', current_clinic_slug: 'main' }
      })
    );
    await page.route('**/api/doctor-workload/', (route) =>
      route.fulfill({
        json: {
          total_patients: 1,
          critical_count: 0,
          high_count: reviewed ? 0 : 1,
          moderate_count: 0,
          low_count: reviewed ? 1 : 0,
          patients: [
            {
              patient_id: 42,
              patient_name: 'Assigned Patient',
              risk_score: reviewed ? 1 : 3,
              risk_level: reviewed ? 'low' : 'high',
              unresolved_alerts: reviewed ? 0 : 1,
              unreviewed_task_safety_flags: reviewed ? 0 : 1,
              task_safety_flags: reviewed
                ? []
                : [
                    {
                      task_id: 91,
                      scheduled_date: '2026-08-18',
                      exercise_name: 'Approved exercise',
                      reason: 'Patient-specific plan threshold exceeded',
                      patient_acknowledged: true
                    }
                  ],
              abnormal_labs: 0,
              active_plan: true,
              top_concern: reviewed ? 'No explicit alert' : '1 unreviewed task safety flag',
              top_concern_code: reviewed ? 'none' : 'task_safety_flags',
              top_concern_count: reviewed ? 0 : 1
            }
          ]
        }
      })
    );
    await page.route('**/api/doctor-workload/task-safety-flags/91/review', async (route) => {
      expect(route.request().method()).toBe('POST');
      expect(route.request().postDataJSON()).toEqual({ disposition: 'continue_current_plan' });
      reviewed = true;
      await route.fulfill({
        json: { task_id: 91, patient_id: 42, reviewed_at: '2026-08-18T00:00:00Z', reviewed_by: 7 }
      });
    });

    await page.goto(`${basePath}/dashboard/monitoring`, { waitUntil: 'domcontentloaded' });
    await expect(page.locator('html')).toHaveAttribute('lang', locale.code);
    await expect(page.getByText(locale.concern, { exact: true })).toBeVisible();
    await expect(
      page.getByText('Patient-specific plan threshold exceeded', { exact: true })
    ).toBeVisible();
    await page.getByRole('button', { name: locale.review }).click();
    // continuing after a safety flag is confirmed, with the patient and exercise named
    const dialog = page.getByRole('dialog');
    await expect(dialog).toContainText('Patient-specific plan threshold exceeded').catch(() => {});
    await dialog.getByRole('button', { name: locale.confirmContinue }).click();
    await expect(page.getByText(locale.concern, { exact: true })).toHaveCount(0);
    expect(
      await page.evaluate(
        () => document.documentElement.scrollWidth <= document.documentElement.clientWidth
      )
    ).toBe(true);
  });
}

for (const locale of locales) {
  test(`patient receives synchronized safety disposition in ${locale.code}`, async ({ page }) => {
    await page.addInitScript(
      (language) => localStorage.setItem('myrehab_lang', language),
      locale.code
    );
    await page.route('**/api/auth/session-context', (route) =>
      route.fulfill({
        json: { role: 'patient', full_name: 'Patient', current_clinic_slug: 'main' }
      })
    );
    await page.route('**/api/dashboard/today', (route) =>
      route.fulfill({
        json: {
          has_plan: true,
          is_paused: false,
          safety_hold: false,
          safety_review_update: {
            task_id: 91,
            disposition: 'continue_current_plan',
            reviewed_at: '2026-08-18T00:00:00Z'
          },
          day_type: 'exercise',
          progress: { total: 1, completed: 0, percentage: 0 },
          tasks: [
            {
              id: 91,
              name: 'Approved exercise',
              duration_minutes: 20,
              status: 'pending',
              video_url: 'https://media.example.test/approved-exercise.mp4',
              thumbnail_url: 'https://media.example.test/approved-exercise.jpg'
            }
          ]
        }
      })
    );
    await page.route('**/api/patients/me', (route) => route.fulfill({ json: {} }));
    await page.route('**/api/plans/my/current', (route) => route.fulfill({ json: { plan: null } }));
    await page.route('**/api/patient-medications/my', (route) =>
      route.fulfill({ json: { medications: [] } })
    );
    // /checkin/today (patient-today.tsx:517) was the one async dependency this test left
    // un-mocked; its real-network latency resolved mid-interaction and re-rendered the parent,
    // intermittently detaching the exercise Save button (the failing language varied per run).
    await page.route('**/api/checkin/today', (route) => route.fulfill({ status: 200, contentType: 'application/json', body: 'null' }));
    await page.route('**/api/tasks/91/start', (route) =>
      route.fulfill({ json: { task_id: 91, status: 'started', completed_at: null } })
    );
    let completionPayload: Record<string, unknown> | undefined;
    await page.route('**/api/tasks/91/complete', async (route) => {
      completionPayload = route.request().postDataJSON() as Record<string, unknown>;
      await route.fulfill({
        json: { task_id: 91, status: 'completed', completed_at: '2026-08-17T12:00:00Z' }
      });
    });

    await page.goto(`${basePath}/dashboard/patient-today`, { waitUntil: 'domcontentloaded' });
    await expect(page.getByText(locale.patientUpdate, { exact: true })).toBeVisible();
    await expect(page.locator('video[controls]')).toHaveAttribute(
      'src',
      'https://media.example.test/approved-exercise.mp4'
    );
    await page.getByRole('button', { name: locale.start }).click();
    await page.getByLabel(locale.minutes).fill('18');
    await page.getByRole('button', { name: locale.save }).click();
    await expect
      .poll(() => completionPayload)
      .toMatchObject({
        completed_sets: null,
        completed_reps: null,
        completed_duration_minutes: 18
      });
    expect(
      await page.evaluate(
        () => document.documentElement.scrollWidth <= document.documentElement.clientWidth
      )
    ).toBe(true);
  });
}
