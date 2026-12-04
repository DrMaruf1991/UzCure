import { expect, test } from '@playwright/test';
import { chooseOption } from './support/kit-select';

const basePath = process.env.NEXT_PUBLIC_BASE_PATH ?? '';
const locales = [
  {
    code: 'en',
    assistance: 'Assistance level',
    moderate: 'Moderate assistance',
    minutes: 'Minutes completed',
    log: 'Log completion',
    blocked: 'This task cannot be logged until the care team clears it.'
  },
  {
    code: 'uz',
    assistance: 'Yordam darajasi',
    moderate: 'Oʻrtacha yordam',
    minutes: 'Bajarilgan daqiqalar',
    log: 'Bajarilishini qayd etish',
    blocked: 'Parvarish jamoasi ruxsat bermaguncha bu vazifani qayd etib boʻlmaydi.'
  },
  {
    code: 'ru',
    assistance: 'Уровень помощи',
    moderate: 'Умеренная помощь',
    minutes: 'Выполнено минут',
    log: 'Отметить выполнение',
    blocked: 'Эту задачу нельзя зарегистрировать, пока лечащая команда не снимет ограничение.'
  },
  {
    code: 'uz-Cyrl',
    assistance: 'Ёрдам даражаси',
    moderate: 'Ўртача ёрдам',
    minutes: 'Бажарилган дақиқалар',
    log: 'Бажарилишини қайд этиш',
    blocked: 'Парвариш жамоаси рухсат бермагунча бу вазифани қайд этиб бўлмайди.'
  }
] as const;

for (const locale of locales) {
  test(`caregiver records observed duration through protected task lifecycle in ${locale.code}`, async ({
    page
  }) => {
    let completed = false;
    let completionPayload: Record<string, unknown> | undefined;
    await page.addInitScript(
      (language) => localStorage.setItem('myrehab_lang', language),
      locale.code
    );
    await page.route('**/api/auth/session-context', (route) =>
      route.fulfill({
        json: { role: 'caregiver', full_name: 'Caregiver', current_clinic_slug: 'main' }
      })
    );
    await page.route('**/api/caregivers/tasks/today', (route) =>
      route.fulfill({
        json: [
          {
            id: 91,
            patient_id: 42,
            exercise_name: 'Approved walking session',
            prescribed_sets: null,
            prescribed_reps: null,
            prescribed_duration_minutes: 20,
            stop_if_pain_exceeds: 4,
            precautions: 'Walk with the frame; a chair within reach.',
            contraindications: 'Not on a day with chest pain.',
            status: completed ? 'completed' : 'pending',
            is_completed: completed,
            scheduled_date: '2026-08-18'
          },
          {
            id: 92,
            patient_id: 42,
            exercise_name: 'Held exercise',
            prescribed_sets: 2,
            prescribed_reps: 8,
            prescribed_duration_minutes: null,
            status: 'flagged',
            is_completed: false,
            scheduled_date: '2026-08-18'
          }
        ]
      })
    );
    await page.route('**/api/caregivers/patient/42/task/91/log', async (route) => {
      completionPayload = route.request().postDataJSON() as Record<string, unknown>;
      completed = true;
      await route.fulfill({
        json: {
          success: true,
          task_id: 91,
          assistance_level: 'moderate',
          logged_by: 'Caregiver',
          logged_at: '2026-08-18T00:00:00Z'
        }
      });
    });

    await page.goto(`${basePath}/dashboard/caregiver-plan`, { waitUntil: 'domcontentloaded' });
    await chooseOption(page.getByLabel(locale.assistance), 'moderate');
    await page.getByLabel(locale.minutes).fill('18');
    await page.getByRole('button', { name: locale.log }).click();

    await expect
      .poll(() => completionPayload)
      .toMatchObject({
        assistance_level: 'moderate',
        completed_sets: null,
        completed_reps: null,
        completed_duration_minutes: 18
      });
    await expect(page.getByText(locale.blocked, { exact: true })).toBeVisible();
    expect(
      await page.evaluate(
        () => document.documentElement.scrollWidth <= document.documentElement.clientWidth
      )
    ).toBe(true);
  });
}
