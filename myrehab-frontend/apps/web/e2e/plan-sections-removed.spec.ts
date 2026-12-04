/* FOUR PLAN SECTIONS REMOVED (owner decision, 2026-10-01).
 *
 * "What to monitor at home" (monitoring_parameters), "Doctor notes"
 * (doctor_notes), "Evidence and safety checks" (the __meta verification block)
 * and "Clearance and emergency criteria" (pre_clearance_criteria,
 * emergency_stop_criteria, emergency_action) left the plan, for every role:
 *
 *   doctor    no such section, editor or index entry; the safety alerts and
 *             the verification findings stand as sections of their own, and
 *             approval is completed by deciding them where they now are;
 *   patient   no stop card, monitoring card or readiness report; the vitals
 *             entry no longer needs a prescription; the plan starts on the
 *             chosen date;
 *   nurse     no flagged-vitals figure, card or line;
 *   doctor    the patient's recorded vitals, read-only, on Patient 360.
 *
 * Every assertion here was run against d1481820 (the staging commit before the
 * removal) and failed there; each passes on this branch. The removed titles are
 * literals because their locale keys no longer exist: they are what d1481820
 * rendered, in each language.
 *
 * The legacy payloads below are what an older server sent; the server now
 * strips the five fields from every read, so these prove the screens draw
 * nothing of them even when a stored result still carries them.
 */
import { readFile } from 'node:fs/promises';

import { expect, test, type Page, type Route } from '@playwright/test';

import en from '../src/locales/en.json';
import ru from '../src/locales/ru.json';
import uz from '../src/locales/uz.json';
import cyrl from '../src/locales/uz-Cyrl.json';
import { PATIENT_ID, PLAN_JOB, PLAN_RESULT, apiPath, mockRehabApi, planJob } from './fixtures/rehab-generation';

const basePath = process.env.NEXT_PUBLIC_BASE_PATH ?? '';
const LANGS = ['en', 'ru', 'uz', 'uz-Cyrl'] as const;
type Lang = (typeof LANGS)[number];
const CORPUS: Record<Lang, Record<string, string>> = { en, ru, uz, 'uz-Cyrl': cyrl };
type Json = Record<string, unknown>;

/* The four section titles as d1481820 worded them (planSecMonitor,
   planSecNotes, planSecVerification, planSecClearance). */
const REMOVED_SECTIONS: Record<Lang, readonly string[]> = {
  en: ['What to monitor at home', 'Doctor notes', 'Evidence and safety checks', 'Clearance and emergency criteria'],
  ru: ['Что контролировать дома', 'Заметки врача', 'Проверка доказательств и безопасности', 'Допуск и экстренные критерии'],
  uz: ['Uyda nimani kuzatish kerak', 'Shifokor izohlari', 'Dalillar va xavfsizlik tekshiruvlari', 'Ruxsat va favqulodda mezonlar'],
  'uz-Cyrl': ['Уйда нимани кузатиш керак', 'Шифокор изоҳлари', 'Далиллар ва хавфсизлик текширувлари', 'Рухсат ва фавқулодда мезонлар'],
};
/* What the patient saw of them on d1481820: the stop card (ptRedFlagTitle),
   the monitoring card (ptPlanMonitoring) and the readiness report. */
const REMOVED_PATIENT: Record<Lang, readonly string[]> = {
  en: ['When to stop and get help', 'Your prescribed monitoring', 'Start-readiness report'],
  ru: ['Когда остановиться и обратиться за помощью', 'Назначенный вам мониторинг', 'Отчёт о готовности к началу'],
  uz: ['Qachon toʻxtash va yordam olish kerak', 'Sizga buyurilgan kuzatuv', 'Boshlashga tayyorgarlik hisoboti'],
  'uz-Cyrl': ['Қачон тўхташ ва ёрдам олиш керак', 'Сизга буюрилган кузатув', 'Бошлашга тайёргарлик ҳисоботи'],
};
/* What the nurse saw of the plan bounds on d1481820 (nsVitals). */
const REMOVED_NURSE: Record<Lang, string> = {
  en: 'Flagged vitals',
  ru: 'Показатели с отклонением',
  uz: 'Ogohlantirilgan koʻrsatkichlar',
  'uz-Cyrl': 'Огоҳлантирилган кўрсаткичлар',
};

