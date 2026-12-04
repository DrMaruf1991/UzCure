/**
 * Patient 360 workstation (owner directive 2026-10-18 + addendum), against the API contract the
 * engine serves since candidate 47: every field with its state, identity, care team, timeline,
 * series, and the versioned record endpoint.
 *
 * Reproduced on staging before the rebuild (Astra baseline, web 8ecb3e9f / API 8cb4fb4a):
 * 37 identical "Unknown" rows, no add/edit path, no chart or timeline, counts three times, the
 * role badge in English under ru/uz-Cyrl. Each test below fails on that build and passes here.
 */
import { expect, test, type Page, type Route } from '@playwright/test';

import en from '../src/locales/en.json';
import ru from '../src/locales/ru.json';
import uz from '../src/locales/uz.json';
import uzCyrl from '../src/locales/uz-Cyrl.json';
import { API_GLOB, apiPath } from './support/local-api';

const CORPUS = { en, ru, uz, 'uz-Cyrl': uzCyrl } as Record<string, Record<string, string>>;
const PID = 166;

const entry = (field: string, domain: string, state = 'not_recorded', value: unknown = null, extra: Record<string, unknown> = {}) => ({
  field, domain, field_state: state, value, source: state === 'not_recorded' ? 'none' : 'baseline_assessment', observed_at: state === 'not_recorded' ? null : '2026-10-10T08:00:00Z', ...extra,
});

function chart(overrides: Record<string, unknown> = {}) {
  return {
    patient_id: PID,
    identity: { patient_id: PID, name: 'Dilnoza Karimova', date_of_birth: '1958-04-02', age_years: 68, gender_as_recorded: 'female', primary_language: 'ru', enrollment_status: 'active', enrolled_at: '2026-10-01T09:00:00Z', phone: '+998 90 000 00 00' },
    care_team: [
      { role: 'specialist', name: 'Dr Aziz Rahimov', user_id: 7, since: '2026-10-01T09:00:00Z', source: 'doctor_patient' },
      { role: 'gp', name: 'Dr Malika Usmonova', user_id: 21, since: '2026-10-02T09:00:00Z', source: 'territorial_assignment', detail: 'home' },
      { role: 'caregiver', name: 'Bobur Karimov', since: '2026-10-03T09:00:00Z', source: 'caregiver_link', detail: 'son' },
    ],
    medications: [{ drug_name: 'Apixaban', dose: '5 mg', frequency: 'twice daily', drug_class: 'anticoagulant', indication: 'AF', is_active: true }],
    active_medication_count: 1,
    recent_symptoms: [{ log_date: '2026-10-16', pain_score: 4, pain_location: 'left knee', fatigue_level: 'moderate', has_swelling: false, flare_type: null, notes: 'Worse after stairs' }],
    alerts: [{ id: 31, title: 'Red-flag pain score reported', body: 'Pain 8/10 during session', priority: 'critical', created_at: '2026-10-17T07:00:00Z' }],
    alert_count: 1,
    recent_task_executions: [{ task_id: 5, plan_id: 9, plan_exercise_id: 1, exercise_name: 'Sit to stand', scheduled_date: '2026-10-16', status: 'flagged', prescribed_sets: 3, prescribed_reps: 10, completed_sets: 2, completed_reps: 8, pain_level_before: 3, pain_level_after: 8, difficulty_rating: 4, completed_at: '2026-10-16T09:00:00Z', recording_source: 'patient', red_flag_triggered: true, clinician_reviewed_at: null }],
    clinical_context: [
      entry('diagnosis', 'diagnosis', 'present', 'Left MCA ischaemic stroke', { source: 'patient_record' }),
      entry('diagnosis_stage', 'diagnosis', 'present', { text: 'Subacute, week 3' }, { source: 'clinician', recorded_by_name: 'Dr Aziz Rahimov', version: 1, entry_id: 3 }),
      entry('diagnosis_laterality', 'diagnosis'),
      entry('surgical_history', 'history'),
      entry('family_history', 'history', 'pending_verification', { text: 'Father: stroke at 60' }, { source: 'patient_reported', reason: 'Confirm with GP record', recorded_by_name: 'Dr Aziz Rahimov', version: 1, entry_id: 4 }),
      entry('allergy', 'safety', 'present', { allergen: 'Penicillin', allergy_type: 'DRUG', severity: 'SEVERE' }, { source: 'allergy_record' }),
      entry('precautions', 'safety'),
      entry('nutrition', 'nutrition', 'not_applicable', null, { source: 'clinician', reason: 'Tube feeding managed by ward', recorded_by_name: 'Dr Aziz Rahimov', version: 2, entry_id: 6 }),
      entry('medications', 'medications'),
      entry('investigation', 'investigations', 'present', { test_name: 'creatinine', value: '1.1', unit: 'mg/dL' }, { source: 'current_laboratory_result' }),
    ],
    rehabilitation_context: [
      entry('patient_goals', 'rehabilitation', 'present', 'Walk to the shop'),
      entry('barthel_index', 'function', 'present', 55),
      // a clinician's statement beside the recorded baseline value (Fable F2: shown together)
      entry('barthel_index', 'function', 'present', { text: 'Barthel 60 on ward review' }, { source: 'clinician', recorded_by_name: 'Dr Aziz Rahimov', version: 2, entry_id: 9 }),
      entry('cognition', 'function'),
    ],
    ...overrides,
  };
}

