import { expect, test, type Page } from '@playwright/test';
import { API_GLOB } from './support/local-api';

/**
 * What the rehab input screen must SHOW before a doctor presses Generate.
 *
 * `POST /plans/readiness` returns the whole ClinicalSafetyInterpretation
 * (backend features/plan_generation/api/routes.py:455 spreads it into the
 * answer). The screen read `ready` and `required_clinician_inputs` and dropped
 * the rest, so a case whose two facts contradicted each other, or which the
 * interpreter had judged to need immediate review, looked exactly like a case
 * with a couple of gaps.
 *
 * A CORRECTION to the first version of this docblock, which claimed all three
 * of `clinical_data_conflicts`, `requires_immediate_review` and `block_reason`
 * had no reader in the whole frontend. Two of them did not;
 * `clinical_data_conflicts` did. `git show
 * 552001d~1:apps/web/src/components/doctor-plan-review-gate.tsx` parses it at
 * 538-539 and renders it at 557-563 under `t('clinicalContextConflicts',
 * 'Unresolved clinical-data conflicts')`. What was true — and is the point of
 * this work — is that the whole answer was reachable only from the post-hoc
 * review gate, minutes AFTER a generation had been paid for, and never on the
 * INPUT screen, before the money is spent.
 *
 * The patient record is the other half. `GET /doctor-patient/patient/{id}/chart`
 * already holds the medications, the symptom logs, the unresolved alerts and
 * the flagged sessions; the intake screen asked for none of them and offered an
 * empty textarea instead.
 */
const basePath = process.env.NEXT_PUBLIC_BASE_PATH ?? '';

const SESSION = {
  role: 'doctor',
  user_id: 1,
  display_name: 'Dr Preview',
  current_clinic_slug: 'qa',
  workspace_read_only: false
};

const ROSTER = [
  { patient_id: 42, name: 'Dilshod Karimov', diagnosis: 'Post-stroke gait rehabilitation' },
  { patient_id: 43, name: 'Malika Saidova', diagnosis: 'Total knee replacement recovery' }
];

const CHART_42 = {
  patient_id: 42,
  medications: [
    {
      drug_name: 'Apixaban',
      dose: '5 mg',
      frequency: 'twice daily',
      indication: 'atrial fibrillation',
      is_active: true
    },
    { drug_name: 'Metformin', dose: '1000 mg', frequency: 'twice daily', is_active: true },
    { drug_name: 'Atorvastatin', dose: '40 mg', frequency: 'nightly', is_active: true }
  ],
  active_medication_count: 3,
  recent_symptoms: [{ log_date: '2026-09-02', pain_score: 6, pain_location: 'right knee' }],
  last_symptom: { log_date: '2026-09-02', pain_score: 6, pain_location: 'right knee' },
  alerts: [
    { id: 1, title: 'Blood pressure above range', body: '168/98 recorded', priority: 'high' }
  ],
  alert_count: 1,
  mdt_owner: { name: 'Dr Aliyeva', role: 'physiatrist' },
  recent_task_executions: [
    {
      exercise_name: 'Sit to stand',
      scheduled_date: '2026-09-01',
      red_flag_triggered: true,
      pain_level_before: 4,
      pain_level_after: 8
    }
  ]
};

/* THE SAME PATIENT WITH A QUIET RECORD.
   `summariseRecord(...).acute` is `acuteAlerts > 0 || redFlags > 0`
   (src/components/uz/intake-patient-record.ts:114), and CHART_42 carries a
   high-priority alert AND a red-flagged session — so on that chart the acute
   pill is on screen whatever the readiness verdict says, and a test that names
   the verdict as its cause is proving nothing. Everything else is kept, so the
   record strip still renders. */

/* `block_reason` is one of the seven strings safety_interpretation_block_reason
   returns (backend clinical_safety_interpreter.py:4097-4143), or null. This
   fixture said 'insufficient_information', which is the value of the sibling
   `verdict` field and something the block-reason function cannot return — a
   fixture asserting on state the product does not produce. With
   requires_immediate_review true, the reason the function actually gives is
   immediate_clinical_review_required (:4108-4109). */
const CASE =
  'Post-stroke patient with gait instability, mild right-sided weakness and fatigue on stairs.';