/* The five retired fields as an older server stored them. */
const LEGACY: Json = {
  monitoring_parameters: [
    { parameter: 'heart_rate', label: 'Legacy resting pulse', reason: 'Legacy reason', unit: 'bpm', min_value: 50, max_value: 110, frequency: 'Legacy frequency', trend_window: 3, trend_direction: 'either', patient_action: 'Legacy patient action', clinician_consequence: 'Legacy clinician consequence', clinician_config_required: true },
  ],
  doctor_notes: [{ text: 'Legacy doctor note', section: 'plan' }],
  pre_clearance_criteria: ['Legacy clearance criterion'],
  emergency_stop_criteria: ['Legacy stop criterion'],
  emergency_action: 'Legacy emergency action text',
};
const RETIRED = Object.keys(LEGACY);

const FINDING = {
  finding_id: 'c4finding0001',
  code: 'UNDISCLOSED_EMPTY_SECTIONS',
  claim_path: 'medication_schedule',
  message_key: 'finding.UNDISCLOSED_EMPTY_SECTIONS',
  detail: "1 clinical section(s) are empty with no withhold or omission explaining them: ['medication_schedule']",
};

const json = (route: Route, body: unknown, status = 200) => route.fulfill({ status, contentType: 'application/json', body: JSON.stringify(body) });

async function openPlan(page: Page, lang: Lang, result: Json) {
  await page.addInitScript((l) => localStorage.setItem('myrehab_lang', l), lang);
  await mockRehabApi(page, { job: planJob({ result }) });
  await page.goto(`${basePath}/dashboard/composer?job_id=${PLAN_JOB}`, { waitUntil: 'domcontentloaded' });
  await page.locator('[data-screen="plan"]').waitFor({ state: 'visible', timeout: 90_000 });
  // every section mounted (the rest mount in the first idle slot)
  await expect(page.locator('[data-plan-below-fold]')).toHaveCount(0, { timeout: 30_000 });
}

/* A patient session answered entirely here: no request leaves the page. */
async function patientSession(page: Page, lang: Lang, plan: Json | null, today: Json = { has_plan: true, day_type: 'rest', tasks: [], progress: { total: 0, completed: 0, percentage: null } }) {
  await page.addInitScript((l) => localStorage.setItem('myrehab_lang', l), lang);
  const posted: Array<{ path: string; body: unknown }> = [];
  await page.route('**/api/**', async (route) => {
    const path = apiPath(route.request().url());
    const method = route.request().method();
    if (path === '/auth/session-context') return json(route, { role: 'patient', user_id: 7, display_name: 'Patient', current_clinic_slug: 'qa', workspace_read_only: false, csrf_token: 'fixture-session-csrf-token' });
    if (path.startsWith('/plans/my/current')) return json(route, { status: plan ? String(plan.status ?? 'active') : 'no_plan', plan });
    if (path === '/dashboard/today') return json(route, today);
    if (path.startsWith('/dashboard/window')) return json(route, { has_plan: Boolean(plan), is_paused: false, safety_hold: false, days: [] });
    if (path === '/patients/me') return json(route, { doctor_name: null });
    if (path === '/patient-medications/my') return json(route, { medications: [] });
    if (path === '/checkin/today') return json(route, { has_checked_in: false });
    if (/^\/plans\/\d+\/delivery\/opened$/.test(path)) return json(route, {});
    if (/^\/plans\/\d+\/delivery$/.test(path)) return json(route, { acknowledged_at: '2026-10-02T08:00:00Z', opened_at: '2026-10-02T07:59:00Z' });
    if (path === '/patient-vitals/my' && method === 'POST') {
      posted.push({ path, body: route.request().postDataJSON() });
      return json(route, { id: 1, patient_id: PATIENT_ID, recorded_at: '2026-10-02 08:00:00+00:00' }, 201);
    }
    return json(route, {}, 404);
  });
  return posted;
}