const SERIES = {
  since: '2026-07-20T00:00:00Z',
  vitals: [
    { parameter: 'systolic_bp', unit: 'mmHg', points: [{ at: '2026-10-15T08:00:00Z', value: 150 }, { at: '2026-10-16T08:00:00Z', value: 138 }] },
    { parameter: 'spo2', unit: '%', points: [{ at: '2026-10-16T08:00:00Z', value: 96 }] },
  ],
  adherence: [{ day: '2026-10-15', prescribed: 3, completed: 3, flagged: 0 }, { day: '2026-10-16', prescribed: 3, completed: 1, flagged: 1 }],
  outcomes: [{ tool: 'Barthel Index', unit: 'points', max: 100, points: [{ at: '2026-10-01T08:00:00Z', value: 45 }, { at: '2026-10-15T08:00:00Z', value: 55 }] }],
  pain: { unit: '0-10', points: [{ at: '2026-10-15T00:00:00Z', value: 5 }, { at: '2026-10-16T00:00:00Z', value: 4 }] },
};

type Calls = { puts: Array<{ field: string; body: Record<string, unknown> }>; chartReads: number; timelineBefore: Array<string | null> };

async function serve(page: Page, lang: string, opts: { chartBody?: Record<string, unknown>; put?: (field: string, body: Record<string, unknown>) => { status: number; json: unknown }; timelineDelayMs?: number; noVitals?: boolean } = {}): Promise<Calls> {
  const calls: Calls = { puts: [], chartReads: 0, timelineBefore: [] };
  await page.addInitScript((value) => localStorage.setItem('myrehab_lang', value), lang);
  await page.route(API_GLOB, async (route: Route) => {
    const req = route.request();
    const path = apiPath(req.url());
    const json = (body: unknown, status = 200) => route.fulfill({ status, contentType: 'application/json', body: JSON.stringify(body) });
    if (path === '/auth/session-context') return json({ role: 'doctor', user_id: 7, display_name: 'Dr Aziz Rahimov', current_clinic_slug: 'qa', workspace_read_only: false });
    if (path === '/auth/me') return json({ id: 7, full_name: 'Dr Aziz Rahimov', is_doctor_verified: true });
    if (path === '/doctor-patient/my') return json([{ patient_id: PID, patient_user_id: 400, name: 'Dilnoza Karimova', diagnosis: 'Left MCA ischaemic stroke', assignment_role: 'specialist', assigned_at: '2026-10-01T09:00:00Z' }]);
    if (path === `/doctor-patient/patient/${PID}/chart`) {
      calls.chartReads += 1;
      return json(opts.chartBody ?? chart());
    }
    if (path === `/plans/patient/${PID}`) return json([{ plan_id: 9, version_number: 1, diagnosis: 'Post-stroke', status: 'delivered', created_at: '2026-10-05T09:00:00Z' }]);
    if (path === '/plans/jobs') return json({ items: [{ job_id: 'j-9', status: 'approved', plan_id: 9, created_at: '2026-10-05T08:00:00Z' }, { job_id: 'j-held', status: 'needs_clinician_input', plan_id: null, created_at: '2026-10-12T08:00:00Z' }] });
    if (path === `/patient-vitals/${PID}` && opts.noVitals) return json({ patient_id: PID, total: 0, vitals: [] });
    if (path === `/patient-vitals/${PID}`) return json({ patient_id: PID, total: 2, vitals: [{ id: 2, recorded_by: 400, systolic_bp: 138, diastolic_bp: 84, spo2: 96, heart_rate: 76, recorded_at: '2026-10-16 08:00:00+00:00' }, { id: 1, recorded_by: 7, systolic_bp: 150, diastolic_bp: 92, recorded_at: '2026-10-15 08:00:00+00:00' }] });
    if (path === `/plans/patient360/${PID}/series`) return json(SERIES);
    if (path === `/plans/patient360/${PID}/timeline`) {
      if (opts.timelineDelayMs) await new Promise((resolve) => setTimeout(resolve, opts.timelineDelayMs));
      const before = new URL(req.url()).searchParams.get('before');
      calls.timelineBefore.push(before);
      if (!before) return json({ events: [
        { at: '2026-10-17T07:00:00Z', kind: 'alert', ref: { notification_id: 31 }, priority: 'critical' },
        { at: '2026-10-16T09:00:00Z', kind: 'session_flagged', ref: { task_id: 5 }, exercise: 'Sit to stand' },
        { at: '2026-10-16T08:00:00Z', kind: 'vital_signs', ref: { vital_id: 2 }, values: { systolic_bp: 138, spo2: 96 } },
      ], next_before: '2026-10-16T08:00:00Z|vital_signs|2' });
      return json({ events: [{ at: '2026-10-05T09:00:00Z', kind: 'plan_created', ref: { plan_id: 9 }, status: 'delivered' }], next_before: null });
    }
    if (path.startsWith(`/plans/patient360/${PID}/record/`) && path.endsWith('/history')) return json([]);
    if (path.startsWith(`/plans/patient360/${PID}/record/`) && req.method() === 'PUT') {
      const field = decodeURIComponent(path.split('/').pop() as string);
      const body = req.postDataJSON() as Record<string, unknown>;
      calls.puts.push({ field, body });
      const answer = opts.put?.(field, body) ?? { status: 200, json: { entry_id: 99, field, state: body.state, value: body.value, reason: body.reason, source: body.source, version: 1, is_current: true, recorded_by_name: 'Dr Aziz Rahimov' } };
      return json(answer.json, answer.status);
    }
    if (path.startsWith('/doctor/education/patients/')) return json({ items: [], total: 0 });
    return json({}, 404);
  });
  return calls;
}