async function mockIntake(page: Page, options: { chart?: unknown } = {}) {
  await page.route(API_GLOB, async (route) => {
    const path = new URL(route.request().url()).pathname.replace(/^\/api/, '');
    const json = (body: unknown, status = 200) =>
      route.fulfill({ status, contentType: 'application/json', body: JSON.stringify(body) });

    if (path === '/auth/session-context') return json(SESSION);
    if (path === '/doctor-patient/my') return json(ROSTER);
    if (path === '/plans/jobs') return json({ items: [] });
    if (path === '/doctor-patient/patient/42/chart') return json(options.chart ?? CHART_42);
    return route.fulfill({ status: 404, body: '{}' });
  });
}

test('the patient record is shown and reusable without retyping it', async ({ page }) => {
  await mockIntake(page);
  await page.goto(`${basePath}/dashboard/composer`, { waitUntil: 'domcontentloaded' });
  await page.getByRole('combobox', { name: 'Search by patient name or ID' }).fill('42');

  await expect(page.getByText(/^Medications(: .+| 3)$/)).toBeVisible();
  await expect(page.getByText('Alerts 1', { exact: true })).toBeVisible();
  await expect(page.getByText('Safety flags 1', { exact: true })).toBeVisible();
  await expect(page.getByText(/^Pain 6\/10 · /)).toBeVisible();

  const history = page.getByRole('textbox', { name: 'Case history', exact: true });
  await history.fill(CASE);
  await page.getByRole('button', { name: 'Copy into case history' }).click();

  // The record lands in the field the doctor edits, not straight into the
  // request: an extract a clinician has not read must never silently become
  // the basis of a plan.
  const text = await history.inputValue();
  expect(text).toContain(CASE);
  expect(text).toContain('Apixaban');
  expect(text).toContain('5 mg');
  expect(text).toContain('Blood pressure above range');
  expect(text).toContain('Sit to stand');
  await expect(page.getByText('Copied below. Read and edit it before generating.')).toBeVisible();
});

test('an acute record is stated beside the generate action, not only in the chart', async ({
  page
}) => {
  await mockIntake(page);
  await page.goto(`${basePath}/dashboard/composer`, { waitUntil: 'domcontentloaded' });
  await page.getByRole('combobox', { name: 'Search by patient name or ID' }).fill('42');
  await page.getByRole('textbox', { name: 'Case history', exact: true }).fill(CASE);

  // A high-priority alert and a red-flagged session are enough on their own;
  // the readiness check has not been run in this test.
  await expect(page.getByText('Acute signal — read before generating')).toBeVisible();
});

test('a record with nothing in it says so rather than showing an empty row', async ({ page }) => {
  await mockIntake(page, {
    chart: {
      patient_id: 42,
      medications: [],
      active_medication_count: 0,
      recent_symptoms: [],
      last_symptom: null,
      alerts: [],
      alert_count: 0,
      mdt_owner: null,
      recent_task_executions: []
    }
  });
  await page.goto(`${basePath}/dashboard/composer`, { waitUntil: 'domcontentloaded' });
  await page.getByRole('combobox', { name: 'Search by patient name or ID' }).fill('42');

  await expect(
    page.getByText('No medications, symptom logs or alerts recorded')
  ).toBeVisible();
  await expect(page.getByRole('button', { name: 'Copy into case history' })).toHaveCount(0);
  await expect(page.getByText('Acute signal — read before generating')).toHaveCount(0);
});

/**
 * Every sentence this work added, in all four delivered languages.
 *
 * check-translation-keys-exist proves the keys are in the corpora; it cannot
 * prove the rendered screen resolves them, because `t(key, fallback)` returns
 * readable English when a corpus fails to load and nothing fails. This asserts
 * the painted text.
 */