/* A nurse session whose visits carry the flags an older server raised from the plan bounds. */
async function nurseSession(page: Page, lang: Lang) {
  await page.addInitScript((l) => localStorage.setItem('myrehab_lang', l), lang);
  const now = new Date();
  const day = new Date(now.getTime() - now.getTimezoneOffset() * 60000).toISOString().slice(0, 10);
  const flags = [{ label: 'Legacy systolic flag', parameter: 'bp_systolic', direction: 'above', severity: 'high', message: 'Legacy flag message' }];
  const visits = [
    { id: 71, patient_id: 1, patient_name: 'Nurse Fixture Patient', patient_address: 'Address 1', visit_type: 'patronage', scheduled_date: day, scheduled_time: '09:00', status: 'scheduled', priority: 'high', outcome: null, vitals: null, vitals_flags: flags },
    { id: 72, patient_id: 1, patient_name: 'Nurse Fixture Patient', patient_address: 'Address 1', visit_type: 'patronage', scheduled_date: day, scheduled_time: '08:00', status: 'completed', priority: 'medium', outcome: 'Recorded outcome', vitals: { blood_pressure: '182/112', heart_rate: 118, oxygen_saturation: 89, temperature: 38.4, pain_level: 7 }, vitals_flags: flags },
  ];
  await page.route('**/api/**', async (route) => {
    const path = apiPath(route.request().url());
    if (path === '/auth/session-context') return json(route, { role: 'nurse', user_id: 8, display_name: 'Nurse', current_clinic_slug: 'qa', workspace_read_only: false, csrf_token: 'fixture-session-csrf-token' });
    if (path.startsWith('/nurse/patients')) return json(route, [{ patient_id: 1, patient_name: 'Nurse Fixture Patient', full_name: 'Nurse Fixture Patient' }]);
    if (path.startsWith('/nurse-visits')) {
      const status = new URL(route.request().url()).searchParams.get('status');
      return json(route, status ? visits.filter((visit) => visit.status === status) : visits);
    }
    return json(route, {}, 404);
  });
}

