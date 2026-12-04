/* Part 7 cycle 15: every MyHub item opens, in the reader's language, and
 * offers the one action its type has. All education endpoints are mocked. */
import { expect, test, type Page } from '@playwright/test';

const basePath = process.env.NEXT_PUBLIC_BASE_PATH ?? '';

async function myhub(page: Page, lang = 'en') {
  await page.addInitScript((l) => localStorage.setItem('myrehab_lang', l), lang);
  await page.route('**/api/auth/session-context', (route) =>
    route.fulfill({ json: { authenticated: true, role: 'doctor', full_name: 'Dr Test', current_clinic_slug: 'main', workspace_session: true } }),
  );
  await page.route('**/api/eb-feed/specialties', (route) => route.fulfill({ json: { specialties: ['neurology'], labels: { neurology: { en: 'Neurologist', ru: 'Невролог', uz: 'Nevrolog', 'uz-Cyrl': 'Невролог' } } } }));
  await page.route('**/api/doctors/me/profile', (route) => route.fulfill({ json: { specialty: 'neurology', specialty_status: 'verified', subspecialties: [] } }));
  await page.route('**/api/doctor/education/stats', (route) => route.fulfill({ json: { questions_answered: 3, correct_answers: 2, streak_days: 1 } }));
  await page.route('**/api/doctor/education/journal-feed**', (route) =>
    route.fulfill({
      json: [
        {
          id: 11, specialty: 'neurology', title: 'Early mobilisation after ischaemic stroke', title_ru: 'Ранняя мобилизация после ишемического инсульта', evidence_level: 'A',
          authors_short: 'Bernhardt J et al.', journal_name: 'Lancet', pub_date: '2026-08-20', source_doi: '10.1016/S0140-6736(26)00001-1', read_time_minutes: 6,
          summary_html_en: '<p>Very early, high-dose mobilisation reduced the odds of a favourable outcome.</p><p>Frequent, shorter sessions did better.</p>',
          summary_html_ru: '<p>Очень ранняя интенсивная мобилизация снижала шансы благоприятного исхода.</p>',
          clinical_bottom_line_en: 'Mobilise early, but in short frequent sessions.', bottom_line: 'Mobilise early, but in short frequent sessions.',
          is_read: false, is_saved: false, is_retracted: false, published_at: '2026-08-20',
        },
      ],
    }),
  );
  await page.route('**/api/doctor/education/board-questions**', (route) =>
    route.fulfill({
      json: [
        {
          id: 21, specialty: 'neurology', question_en: 'A 68-year-old man is admitted 24 hours after an acute right MCA stroke. Which mobilisation strategy is best?',
          question_ru: 'Мужчина 68 лет поступил через 24 часа после инсульта. Какая тактика мобилизации оптимальна?',
          scenario_en: null, option_a_en: 'Strict bed rest for 7 days', option_b_en: 'Supervised out-of-bed mobilisation once medically stable', option_c_en: 'Delay until repeat MRI', option_d_en: 'Unsupervised walking immediately',
          option_a_ru: 'Строгий постельный режим 7 дней', option_b_ru: 'Контролируемая мобилизация после стабилизации', option_c_ru: 'Отложить до повторной МРТ', option_d_ru: 'Немедленная самостоятельная ходьба',
          difficulty_proxy: 2, is_answered: false,
        },
      ],
    }),
  );
  await page.route('**/api/doctor/education/clinical-cases**', (route) =>
    route.fulfill({
      json: [
        { id: 31, case_type: 'management', title: 'Post-stroke shoulder pain', specialty: 'neurology', difficulty: 'moderate', week_label: '36', is_completed: false,
          content: {
            presentation: { chief_complaint: 'Shoulder pain after stroke', history: 'A 60-year-old woman, 3 weeks after left hemiparesis, reports shoulder pain on passive abduction.' },
            presentation_ru: { chief_complaint: 'Боль в плече после инсульта', history: 'Женщина 60 лет, через 3 недели после левостороннего гемипареза, жалуется на боль в плече при пассивном отведении.' },
            question: 'What is the first step?', question_ru: 'Каков первый шаг?',
            options: { A: 'Aggressive pulley exercises', B: 'Positioning, support and gentle range of motion', C: 'Immobilise the arm' },
            options_ru: { A: 'Интенсивные упражнения на блоках', B: 'Позиционирование, поддержка и мягкая разработка объёма движений', C: 'Иммобилизация руки' },
            correct_answer: 'B', explanation: 'Pulleys and traction aggravate hemiplegic shoulder pain.', explanation_ru: 'Блоки и тракция усиливают боль в гемиплегичном плече.',
            learning_points: ['Protect the hemiplegic shoulder from traction'], references: ['AHA/ASA 2016 rehabilitation guideline'],
          } },
      ],
    }),
  );
  await page.route('**/api/doctor/education/cme/events**', (route) =>
    route.fulfill({
      json: [{ id: 41, name: 'Central Asian Neurorehabilitation Congress', description: 'Three days on neuroplasticity-informed rehabilitation.', description_ru: 'Три дня о реабилитации с опорой на нейропластичность.', event_type: 'congress', organizer: 'CANR', start_date: '2026-10-12', end_date: '2026-10-14', location_city: 'Tashkent', location_country: 'Uzbekistan', is_virtual: false, cpd_credits: 12, registration_url: 'https://example.org/register' }],
    }),
  );
  await page.goto(`${basePath}/dashboard/news`, { waitUntil: 'domcontentloaded' });
}

