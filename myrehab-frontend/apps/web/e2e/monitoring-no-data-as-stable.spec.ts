/**
 * Regression barrier for T1 (mon:no-data-as-stable, DD-10-d/-k).
 *
 * Root finding (trace_rows_p1.json): `risk_level: 'low'` means only "no
 * unresolved alert" (doctor_workload.py `_queue_priority`) — it is never
 * itself proof that any 7-day measurement was actually taken. The frontend
 * rendered every 'low' patient as "Stable monitoring" regardless, so a
 * patient with no active plan and no 7-day pain or adherence data (Aziz
 * Karimov, Alex Morgan on the live build) was shown as clinically stable in
 * all four languages — the opposite of the "Missing Important Data" state the
 * contract requires.
 *
 * Fixed by requiring `data_state === 'observed'` before the "stable" label
 * renders; a payload with no `data_state` field (an API deployed before the
 * field existed) is treated as NOT observed, in every locale.
 */
import { expect, test } from '@playwright/test';

const STABLE_LABEL: Record<string, string> = {
  en: 'Stable monitoring',
  uz: 'Barqaror kuzatuv',
  ru: 'Стабильное наблюдение',
  'uz-Cyrl': 'Барқарор кузатув',
};

const UNCONFIRMED_LABEL: Record<string, string> = {
  en: 'Insufficient data to confirm stability',
  uz: 'Barqarorlikni tasdiqlash uchun maʼlumot yetarli emas',
  ru: 'Недостаточно данных, чтобы подтвердить стабильность',
  'uz-Cyrl': 'Барқарорликни тасдиқлаш учун маълумот етарли эмас',
};

function workloadPayload(dataState: 'observed' | 'missing_field' | 'unobserved') {
  const patient: Record<string, unknown> = {
    patient_id: 192,
    patient_name: 'No Data Patient',
    risk_score: 0,
    risk_level: 'low',
    unresolved_alerts: 0,
    abnormal_labs: 0,
    avg_pain_7d: null,
    adherence_rate_7d: null,
    active_plan: false,
    top_concern: 'No explicit alert',
    top_concern_code: 'none',
  };
  if (dataState === 'observed') patient.data_state = 'observed';
  else if (dataState === 'unobserved') patient.data_state = 'not_observed';
  // 'missing_field': the field is entirely absent, as from a pre-fix API.
  return {
    total_patients: 1,
    critical_count: 0,
    high_count: 0,
    moderate_count: 0,
    low_count: 1,
    patients: [patient],
  };
}