for (const lang of LANGS) {
  test(`doctor: the four sections are gone; safety alerts and findings are sections of their own (${lang})`, async ({ page }) => {
    await openPlan(page, lang, { ...structuredClone(PLAN_RESULT), findings: [FINDING] });
    const workspace = page.getByTestId('plan-workspace');
    for (const title of REMOVED_SECTIONS[lang]) {
      await expect(workspace.getByRole('heading', { name: title }), title).toHaveCount(0);
      await expect(workspace.locator('[data-plan-nav]').filter({ hasText: title }), `${title}: index`).toHaveCount(0);
      await expect(workspace, title).not.toContainText(title);
    }
    await expect(page.locator('#monitoring, #notes, #verification, #clearance, [data-generation-record]')).toHaveCount(0);
    await expect(page.locator('#safety').getByRole('heading', { name: CORPUS[lang].planSafetyAlerts })).toBeVisible();
    await expect(page.locator('#findings').getByRole('heading', { name: CORPUS[lang].planVerificationFindings })).toBeVisible();
    await expect(page.locator('#findings [data-finding="c4finding0001"]')).toBeVisible();
    await expect(page.locator('#safety [data-finding="a1b2c3d4e5f6"]')).toBeVisible();
  });

  test(`patient: no stop card, monitoring card or readiness report, and the chosen start date is the start (${lang})`, async ({ page }) => {
    await patientSession(page, lang, {
      plan_id: 501, status: 'delivered', output_language: lang, condition_name: 'Fixture condition', delivered_at: '2026-10-01T09:00:00Z',
      planned_start_date: '2026-10-05', earliest_start_days: 0, latest_start_days: 14,
      start_readiness_criteria: ['Legacy readiness criterion'], readiness_check_completed: false, readiness_check_passed: false,
      ...structuredClone(LEGACY),
    });
    await page.goto(`${basePath}/dashboard/patient-plan`, { waitUntil: 'domcontentloaded' });
    await expect(page.getByTestId('patient-plan')).toBeVisible({ timeout: 60_000 });
    for (const title of [...REMOVED_SECTIONS[lang], ...REMOVED_PATIENT[lang]]) await expect(page.getByRole('heading', { name: title }), title).toHaveCount(0);
    await expect(page.getByTestId('patient-plan')).not.toContainText(/Legacy (stop criterion|emergency action|resting pulse|readiness criterion)/);
    await expect(page.locator('[data-planned-start]')).toBeVisible();

    await page.goto(`${basePath}/dashboard/patient-today`, { waitUntil: 'domcontentloaded' });
    await expect(page.locator('[data-vitals-log]')).toBeVisible({ timeout: 60_000 });
    for (const title of [...REMOVED_SECTIONS[lang], ...REMOVED_PATIENT[lang]]) await expect(page.getByRole('heading', { name: title }), title).toHaveCount(0);
    await expect(page.locator('main')).not.toContainText(/Legacy (stop criterion|emergency action|resting pulse)/);
  });

  test(`patient Today: the vitals entry needs no prescription and judges nothing (${lang})`, async ({ page }) => {
    const posted = await patientSession(page, lang, { plan_id: 502, status: 'active', output_language: lang });
    await page.goto(`${basePath}/dashboard/patient-today`, { waitUntil: 'domcontentloaded' });
    const log = page.locator('[data-vitals-log]');
    await expect(log.getByRole('heading', { name: CORPUS[lang].ptVitalsTitle })).toBeVisible({ timeout: 60_000 });
    await expect(log.locator('input[data-vital]')).toHaveCount(8);
    expect(await log.locator('input[data-vital]').evaluateAll((inputs) => inputs.map((input) => input.getAttribute('data-vital')))).toEqual([
      'systolic_bp', 'diastolic_bp', 'heart_rate', 'respiratory_rate', 'temperature', 'spo2', 'blood_glucose', 'weight_kg',
    ]);
    await log.locator('input[data-vital="systolic_bp"]').fill('128');
    await log.locator('input[data-vital="heart_rate"]').fill('72');
    await log.getByRole('button', { name: CORPUS[lang].saveMeasurement }).click();
    await expect.poll(() => posted.length).toBe(1);
    expect(posted[0].body).toEqual({ systolic_bp: 128, heart_rate: 72 });
    await expect(log.getByRole('status')).toBeVisible();
    await expect(log.locator('input[data-vital="systolic_bp"]')).toHaveValue('');
  });

  test(`nurse: no flagged vitals and none of the four sections (${lang})`, async ({ page }) => {
    await nurseSession(page, lang);
    for (const route of ['/dashboard/nurse-today', '/dashboard/nurse', '/dashboard/nurse-documentation']) {
      await page.goto(`${basePath}${route}`, { waitUntil: 'domcontentloaded' });
      await expect(page.getByText('Nurse Fixture Patient').first()).toBeVisible({ timeout: 60_000 });
      await expect(page.getByText(REMOVED_NURSE[lang], { exact: true }), `${route}: flagged vitals`).toHaveCount(0);
      await expect(page.locator('main'), route).not.toContainText(/Legacy (systolic flag|flag message)/);
      for (const title of REMOVED_SECTIONS[lang]) await expect(page.getByRole('heading', { name: title }), `${route}: ${title}`).toHaveCount(0);
    }
  });

  test(`Patient 360: the recorded vitals history, read-only and judged by nothing (${lang})`, async ({ page }) => {
    await page.addInitScript((l) => localStorage.setItem('myrehab_lang', l), lang);
    await mockRehabApi(page);
    const vitals = [
      { id: 3, patient_id: PATIENT_ID, recorded_by: 501, systolic_bp: 128, diastolic_bp: 82, heart_rate: 72, respiratory_rate: 16, temperature: 36.6, spo2: 97, blood_glucose: 110, weight_kg: 81.5, notes: 'After the morning walk', recorded_at: '2026-10-01 07:30:00+00:00' },
      { id: 2, patient_id: PATIENT_ID, recorded_by: 9, systolic_bp: 182, diastolic_bp: 112, heart_rate: null, respiratory_rate: null, temperature: null, spo2: null, blood_glucose: null, weight_kg: null, notes: null, recorded_at: '2026-09-30 18:00:00+00:00' },
      { id: 1, patient_id: PATIENT_ID, recorded_by: 501, systolic_bp: null, diastolic_bp: null, heart_rate: 64, respiratory_rate: null, temperature: null, spo2: 95, blood_glucose: null, weight_kg: null, notes: null, recorded_at: '2026-09-29 08:00:00+00:00' },
    ];
    let asked = '';
    await page.route(`**/api/patient-vitals/${PATIENT_ID}*`, (route) => {
      asked = route.request().url();
      return json(route, { patient_id: PATIENT_ID, total: vitals.length, vitals });
    });
    await page.goto(`${basePath}/dashboard/patient-chart?patient_id=${PATIENT_ID}#p360-vitals`, { waitUntil: 'domcontentloaded' });
    const card = page.locator('#p360-vitals');
    await expect(card.getByRole('heading', { name: CORPUS[lang].p360Vitals })).toBeVisible({ timeout: 60_000 });
    await expect(card).toContainText(CORPUS[lang].p360VitalsDesc);
    expect(asked).toMatch(new RegExp(`/patient-vitals/${PATIENT_ID}\\?limit=\\d+$`));
    const rows = card.locator('[data-vital-reading]');
    await expect(rows).toHaveCount(3);
    await expect(rows.first()).toContainText('128/82');
    await expect(rows.first()).toContainText('After the morning walk');
    await expect(rows.nth(1)).toContainText('182/112');
    // Read-only and judged by nothing: no control, no status badge, no range word.
    await expect(card.getByRole('button', { name: /./ })).toHaveCount(0);
    await expect(card.locator('input, select, textarea')).toHaveCount(0);
    for (const row of await rows.allTextContents()) expect(row).not.toMatch(/above|below|normal|range|выше|ниже|норм/i);
  });
}