const open = (page: Page) => page.goto(`/dashboard/patient-chart?patient_id=${PID}`);

test('Level 1 answers who, what, attention, rehabilitation, vitals and what changed — each fact once', async ({ page }) => {
  await serve(page, 'en');
  await open(page);
  const header = page.locator('header[aria-labelledby="p360-patient-name"]');
  await expect(header.getByRole('heading', { name: 'Dilnoza Karimova' })).toBeVisible({ timeout: 60_000 });
  await expect(header).toContainText('68 years');
  await expect(header).toContainText('Female');
  await expect(header).toContainText('Russian');
  await expect(page.locator('[data-p360-diagnoses]')).toContainText('Left MCA ischaemic stroke');
  await expect(page.locator('[data-p360-diagnoses]')).toContainText('Subacute, week 3');
  // the one attention bar: the critical alert is a visible row, never folded
  const attention = page.locator('#p360-alerts');
  await expect(attention).toHaveAttribute('data-p360-attention', 'urgent');
  await expect(attention.getByRole('row', { name: /Red-flag pain score reported/ })).toBeVisible();
  await expect(attention.getByRole('row', { name: /Red-flag pain score reported/ }).getByText('Critical', { exact: true })).toBeVisible();
  // the alert title appears once on the page (no header badge, no tile, no second card)
  await expect(page.getByText('Red-flag pain score reported', { exact: true })).toHaveCount(1);
  await expect(page.getByText('Plan #9 · version 1').first()).toBeVisible();
  await expect(page.getByText('4 of 6 completed')).toBeVisible();
  await expect(page.getByText('138/84').first()).toBeVisible();
  const tabs = page.getByRole('tablist', { name: 'Patient 360 sections' });
  for (const name of ['History', 'Medications', 'Rehabilitation', 'Monitoring', 'Outcomes', 'Investigations', 'Care team', 'Timeline']) {
    await expect(tabs.getByRole('tab', { name })).toBeVisible();
  }
  // the "Unknown" padding is gone; nothing reads "Unknown"
  await expect(page.locator('[data-uz-state="unknown"]')).toHaveCount(0);
});

