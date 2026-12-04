import { expect, test, type Page } from '@playwright/test';

/**
 * DD-12 MDT rebuild barriers.
 *
 * 1. MDT opens on the list of sessions/cases, never a create form (measured:
 *    a create-form-first landing would show the "Clinical question" textarea
 *    from the create form before any session is selected — asserted absent).
 * 2. Selecting a session renders the case detail the server already holds —
 *    summary, clinical question, participants, decisions (with responsible
 *    owner + deadline), recommendations (with follow-up) and the audit trail
 *    — read-only, distinct from the write forms below it.
 * 3. Specialties/statuses localize through the shared vocabulary; "MDT" stays
 *    the English product name in every locale.
 */

const basePath = process.env.NEXT_PUBLIC_BASE_PATH ?? '';

const SESSION = {
  session_id: 501,
  patient_id: 42,
  patient_label: 'Patient #42',
  status: 'scheduled',
  conference_type: 'case_review',
  urgency: 'within_48h',
  scheduled_start: '2026-09-20T09:00:00Z',
  scheduled_end: '2026-09-20T09:45:00Z',
  timezone: 'Asia/Tashkent',
  team_id: 9,
  mdt_meeting_id: 77,
  source_scope: 'own_clinic',
  requesting_doctor_id: 5,
  requesting_doctor_name: 'Dr. Aliyeva',
  invitations: [{ user_id: 6, status: 'accepted' }, { user_id: 7, status: 'delivered' }],
};

async function mockMdt(page: Page) {
  await page.route('**/api/**', async (route) => {
    const request = route.request();
    const url = new URL(request.url());
    const path = url.pathname.replace(/^\/api/, '');
    const json = (body: unknown, status = 200) =>
      route.fulfill({ status, contentType: 'application/json', body: JSON.stringify(body) });

    if (path === '/auth/session-context')
      return json({ role: 'doctor', current_clinic_slug: 'qa', workspace_read_only: false });
    if (path === '/mdt/dashboard') {
      return json({
        today_meetings: [SESSION],
        pending_invitations: [],
        pending_access_requests: [],
        live_meetings: [],
        completed_recent: [],
        decisions_pending: 1,
        notification_status: 'configured',
        notification_leads: {},
        notification_note: 'All MDT meeting reminders are scheduled.',
      });
    }
    if (path === '/mdt/patients/search') return json({ results: [] });
    if (path === '/mdt/eligible-doctors') return json({ doctors: [] });
    if (path === '/mdt/access-requests/approved') return json({ requests: [] });
    if (path === `/mdt/sessions/${SESSION.session_id}` && request.method() === 'GET') {
      return json({
        session: SESSION,
        audit_tail: [
          { id: 1, event_type: 'conference_scheduled', actor_id: 5, details: {}, created_at: '2026-09-18T10:00:00Z' },
          { id: 2, event_type: 'decision_saved', actor_id: 5, details: {}, created_at: '2026-09-18T10:05:00Z' },
        ],
      });
    }
    if (path === `/mdt/sessions/${SESSION.session_id}/case-packet`) {
      return json({
        case_packet: {
          patient_label: 'Patient #42',
          privacy_level: 'full_case',
          question_for_mdt: 'Should weight-bearing progress this week?',
          reason_referral: 'Persistent knee effusion after phase 2 exercises.',
          clinical_detail_redacted: false,
        },
      });
    }
    if (path === `/mdt/sessions/${SESSION.session_id}/decisions`) {
      return json({
        decisions: [
          {
            decision_id: 12,
            decision_type: 'plan_change',
            summary: 'Hold weight-bearing progression one week',
            rationale: 'Effusion has not resolved',
            owner_user_id: 5,
            owner_name: 'Dr. Aliyeva',
            due_date: '2026-09-27T09:00:00Z',
            status: 'open',
            created_at: '2026-09-18T10:05:00Z',
          },
        ],
      });
    }
    if (path === `/mdt/sessions/${SESSION.session_id}/recommendations`) {
      return json({
        recommendations: [
          {
            recommendation_id: 8,
            author_name: 'Dr. Karimov',
            author_role: 'doctor',
            specialty: 'orthopedics',
            assessment: 'Effusion consistent with overload',
            recommendation: 'Reduce load, add cryotherapy',
            rationale: null,
            contraindications: null,
            confidence: 'moderate',
            rehab_plan_modification_suggested: 'yes',
            follow_up: 'Re-image if swelling persists past 10 days.',
            created_at: '2026-09-18T10:10:00Z',
          },
        ],
      });
    }
    if (path === `/mdt/sessions/${SESSION.session_id}/plan-change-proposals`) return json({ proposals: [] });
    return json({ detail: `Unhandled test endpoint: ${path}` }, 404);
  });
}