test('Patient 360: no vitals recorded and a failed read are said, never confused', async ({ page }) => {
  await page.addInitScript(() => localStorage.setItem('myrehab_lang', 'en'));
  await mockRehabApi(page);
  let answer: 'empty' | 'error' = 'empty';
  await page.route(`**/api/patient-vitals/${PATIENT_ID}*`, (route) =>
    answer === 'empty' ? json(route, { patient_id: PATIENT_ID, total: 0, vitals: [] }) : json(route, { detail: 'unavailable' }, 500),
  );
  await page.goto(`${basePath}/dashboard/patient-chart?patient_id=${PATIENT_ID}#p360-vitals`, { waitUntil: 'domcontentloaded' });
  const card = page.locator('#p360-vitals');
  const { p360VitalsEmpty: empty, p360VitalsUnavailable: unavailable } = CORPUS.en;
  await expect(card).toBeVisible({ timeout: 60_000 });
  await expect(card).toContainText(empty);
  await expect(card).not.toContainText(unavailable);
  answer = 'error';
  await page.reload({ waitUntil: 'domcontentloaded' });
  await expect(card).toContainText(unavailable, { timeout: 60_000 });
  await expect(card).not.toContainText(empty);
});

test('approval is completed by deciding each finding where it now is: #findings, then #safety', async ({ page }) => {
  let sent: Json | null = null;
  await openPlan(page, 'en', { ...structuredClone(PLAN_RESULT), findings: [FINDING] });
  await page.route('**/plans/jobs/*/approve-activate', async (route) => {
    sent = route.request().postDataJSON() as Json;
    await json(route, { job_id: PLAN_JOB, plan_id: 91, patient_id: PATIENT_ID, status: 'delivered', version_number: 1, reviewed_edit_count: 0, activated_edit_count: 0, approved_at: '2026-10-02T10:00:00Z', delivered_at: '2026-10-02T10:00:01Z', visibility_max_phase: 1, output_language: 'en', replayed: false }, 201);
  });
  const approve = page.getByTestId('approve-activate');
  await expect(approve).toBeDisabled();
  await expect(page.locator('#approve-blocked-findings')).toContainText('Findings still needing a decision before approval is offered: 2');
  // The checklist sends the doctor to the verification finding first.
  const go = page.locator('#plan-attention [data-attention="findings"] [data-attention-go]');
  await expect(go).toHaveAttribute('href', '#findings');
  await go.click();
  await expect(page.locator('#findings')).toBeInViewport();
  await page.locator('#findings [data-finding="c4finding0001"]').getByLabel('Acknowledge').check();
  // ...then to the safety alert still waiting, in the safety section.
  await expect(go).toHaveAttribute('href', '#safety');
  await go.click();
  await expect(page.locator('#safety')).toBeInViewport();
  await page.locator('#safety [data-finding="a1b2c3d4e5f6"]').getByLabel('Acknowledge').check();
  await expect(page.locator('#approve-blocked-findings')).toHaveCount(0);
  await page.locator('#plan-decision').getByRole('checkbox', { name: 'I reviewed and acknowledge the critical patient-specific safety findings.' }).check();
  await page.getByLabel('Approval note').fill('Reviewed.');
  await expect(approve).toBeEnabled();
  await approve.click();
  await page.locator('[data-dialog-confirm]').click();
  await expect.poll(() => sent).toBeTruthy();
  const decided = ((sent as unknown as { finding_dispositions: Array<{ finding_id: string; disposition: string }> }).finding_dispositions ?? [])
    .map((row) => `${row.finding_id}:${row.disposition}`)
    .sort();
  expect(decided).toEqual(['a1b2c3d4e5f6:acknowledged', 'c4finding0001:acknowledged']);
});