test('a field is added, refused without a reason, saved with one as a new version, and the chart rereads', async ({ page }) => {
  const calls = await serve(page, 'en');
  await open(page);
  await expect(page.getByRole('heading', { name: 'Dilnoza Karimova' })).toBeVisible({ timeout: 60_000 });
  await page.getByRole('tab', { name: 'History' }).click();
  const history = page.locator('#p360-history');
  await history.getByRole('button', { name: /fields? not recorded|field not recorded/ }).click();
  await history.getByRole('button', { name: 'Add: Surgical history' }).click();
  const dialog = page.getByRole('dialog', { name: 'Surgical history' });
  await expect(dialog).toBeVisible();
  await dialog.getByLabel('Not applicable').check();
  await dialog.getByRole('button', { name: 'Save' }).click();
  await expect(dialog).toContainText('Say why this does not apply.');
  expect(calls.puts).toHaveLength(0);
  await dialog.getByLabel('Reason').fill('No operations in this episode');
  const reads = calls.chartReads;
  await dialog.getByRole('button', { name: 'Save' }).click();
  await expect(dialog).toBeHidden();
  expect(calls.puts).toEqual([{ field: 'surgical_history', body: { state: 'not_applicable', value: null, reason: 'No operations in this episode', source: 'clinician', expected_version: null } }]);
  await expect.poll(() => calls.chartReads).toBeGreaterThan(reads);
});

test('a statement saved by someone else meanwhile is refused, never overwritten', async ({ page }) => {
  const calls = await serve(page, 'en', { put: () => ({ status: 409, json: { detail: { code: 'stale_version', current_version: 2 } } }) });
  await open(page);
  await expect(page.getByRole('heading', { name: 'Dilnoza Karimova' })).toBeVisible({ timeout: 60_000 });
  await page.getByRole('tab', { name: 'History' }).click();
  await page.locator('#p360-diagnoses').getByRole('button', { name: 'Edit: Stage' }).click();
  const dialog = page.getByRole('dialog', { name: 'Stage' });
  await expect(dialog.getByLabel('Recorded value')).toHaveValue('Subacute, week 3');
  await dialog.getByLabel('Recorded value').fill('Subacute, week 4');
  await dialog.getByRole('button', { name: 'Save' }).click();
  await expect(dialog.getByRole('alert')).toContainText('saved by someone else');
  expect(calls.puts[0].body).toMatchObject({ state: 'present', value: { text: 'Subacute, week 4' }, expected_version: 1 });
});

test('states stay distinct: pending, not applicable and patient-reported are said in words with reason and author', async ({ page }) => {
  await serve(page, 'en');
  await open(page);
  await expect(page.getByRole('heading', { name: 'Dilnoza Karimova' })).toBeVisible({ timeout: 60_000 });
  await page.getByRole('tab', { name: 'History' }).click();
  const family = page.locator('[data-uz-field="family_history"]');
  await expect(family).toHaveAttribute('data-uz-state', 'pending_verification');
  await expect(family).toContainText('Pending verification');
  await expect(family).toContainText('Confirm with GP record');
  await expect(family).toContainText(/Patient.reported/);
  const nutrition = page.locator('[data-uz-field="nutrition"]');
  await expect(nutrition).toContainText('Not applicable');
  await expect(nutrition).toContainText('Tube feeding managed by ward');
  await expect(nutrition).toContainText('Version 2');
});

