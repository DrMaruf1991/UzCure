import { expect, test } from '@playwright/test';
import { API_GLOB, apiPath } from './support/local-api';
import { mockToday, TODAY_EMPTY } from './support/today-fixtures';

test('a succeeded draft in Today opens its canonical job, not a patient or plan ID', async ({ page }) => {
  await mockToday(page, { today: {
    ...TODAY_EMPTY,
    blocks: { ...TODAY_EMPTY.blocks, plan_reviews: [{
      id: 'audit-draft', source: 'plan_job', patient_id: 1, patient_name: 'Audit draft',
      reason: 'pending approval', severity: 'normal', deep_link: '/plans/jobs/audit-draft',
      context: { edit_count: 3 },
    }] },
  } });
  await page.goto('/dashboard/today');
  const row = page.getByRole('row', { name: /Audit draft/ });
  await expect(row.locator('a[href]')).toHaveAttribute('href', '/dashboard/composer?job_id=audit-draft');
  await expect(row).not.toContainText('No safety flags raised');
});

for (const [status, lang] of [[200, 'en'], [200, 'ru'], [200, 'uz'], [200, 'uz-Cyrl'], [500, 'en']] as const) {
  test(`Patient360 empty chart HTTP ${status} (${lang}) distinguishes unknown facts from load failure`, async ({ page }) => {
    await page.addInitScript(value => localStorage.setItem('myrehab_lang', value), lang);
    await page.route(API_GLOB, async route => {
      const endpoint = apiPath(route.request().url());
      if (endpoint === '/auth/session-context') return route.fulfill({ json: {
        role: 'doctor', user_id: 7, display_name: 'Audit doctor', current_clinic_slug: 'qa', workspace_read_only: false,
      } });
      if (endpoint === '/doctor-patient/my') return route.fulfill({ json: [{ patient_id: 1, name: 'Audit patient' }] });
      if (endpoint === '/doctor-patient/patient/1/chart') return route.fulfill({ status, json: {
        patient_id: 1,
        // The server states every field; nothing recorded is `not_recorded` (engine chart_vocabulary).
        clinical_context: [{ field: 'diagnosis', value: null, field_state: 'not_recorded', source: 'none', observed_at: null, domain: 'diagnosis' }],
        rehabilitation_context: [{ field: 'patient_goals', value: null, field_state: 'not_recorded', source: 'none', observed_at: null, domain: 'rehabilitation' }],
        medications: [], recent_symptoms: [], alerts: [], recent_task_executions: [], alert_count: 0, active_medication_count: 0,
      } });
      if (endpoint === '/plans/patient/1') return route.fulfill({ json: [] });
      if (endpoint === '/plans/jobs') return route.fulfill({ json: { items: [] } });
      return route.fulfill({ status: 404, json: {} });
    });
    await page.goto('/dashboard/patient-chart?patient_id=1');
    if (status === 200) {
      await expect(page.locator('#p360-clinical-record [data-uz-field="diagnosis"]')).toHaveAttribute('data-uz-state', 'not_recorded');
      await expect(page.locator('#p360-rehab-record [data-uz-field="patient_goals"]')).toHaveAttribute('data-uz-state', 'not_recorded');
      await expect(page.locator('#p360-clinical-record')).not.toContainText('did not load');
      await expect(page.locator('[data-uz-state="unknown"]')).toHaveCount(0);
    } else {
      await expect(page.getByText('We could not load the patient chart.')).toBeVisible();
      await expect(page.locator('[data-uz-field]')).toHaveCount(0);
    }
  });
}