test('the unverified alert wording is adopted from the safety section; the record holds alerts only', async ({ page }) => {
  let edited: Json | null = null;
  const result = structuredClone(PLAN_RESULT) as Json & { __meta: Json };
  result.__meta = {
    ...result.__meta,
    artifact: {
      safety_awaiting_doctor: {
        'safety_alerts.1': { verified: false, authored: { alert: 'Unverified alert wording', detail: 'Unverified alert detail' }, reason: 'verdict:UNSUPPORTED' },
        'emergency_action': { verified: false, authored: 'Legacy unverified emergency wording', reason: 'verdict:UNSUPPORTED' },
      },
    },
  };
  await openPlan(page, 'en', result);
  await page.route('**/plans/jobs/*/edit', async (route) => {
    edited = route.request().postDataJSON() as Json;
    await json(route, { job_id: PLAN_JOB, edit_count: 2, status: 'succeeded' });
  });
  const proposals = page.locator('#safety [data-safety-proposal]');
  await expect(proposals).toHaveCount(1);
  await expect(proposals.first()).toContainText('Unverified alert wording');
  await expect(page.getByTestId('plan-workspace')).not.toContainText('Legacy unverified emergency wording');
  await expect(page.locator('#plan-attention [data-attention="safety-proposals"] [data-attention-go]')).toHaveAttribute('href', '#safety');
  await proposals.first().getByRole('button', { name: 'Adopt' }).click();
  await expect.poll(() => edited).toBeTruthy();
  const alerts = ((edited as unknown as { edited_result: Json }).edited_result.safety_alerts) as Json[];
  expect(alerts.at(-1)).toEqual({ alert: 'Unverified alert wording', detail: 'Unverified alert detail' });
});