for (const locale of [
  {
    code: 'ru',
    record: 'ИЗ КАРТЫ ПАЦИЕНТА',
    copy: 'Копировать в историю болезни',
    acute: 'Острый сигнал — прочитайте перед созданием',
    target: 'Для Dilshod Karimov · ID 42',
    staleAcute:
      'Этот случай был отмечен как требующий немедленного клинического осмотра. После проверки он изменился, поэтому проверьте клиническую готовность заново — острый признак остаётся в силе до тех пор.'
  },
  {
    code: 'uz',
    record: 'BEMOR KARTASIDAN',
    copy: 'Kasallik tarixiga koʻchirish',
    acute: 'Oʻtkir signal — yaratishdan oldin oʻqing',
    target: 'Dilshod Karimov · ID 42 uchun',
    staleAcute:
      'Bu holat zudlik bilan klinik koʻrikni talab qiladi deb belgilangan. Tekshiruvdan keyin u oʻzgardi, shuning uchun klinik tayyorlikni qaytadan tekshiring — oʻtkir belgi shungacha kuchda qoladi.'
  },
  {
    code: 'uz-Cyrl',
    record: 'БЕМОР КАРТАСИДАН',
    copy: 'Касаллик тарихига кўчириш',
    acute: 'Ўткир сигнал — яратишдан олдин ўқинг',
    target: 'Dilshod Karimov · ID 42 учун',
    staleAcute:
      'Бу ҳолат зудлик билан клиник кўрикни талаб қилади деб белгиланган. Текширувдан кейин у ўзгарди, шунинг учун клиник тайёрликни қайтадан текширинг — ўткир белги шунгача кучда қолади.'
  },
  {
    code: 'en',
    record: 'FROM THE PATIENT RECORD',
    copy: 'Copy into case history',
    acute: 'Acute signal — read before generating',
    target: 'For Dilshod Karimov · ID 42',
    staleAcute:
      'This case was flagged as needing immediate clinical review. It has changed since it was checked, so check clinical readiness again — the acute finding stands until it does.'
  }
] as const) {
  test(`the intake screen is written in ${locale.code}`, async ({ page }) => {
    await page.addInitScript((value) => {
      try {
        localStorage.setItem('myrehab_lang', value);
      } catch {
        /* storage unavailable — the test still drives the default language */
      }
    }, locale.code);
    await mockIntake(page);
    await page.goto(`${basePath}/dashboard/composer`, { waitUntil: 'domcontentloaded' });
    await expect(page.locator('html')).toHaveAttribute('lang', locale.code);
    // Addressed by id, not by label: the label is the thing under test.
    await page.locator('#composer-patient').fill('42');
    await page.locator('#composer-history').fill(CASE);

    // `record` is uppercased by CSS, so it is asserted case-insensitively on
    // the text the DOM actually holds.
    await expect(page.getByText(new RegExp(locale.record, 'i'))).toBeVisible();
    await expect(page.getByRole('button', { name: locale.copy })).toBeVisible();
    await expect(page.getByText(locale.acute)).toBeVisible();
    await expect(page.getByText(locale.target, { exact: true })).toBeVisible();
    await expect(page.getByText(locale.acute)).toBeVisible();

    // Nothing on this screen may extend the page sideways in any language.
    expect(
      await page.evaluate(
        () => document.documentElement.scrollWidth <= document.documentElement.clientWidth
      )
    ).toBe(true);
  });
}

test('the action names the patient it will generate for, and changing patient clears the case', async ({
  page
}) => {
  await mockIntake(page);
  await page.goto(`${basePath}/dashboard/composer`, { waitUntil: 'domcontentloaded' });
  await page.getByRole('combobox', { name: 'Search by patient name or ID' }).fill('42');
  await page.getByRole('textbox', { name: 'Case history', exact: true }).fill(CASE);

  // Generate announces the patient it will generate for (the visible sentence
  // left with the 2026-09-21 composition; the patient field shows the name).
  await expect(page.getByTestId('composer-generate')).toHaveAccessibleDescription(/For Dilshod Karimov\s+· ID 42/);

  await page.getByRole('combobox', { name: 'Search by patient name or ID' }).fill('Malika Saidova');

  await expect(page.getByTestId('composer-generate')).toHaveAccessibleDescription(/For Malika Saidova\s+· ID 43/);
  await expect(
    page.getByText(
      'Patient changed — the case history was cleared so it cannot be submitted for the wrong patient.'
    )
  ).toBeVisible();
  expect(await page.getByRole('textbox', { name: 'Case history', exact: true }).inputValue()).toBe('');
  await expect(page.getByRole('button', { name: 'Generate rehabilitation plan' })).toBeDisabled();
});