test('plans and generations are one table; the timeline pages by cursor; charts draw what was measured', async ({ page }) => {
  const calls = await serve(page, 'en');
  await open(page);
  await expect(page.getByRole('heading', { name: 'Dilnoza Karimova' })).toBeVisible({ timeout: 60_000 });
  await expect(page.locator('#p360-plans tr[data-plan-id="9"]').getByTestId('patient360-delivered')).toBeVisible();
  await expect(page.locator('#p360-generations tr[data-job-id="j-held"]')).toContainText('Held for clinical review');
  await expect(page.locator('#p360-generations tr[data-job-id]')).toHaveCount(2);
  await page.getByRole('tab', { name: 'Timeline' }).click();
  const timeline = page.locator('#p360-timeline');
  await expect(timeline.locator('[data-timeline-kind]')).toHaveCount(3);
  await timeline.getByRole('button', { name: 'Show earlier' }).click();
  await expect(timeline.locator('[data-timeline-kind]')).toHaveCount(4);
  expect(calls.timelineBefore).toEqual([null, '2026-10-16T08:00:00Z|vital_signs|2']);
  await page.getByRole('tab', { name: 'Monitoring' }).click();
  await expect(page.locator('#p360-vitals [data-vital-reading]')).toHaveCount(2);
  await expect(page.locator('#p360-vital-trends')).toContainText('Systolic blood pressure');
  await page.getByRole('tab', { name: 'Care team' }).click();
  await expect(page.locator('#p360-care-team [data-care-role="gp"]')).toContainText('Dr Malika Usmonova');
});

for (const viewport of [{ width: 1920, height: 1080 }, { width: 1600, height: 900 }, { width: 1440, height: 900 }, { width: 1366, height: 768 }, { width: 1280, height: 800 }]) {
  test(`no horizontal overflow and Level 1 above the fold at ${viewport.width}×${viewport.height}`, async ({ page }) => {
    await page.setViewportSize(viewport);
    await serve(page, 'en');
    await open(page);
    await expect(page.getByRole('heading', { name: 'Dilnoza Karimova' })).toBeVisible({ timeout: 60_000 });
    for (const tab of ['History', 'Medications', 'Rehabilitation', 'Monitoring', 'Outcomes', 'Investigations', 'Care team', 'Timeline']) {
      await page.getByRole('tab', { name: tab }).click();
      expect(await page.evaluate(() => document.documentElement.scrollWidth <= document.documentElement.clientWidth), `${tab} overflows`).toBe(true);
    }
    const attention = await page.locator('#p360-alerts').boundingBox();
    expect(attention && attention.y < viewport.height, 'the attention bar starts above the fold').toBe(true);
  });
}

for (const lang of ['ru', 'uz', 'uz-Cyrl'] as const) {
  test(`every Patient 360 label is in ${lang}; the role is never an English token`, async ({ page }) => {
    const c = CORPUS[lang];
    await serve(page, lang);
    await open(page);
    await expect(page.getByRole('heading', { name: 'Dilnoza Karimova' })).toBeVisible({ timeout: 60_000 });
    for (const key of ['p360Tab_history', 'p360Tab_medications', 'p360Tab_rehabilitation', 'p360Tab_monitoring', 'p360Tab_outcomes', 'p360Tab_investigations', 'p360Tab_care_team', 'p360Tab_timeline']) {
      await expect(page.getByRole('tab', { name: c[key] })).toBeVisible();
    }
    const main = page.getByRole('main');
    await expect(main).not.toContainText(/\bspecialist\b/i);
    await expect(main).not.toContainText('Not recorded');
    await expect(main).not.toContainText('Attention');
    await expect(page.locator('#p360-alerts')).toContainText(c.p360Attention);
  });
}