test('a pain limit shows only when the exercise states its own; an inherited or missing one is no dose field to state', async ({ page }) => {
  const result = structuredClone(PLAN_RESULT) as Json & { phases: Array<{ exercises: Json[] }> };
  const [first, , third] = result.phases[0].exercises;
  delete first.stop_if_pain_exceeds;
  (first.dose_applicability as Json).stop_if_pain_exceeds = { state: 'inherited', value: null, source: 'plan_emergency_stop_criteria' };
  delete third.stop_if_pain_exceeds;
  (third.dose_applicability as Json).stop_if_pain_exceeds = { state: 'missing' };
  await openPlan(page, 'en', result);
  await expect(page.locator('[data-exercise-fitt] [data-field="stop_if_pain_exceeds"]')).toHaveCount(0);
  await expect(page.getByTestId('plan-workspace')).not.toContainText('plan stop criteria apply');
  // the one missing field left is the fixture's rest interval
  await expect(page.locator('#plan-attention')).toContainText('Missing dose fields to state: 1');
  // an exercise that states its own limit still shows it
  const stated = page.locator('[data-exercise-row]').filter({ hasText: 'Weight shift in standing at the kitchen counter' }).first();
  await expect(stated.locator('[data-setup="stop_if_pain_exceeds"]')).toContainText('3/10');
});

test('"Save a copy" carries none of the retired fields, and a statement or an omission about one is not drawn', async ({ page }) => {
  const result = {
    ...structuredClone(PLAN_RESULT),
    ...structuredClone(LEGACY),
    claim_provenance: [
      { claim_path: 'emergency_action', claim_text: 'Legacy emergency action text', grounding_source: 'external_evidence', evidence_pmids: ['31227432'], applicability: 'uncertain', conflict_status: 'unchecked', freshness_status: 'unknown' },
      { claim_path: 'phases.0.goal', claim_text: 'Stand two minutes unsupported', grounding_source: 'patient_context_and_evidence', evidence_pmids: ['26884604'], applicability: 'applicable', conflict_status: 'clear', freshness_status: 'current' },
    ],
    omitted_sections: [
      { section: 'Legacy home monitoring', section_keys: ['monitoring_parameters'], reason: 'Legacy omission of a retired section' },
      { section: 'Medicines and home monitoring', section_keys: ['medication_schedule', 'monitoring_parameters'], reason: 'No medicine list was given' },
      { section: 'pre_clearance_criteria', reason: 'Legacy omission by key' },
    ],
  };
  await openPlan(page, 'en', result);
  const workspace = page.getByTestId('plan-workspace');
  await page.locator('#claims [data-section-toggle]').click();
  await expect(page.locator('#claims')).toContainText('Stand two minutes unsupported');
  await expect(workspace).not.toContainText(/Legacy (emergency action text|stop criterion|clearance criterion|doctor note|resting pulse|home monitoring|omission)/);
  // an omission that also names a current section stays, as the server keeps it
  await expect(workspace.locator('[data-omitted-section]')).toHaveCount(1);
  await expect(workspace.locator('[data-omitted-section]')).toContainText('No medicine list was given');
  // the screen states its own condition: the retired rows are named, nothing is lost
  await expect.poll(async () => JSON.parse((await workspace.getAttribute('data-plan-condition')) ?? '{}').retired).toEqual(['claim_provenance.0', 'omitted_sections.0', 'omitted_sections.2']);
  expect(JSON.parse((await workspace.getAttribute('data-plan-condition')) ?? '{}').lost).toEqual([]);
  const download = page.waitForEvent('download');
  await workspace.getByRole('button', { name: 'Save a copy', exact: true }).click();
  const envelope = JSON.parse(await readFile((await (await download).path())!, 'utf8')) as Json;
  expect(envelope.schema_version).toBe('uzcure-plan-copy/1.0.0');
  const saved = envelope.plan as Json;
  for (const key of RETIRED) expect(saved, key).not.toHaveProperty(key);
  expect(saved).not.toHaveProperty('__meta');
  expect(Array.isArray(saved.phases)).toBe(true);
  // the copy holds no row about a retired field either (the server's strip)
  expect((saved.claim_provenance as Json[]).map((row) => row.claim_path)).toEqual(['phases.0.goal']);
  expect(saved.omitted_sections).toEqual([{ section: 'Medicines and home monitoring', section_keys: ['medication_schedule'], reason: 'No medicine list was given' }]);
});