test('MDT opens on the list of sessions, not a create form', async ({ page }) => {
  await mockMdt(page);
  await page.goto(`${basePath}/dashboard/mdt`, { waitUntil: 'domcontentloaded' });
  // The session list renders open, visible, with no click needed.
  const list = page.locator('[data-mdt-session-card]', { hasText: 'Patient #42' }).first();
  await expect(list).toBeVisible();
  await expect(page.getByRole('button', { name: 'Consilium decisions' }).first()).toBeVisible();

  // Creating a session is still possible — the header action opens it in a
  // drawer — but its form is closed on load, never above or instead of the
  // list. (Was: a closed <details> disclosure; the redesign moved the form
  // into a kit Drawer.)
  await expect(page.getByRole('button', { name: 'Create case conference' }).first()).toBeVisible();
  await expect(page.getByPlaceholder('What decision does the team need to make?')).toBeHidden();

  // The list itself is on screen on load.
  await expect(page.getByRole('heading', { name: 'Cross-patient work queue' })).toBeVisible();
});

test('selecting a session renders read-only case detail: summary, participants, decisions, recommendations, audit', async ({ page }) => {
  await mockMdt(page);
  await page.goto(`${basePath}/dashboard/mdt`, { waitUntil: 'domcontentloaded' });
  await page.getByRole('button', { name: 'Consilium decisions' }).first().click();

  await expect(page.getByText('Should weight-bearing progress this week?')).toBeVisible();
  await expect(page.getByText('Persistent knee effusion after phase 2 exercises.')).toBeVisible();
  await expect(page.getByText('Requesting: Dr. Aliyeva')).toBeVisible();
  await expect(page.getByText('User #6', { exact: false })).toBeVisible();
  await expect(page.getByText('Hold weight-bearing progression one week')).toBeVisible();
  await expect(page.getByText('Dr. Aliyeva').first()).toBeVisible();
  await expect(page.getByText('Reduce load, add cryotherapy')).toBeVisible();
  await expect(page.getByText('Re-image if swelling persists past 10 days.', { exact: false })).toBeVisible();
  await expect(page.getByText('Decision recorded', { exact: false })).toBeVisible();
});

const locales = [
  { code: 'en', mdt: 'MDT', decisionsButton: 'Consilium decisions', caseSummary: 'Case summary' },
  { code: 'uz', mdt: 'MDT', decisionsButton: 'Konsilium qarorlari', caseSummary: 'Ish boʻyicha xulosa' },
  { code: 'ru', mdt: 'MDT', decisionsButton: 'Решения консилиума', caseSummary: 'Сводка по делу' },
  { code: 'uz-Cyrl', mdt: 'MDT', decisionsButton: 'Консилиум қарорлари', caseSummary: 'Иш бўйича хулоса' },
] as const;

for (const locale of locales) {
  test(`MDT case detail renders in ${locale.code} with MDT kept as the English product name`, async ({ page }) => {
    await page.addInitScript((language) => localStorage.setItem('uzcure.lang', language), locale.code);
    await mockMdt(page);
    await page.goto(`${basePath}/dashboard/mdt`, { waitUntil: 'domcontentloaded' });
    await expect(page.getByText(locale.mdt, { exact: true }).first()).toBeVisible();
    await page.getByRole('button', { name: locale.decisionsButton }).first().click();
    await expect(page.getByText(locale.caseSummary, { exact: true })).toBeVisible();
  });
}

const viewports = [
  { name: '1366x768', width: 1366, height: 768, dpr: 1 },
  { name: '1920x1080', width: 1920, height: 1080, dpr: 1 },
  { name: '1536x864@1.25', width: 1229, height: 691, dpr: 1.25 },
] as const;

for (const viewport of viewports) {
  test(`MDT case detail has no horizontal overflow at ${viewport.name}`, async ({ browser }) => {
    const context = await browser.newContext({
      viewport: { width: viewport.width, height: viewport.height },
      deviceScaleFactor: viewport.dpr,
    });
    const page = await context.newPage();
    await mockMdt(page);
    await page.goto(`${basePath}/dashboard/mdt`, { waitUntil: 'domcontentloaded' });
    await page.getByRole('button', { name: 'Consilium decisions' }).first().click();
    await expect(page.getByText('Case summary')).toBeVisible();
    const overflow = await page.evaluate(() => ({
      scrollWidth: document.documentElement.scrollWidth,
      clientWidth: document.documentElement.clientWidth,
    }));
    expect(overflow.scrollWidth, JSON.stringify(overflow)).toBeLessThanOrEqual(overflow.clientWidth + 1);
    await context.close();
  });
}