for (const lang of ['en', 'uz', 'ru', 'uz-Cyrl'] as const) {
  for (const dataState of ['missing_field', 'unobserved'] as const) {
    test(`monitoring never labels a no-data 'low' patient stable (${lang}, data_state=${dataState})`, async ({ page }) => {
      await page.addInitScript((language) => localStorage.setItem('myrehab_lang', language), lang);
      await page.route('**/api/auth/session-context', (route) =>
        route.fulfill({ json: { role: 'doctor', full_name: 'Dr Review', current_clinic_slug: 'main' } }),
      );
      await page.route('**/api/doctor-workload/', (route) => route.fulfill({ json: workloadPayload(dataState) }));
      await page.goto('/dashboard/monitoring');
      await expect(page.locator('main')).toContainText('No Data Patient', { timeout: 15_000 });
      await expect(page.locator('main')).not.toContainText(STABLE_LABEL[lang]);
      await expect(page.locator('main')).toContainText(UNCONFIRMED_LABEL[lang]);
    });
  }

  test(`monitoring labels an actually-observed 'low' patient stable (${lang})`, async ({ page }) => {
    await page.addInitScript((language) => localStorage.setItem('myrehab_lang', language), lang);
    await page.route('**/api/auth/session-context', (route) =>
      route.fulfill({ json: { role: 'doctor', full_name: 'Dr Review', current_clinic_slug: 'main' } }),
    );
    await page.route('**/api/doctor-workload/', (route) => route.fulfill({ json: workloadPayload('observed') }));
    await page.goto('/dashboard/monitoring');
    await expect(page.locator('main')).toContainText('No Data Patient', { timeout: 15_000 });
    await expect(page.locator('main')).toContainText(STABLE_LABEL[lang]);
  });

  /* A separate backend unit is adding data_state to GET /doctor-workload/;
     production does not send it yet. Without this case, absence of
     data_state alone would have been enough to show the neutral copy even
     when the payload's OWN existing fields (avg_pain_7d, adherence_rate_7d)
     already prove a real 7-day observation happened -- mislabelling every
     genuinely stable, already-observed patient as "unconfirmed" the moment
     this ships, on every production payload today. */
  test(`monitoring labels a 'low' patient stable from existing fields alone, pre-data_state API (${lang})`, async ({ page }) => {
    await page.addInitScript((language) => localStorage.setItem('myrehab_lang', language), lang);
    await page.route('**/api/auth/session-context', (route) =>
      route.fulfill({ json: { role: 'doctor', full_name: 'Dr Review', current_clinic_slug: 'main' } }),
    );
    await page.route('**/api/doctor-workload/', (route) =>
      route.fulfill({
        json: {
          total_patients: 1,
          critical_count: 0,
          high_count: 0,
          moderate_count: 0,
          low_count: 1,
          patients: [
            {
              patient_id: 193,
              patient_name: 'Observed Patient',
              risk_score: 0,
              risk_level: 'low',
              unresolved_alerts: 0,
              abnormal_labs: 0,
              avg_pain_7d: 2,
              adherence_rate_7d: null,
              active_plan: true,
              top_concern: 'No explicit alert',
              top_concern_code: 'none',
              // data_state deliberately absent: the pre-fix API shape.
            },
          ],
        },
      }),
    );
    await page.goto('/dashboard/monitoring');
    await expect(page.locator('main')).toContainText('Observed Patient', { timeout: 15_000 });
    await expect(page.locator('main')).toContainText(STABLE_LABEL[lang]);
    await expect(page.locator('main')).not.toContainText(UNCONFIRMED_LABEL[lang]);
  });

  /* ROOT-TRUTH review (rereview:frontend), CLINICAL SAFETY blocking finding:
     doctor_workload.py returns `adherence_rate_7d: 0.0` (never null) whenever
     DailyTask rows were scheduled from today-7 onward — including today's
     still-pending ones — and NONE were completed. That is exactly the
     missing-data case (zero completed prescribed tasks, no pain log in 7
     days), not proof of an observation. Treating any non-null
     adherence_rate_7d as "observed" mislabelled this patient "Stable
     monitoring" instead of the neutral copy. */
  test(`monitoring does not treat adherence_rate_7d=0 as an observation, pre-data_state API (${lang})`, async ({ page }) => {
    await page.addInitScript((language) => localStorage.setItem('myrehab_lang', language), lang);
    await page.route('**/api/auth/session-context', (route) =>
      route.fulfill({ json: { role: 'doctor', full_name: 'Dr Review', current_clinic_slug: 'main' } }),
    );
    await page.route('**/api/doctor-workload/', (route) =>
      route.fulfill({
        json: {
          total_patients: 1,
          critical_count: 0,
          high_count: 0,
          moderate_count: 0,
          low_count: 1,
          patients: [
            {
              patient_id: 194,
              patient_name: 'Zero Adherence Patient',
              risk_score: 0,
              risk_level: 'low',
              unresolved_alerts: 0,
              abnormal_labs: 0,
              avg_pain_7d: null,
              adherence_rate_7d: 0,
              active_plan: true,
              top_concern: 'No explicit alert',
              top_concern_code: 'none',
              // data_state deliberately absent: the pre-fix API shape.
            },
          ],
        },
      }),
    );
    await page.goto('/dashboard/monitoring');
    await expect(page.locator('main')).toContainText('Zero Adherence Patient', { timeout: 15_000 });
    await expect(page.locator('main')).not.toContainText(STABLE_LABEL[lang]);
    await expect(page.locator('main')).toContainText(UNCONFIRMED_LABEL[lang]);
  });
}