test('a journal item opens with its whole summary, the source link and Mark as read', async ({ page }) => {
  await myhub(page);
  await page.getByRole('tab', { name: 'News' }).click();
  const card = page.locator('[data-myhub-item][data-kind="journal"]').first();
  await card.getByRole('button', { name: 'Open' }).click();
  await expect(card).toContainText('Frequent, shorter sessions did better.');
  await expect(card).toContainText('Bernhardt J et al.');
  await expect(card.getByRole('link', { name: /Open the source/ })).toHaveAttribute('href', 'https://doi.org/10.1016/S0140-6736(26)00001-1');
  let read = false;
  await page.route('**/api/doctor/education/journal-feed/11/read', (route) => { read = true; return route.fulfill({ json: { id: 11, is_read: true } }); });
  await card.getByRole('button', { name: 'Mark as read' }).click();
  await expect.poll(() => read).toBe(true);
  await expect(card).toContainText('Read');
  await expect(card.getByRole('button', { name: 'Mark as read' })).toHaveCount(0);
});

test('a board question opens with its options and the answer is sent and graded', async ({ page }) => {
  await myhub(page);
  await page.getByRole('tab', { name: 'Board Exams' }).click();
  const card = page.locator('[data-myhub-item][data-kind="question"]').first();
  await card.getByRole('button', { name: 'Open' }).click();
  await expect(card.locator('input[type="radio"]')).toHaveCount(4);
  await expect(card.getByRole('button', { name: 'Answer' })).toBeDisabled();
  let sent: Record<string, unknown> | null = null;
  await page.route('**/api/doctor/education/board-questions/21/answer', (route) => {
    sent = route.request().postDataJSON() as Record<string, unknown>;
    return route.fulfill({ json: { is_correct: true, correct_option: 'B', explanation: 'Early supervised mobilisation is standard care.' } });
  });
  await card.getByLabel(/Supervised out-of-bed/).check();
  await card.getByRole('button', { name: 'Answer' }).click();
  await expect.poll(() => sent).toEqual({ selected_option: 'B' });
  await expect(card.getByRole('status')).toContainText('Correct.');
  await expect(card.getByRole('status')).toContainText('Early supervised mobilisation');
  await expect(card.getByRole('button', { name: 'Answer' })).toHaveCount(0);
});