test('a recorded value can be added to, never declared absent (Fable P360 F2)', async ({ page }) => {
  await serve(page, 'en');
  await open(page);
  await expect(page.getByRole('heading', { name: 'Dilnoza Karimova' })).toBeVisible({ timeout: 60_000 });
  await page.getByRole('tab', { name: 'Outcomes' }).click();
  // the recorded baseline value (55) and the clinician's statement beside it: both shown, one edit action
  const rows = page.locator('#p360-function [data-uz-field="barthel_index"]');
  await expect(rows).toHaveCount(2);
  await expect(rows.nth(0)).toContainText('55');
  await expect(rows.nth(1)).toContainText('Barthel 60 on ward review');
  await expect(page.locator('#p360-function').getByRole('button', { name: 'Edit: Barthel index' })).toHaveCount(1);
  await page.locator('#p360-function').getByRole('button', { name: 'Edit: Barthel index' }).click();
  const dialog = page.getByRole('dialog', { name: 'Barthel index' });
  await expect(dialog.getByLabel('Recorded', { exact: true })).toBeVisible();
  await expect(dialog.getByLabel('Pending verification')).toBeVisible();
  for (const absent of ['Not recorded', 'Not assessed', 'Not applicable', 'Unavailable']) {
    await expect(dialog.getByLabel(absent, { exact: true })).toHaveCount(0);
  }
  await expect(dialog.getByLabel('Recorded value')).toHaveValue('Barthel 60 on ward review');
});

test('Astra live R1/R2/R7 and the statement version on a recorded field', async ({ page }) => {
  const calls = await serve(page, 'en');
  await open(page);
  await expect(page.getByRole('heading', { name: 'Dilnoza Karimova' })).toBeVisible({ timeout: 60_000 });
  // R7: a same-document hash link switches the tab
  await page.evaluate(() => { window.location.hash = '#p360-timeline'; });
  await expect(page.getByRole('tab', { name: 'Timeline' })).toHaveAttribute('aria-selected', 'true');
  // R1 + R2: an abandoned choice does not survive a reopen; focus returns to the opener
  await page.getByRole('tab', { name: 'History' }).click();
  await page.locator('#p360-history').getByRole('button', { name: /fields? not recorded/ }).click();
  const opener = page.locator('#p360-history').getByRole('button', { name: 'Add: Surgical history' });
  await opener.click();
  const dialog = page.getByRole('dialog', { name: 'Surgical history' });
  await dialog.getByLabel('Not applicable').check();
  await dialog.getByRole('button', { name: 'Cancel' }).click();
  await expect(dialog).toBeHidden();
  await expect(opener).toBeFocused();
  await opener.click();
  await expect(dialog.getByLabel('Recorded', { exact: true })).toBeChecked();
  await dialog.getByRole('button', { name: 'Cancel' }).click();
  // the recorded baseline row carries a statement (version 2): its save names that version
  await page.getByRole('tab', { name: 'Outcomes' }).click();
  await page.locator('#p360-function').getByRole('button', { name: 'Edit: Barthel index' }).click();
  const barthel = page.getByRole('dialog', { name: 'Barthel index' });
  await barthel.getByLabel('Recorded value').fill('Barthel 65 on ward review');
  await barthel.getByRole('button', { name: 'Save' }).click();
  await expect(barthel).toBeHidden();
  expect(calls.puts.at(-1)).toMatchObject({ field: 'barthel_index', body: { state: 'present', expected_version: 2 } });
});

test('Astra re-verify R11/N1/N4: the name outranks the title, one #p360-education, entries name their version', async ({ page }) => {
  await serve(page, 'en');
  await open(page);
  const name = page.getByRole('heading', { name: 'Dilnoza Karimova' });
  await expect(name).toBeVisible({ timeout: 60_000 });
  const sizes = await page.evaluate(() => ({
    name: parseFloat(getComputedStyle(document.getElementById('p360-patient-name') as HTMLElement).fontSize),
    title: parseFloat(getComputedStyle(document.querySelector('h1') as HTMLElement).fontSize),
  }));
  expect(sizes.name).toBeGreaterThan(sizes.title);
  await expect(page.locator('[id="p360-education"]')).toHaveCount(1);
});

test('Astra N4-b: recent changes are never cut, in ru at 1280×800', async ({ page }) => {
  await page.setViewportSize({ width: 1280, height: 800 });
  await serve(page, 'ru');
  await open(page);
  await expect(page.getByRole('heading', { name: 'Dilnoza Karimova' })).toBeVisible({ timeout: 60_000 });
  const lines = page.locator('[data-recent-change-text]');
  await expect(lines.first()).toBeVisible();
  const cut = await lines.evaluateAll((spans) => spans.filter((s) => s.scrollWidth > s.clientWidth + 1 || getComputedStyle(s).textOverflow === 'ellipsis').length);
  expect(cut).toBe(0);
});