test('a clinical case opens with its presentation and completes with the chosen answer', async ({ page }) => {
  await myhub(page);
  await page.getByRole('tab', { name: 'Clinical Cases' }).click();
  const card = page.locator('[data-myhub-item][data-kind="case"]').first();
  await card.getByRole('button', { name: 'Open' }).click();
  await expect(card).toContainText('reports shoulder pain on passive abduction');
  await expect(card).toContainText('Shoulder pain after stroke');
  await expect(card).not.toContainText('Pulleys and traction aggravate');
  await expect(card).not.toContainText('Protect the hemiplegic shoulder');
  let sent: Record<string, unknown> | null = null;
  await page.route('**/api/doctor/education/clinical-cases/31/complete', (route) => {
    sent = route.request().postDataJSON() as Record<string, unknown>;
    return route.fulfill({ json: { case_id: 31, is_correct: true, completed_at: '2026-09-06T05:00:00Z' } });
  });
  await card.getByLabel(/Positioning, support/).check();
  await card.getByRole('button', { name: 'Answer' }).click();
  await expect.poll(() => sent).toEqual({ selected_answer: 'B' });
  await expect(card).toContainText('Correct.');
  await expect(card).toContainText('Pulleys and traction aggravate');
  await expect(card).toContainText('Protect the hemiplegic shoulder');
});

test('in Russian the opened case reads in Russian, including its options', async ({ page }) => {
  await myhub(page, 'ru');
  await page.getByRole('tab', { name: 'Клинические случаи' }).click();
  const card = page.locator('[data-myhub-item][data-kind="case"]').first();
  await card.getByRole('button', { name: 'Открыть' }).click();
  await expect(card).toContainText('жалуется на боль в плече');
  await expect(card.getByLabel(/Позиционирование/)).toBeVisible();
  await expect(card).not.toContainText('Aggressive pulley exercises');
});

test('a graded board question keeps its verdict after leaving and returning to the tab', async ({ page }) => {
  await myhub(page);
  await page.getByRole('tab', { name: 'Board Exams' }).click();
  const card = page.locator('[data-myhub-item][data-kind="question"]').first();
  await card.getByRole('button', { name: 'Open' }).click();
  await page.route('**/api/doctor/education/board-questions/21/answer', (route) =>
    route.fulfill({ json: { is_correct: false, correct_option: 'B', explanation: 'Early supervised mobilisation is standard care.' } }),
  );
  await card.getByLabel(/Strict bed rest/).check();
  await card.getByRole('button', { name: 'Answer' }).click();
  await expect(card.getByRole('status')).toContainText('Not correct.');
  /* The item reads in a modal drawer; close it before using the page's tabs. */
  await page.keyboard.press('Escape');
  await page.getByRole('tab', { name: 'News' }).click();
  await page.getByRole('tab', { name: 'Board Exams' }).click();
  const again = page.locator('[data-myhub-item][data-kind="question"]').first();
  await again.getByRole('button', { name: 'Open' }).click();
  await expect(again.getByRole('status')).toContainText('Correct answer: B');
  await expect(again.getByRole('status')).toContainText('Early supervised mobilisation');
});


test('a CME event opens with its dates and a registration link', async ({ page }) => {
  await myhub(page);
  await page.getByRole('tab', { name: 'Congress & CME' }).click();
  const card = page.locator('[data-myhub-item][data-kind="event"]').first();
  await card.getByRole('button', { name: 'Open' }).click();
  await expect(card).toContainText('CANR');
  await expect(card).toContainText('Tashkent');
  await expect(card).toContainText('neuroplasticity-informed rehabilitation');
  await expect(card.getByRole('link', { name: /Register/ })).toHaveAttribute('href', 'https://example.org/register');
});

test('in Russian the opened journal reads in Russian', async ({ page }) => {
  await myhub(page, 'ru');
  await page.getByRole('tab', { name: 'Новости' }).click();
  const card = page.locator('[data-myhub-item][data-kind="journal"]').first();
  await card.getByRole('button', { name: 'Открыть' }).click();
  await expect(card).toContainText('Очень ранняя интенсивная мобилизация');
  await expect(card).not.toContainText('Frequent, shorter sessions');
});
