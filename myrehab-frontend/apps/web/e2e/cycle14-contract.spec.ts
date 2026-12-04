/* Part 7 cycle 14: the plan screen holds still, GP plans open, a patient's plan
 * document keeps its identity, and clinic join requests render as records.
 * Every backend call is mocked at the network edge; the door is not used. */
import { expect, test, type Page } from '@playwright/test';
import { mockRehabApi, PLAN_JOB } from './fixtures/rehab-generation';

const basePath = process.env.NEXT_PUBLIC_BASE_PATH ?? '';

async function session(page: Page, role: string) {
  await page.addInitScript(() => localStorage.setItem('myrehab_lang', 'en'));
  await page.route('**/api/auth/session-context', (route) =>
    route.fulfill({ json: { authenticated: true, role, full_name: 'Test User', current_clinic_slug: 'main', workspace_session: true } }),
  );
}

test.describe('the plan section strip holds one height', () => {
  for (const [width, height] of [[1280, 673], [1093, 614], [1024, 700]] as const) {
    test(`at ${width}x${height} the strip is one row and the current link does not change its size`, async ({ page }) => {
      await page.setViewportSize({ width, height });
      await mockRehabApi(page);
      await page.goto(`${basePath}/dashboard/composer?job_id=${PLAN_JOB}`, { waitUntil: 'domcontentloaded' });
      await page.locator('[data-screen="plan"]').waitFor({ state: 'visible', timeout: 90_000 });
      const facts = await page.evaluate(() => {
        /* The section index shown at this width: the chip bar below xl, the rail list from xl. */
        const strip = [...document.querySelectorAll<HTMLElement>('[data-plan-nav-strip]')].find((el) => el.getClientRects().length > 0) as HTMLElement;
        const chips = strip.getAttribute('data-plan-nav-strip') === 'chips';
        const nav = (chips ? strip.firstElementChild : strip) as HTMLElement;
        const links = [...strip.querySelectorAll<HTMLElement>('[data-plan-nav]')];
        const heights = new Set<number>();
        const widths: number[][] = [];
        for (const link of links) {
          links.forEach((x) => x.removeAttribute('aria-current'));
          link.setAttribute('aria-current', 'true');
          heights.add(Math.round(strip.getBoundingClientRect().height));
          widths.push(links.map((x) => Math.round(x.getBoundingClientRect().width)));
        }
        const widthSets = new Set(widths.map((w) => w.join(',')));
        return {
          /* A rail list is one column by design; only the chip bar is a row. */
          wrap: chips ? getComputedStyle(nav).flexWrap : 'nowrap',
          heights: [...heights],
          widthVariants: widthSets.size,
          stripShare: chips ? strip.getBoundingClientRect().height / innerHeight : 0,
          rootScroll: getComputedStyle(document.documentElement).scrollBehavior,
          anchor: getComputedStyle(strip).overflowAnchor,
        };
      });
      expect(facts.wrap, 'the strip never wraps to a second row').toBe('nowrap');
      expect(facts.heights, 'the strip has one height whichever link is current').toHaveLength(1);
      expect(facts.widthVariants, 'no link changes width when it becomes current').toBe(1);
      expect(facts.stripShare, 'the strip takes less than a fifth of the viewport').toBeLessThan(0.2);
      expect(facts.rootScroll).toBe('auto');
      expect(facts.anchor).toBe('none');
    });
  }
});

test('a GP opens a continuity plan in place and the URL keeps it', async ({ page }) => {
  await session(page, 'gp');
  const item = { plan_id: 4, patient_id: 179, patient_name: 'Dilnoza Rahimova', status: 'delivered', version_number: 1, current_phase_number: 1, total_phases: 1 };
  await page.route('**/api/territory/care-plans', (route) => route.fulfill({ json: { items: [item], summary: { total: 1 } } }));
  await page.route('**/api/territory/care-plans/4', (route) =>
    route.fulfill({
      json: {
        ...item,
        diagnosis: 'Right knee osteoarthritis',
        duration_weeks: 8,
        phases: [
          {
            phase_number: 1, phase_name: 'Protect and activate', clinical_goals: 'Walk 200 m', entry_criteria: null, exit_criteria: 'Pain under 3/10 on stairs', regression_criteria: 'Swelling', expected_duration_days: 14, is_current: true,
            exercises: [{ name: 'Sit-to-stand from a raised chair', instructions: 'Nose over toes', sets: 3, reps: 8, hold_seconds: null, duration_minutes: null, frequency: 'Twice daily', days_per_week: 6, stop_if_pain_exceeds: 4, precautions: 'Supervised', contraindications: null }],
          },
        ],
      },
    }),
  );
  await page.goto(`${basePath}/dashboard/gp-care-plans`, { waitUntil: 'domcontentloaded' });
  await page.getByRole('button', { name: 'Open plan' }).click();
  const panel = page.getByRole('region', { name: /Dilnoza Rahimova/ });
  await expect(panel).toBeVisible();
  await expect(panel).toContainText('Right knee osteoarthritis');
  await expect(panel.getByRole('heading', { level: 3 })).toContainText(/Phase 1 · Protect and activate · current/);
  const exerciseRow = panel.getByRole('row', { name: /Sit-to-stand from a raised chair/ });
  await expect(exerciseRow).toBeVisible();
  await expect(exerciseRow).toContainText('3 × 8');
  await expect(exerciseRow).toContainText('4/10');
  await expect(page).toHaveURL(/plan=4/);
  await page.getByRole('button', { name: 'Close plan' }).first().click();
  await expect(page).not.toHaveURL(/plan=4/);
});

test('the GP population page groups the caseload by queue instead of repeating the flat list', async ({ page }) => {
  await session(page, 'gp');
  const base = { territory: { id: 1, code: 't', name: 'Demonstration territory' }, organization: null, acknowledged_at: null, first_contact_at: null, access_basis: 'named_holder' };
  await page.route('**/api/territory/patients', (route) =>
    route.fulfill({
      json: {
        items: [
          { ...base, assignment_id: 3, patient_id: 179, patient_name: 'Dilnoza Rahimova', handover_state: 'treatment_center', queue: 'handover' },
          { ...base, assignment_id: 4, patient_id: 181, patient_name: 'Sultanova rahima', handover_state: 'home', queue: 'follow_up' },
        ],
        summary: { total: 2 },
      },
    }),
  );
  await page.goto(`${basePath}/dashboard/gp-population`, { waitUntil: 'domcontentloaded' });
  const handover = page.getByRole('region', { name: 'Hospital to home' });
  await expect(handover).toContainText('Dilnoza Rahimova');
  await expect(handover).toContainText('1');
  await expect(page.getByRole('region', { name: 'Follow-up' })).toContainText('Sultanova rahima');
  await expect(page.getByRole('region', { name: 'Needs first contact' })).toContainText('Nobody in this queue.');
});

test("a patient's plan document opens that plan, by id", async ({ page }) => {
  await session(page, 'patient');
  await page.route('**/api/patient/documents', (route) =>
    route.fulfill({
      json: {
        documents: [
          { id: 'plan_4', doc_type: 'plan', title: 'Rehabilitation plan', date: '2026-09-01T09:30:00Z', status: 'delivered', status_key: 'delivered', title_key: null },
          // approved but not delivered: the plan page cannot return it, so no dead link is offered
          { id: 'plan_3', doc_type: 'plan', title: 'Earlier plan', date: '2026-08-01T09:30:00Z', status: 'approved', status_key: 'approved', title_key: null },
        ],
      },
    }),
  );
  await page.route('**/api/patient/documents/summary', (route) => route.fulfill({ json: { total_documents: 1, plans: 1, lab_results: 0, medications: 0 } }));
  await page.goto(`${basePath}/dashboard/patient-documents`, { waitUntil: 'domcontentloaded' });
  await expect(page.getByRole('link', { name: 'Open' })).toHaveCount(1);
  await expect(page.getByRole('link', { name: 'Open' })).toHaveAttribute('href', /patient-plan\?plan=4$/);
  // and the plan page asks the API for that plan
  /* The page asks for the chosen plan AND for the latest one, in parallel,
     so it can say when the chosen plan has been replaced (patient-plan.tsx):
     every request is recorded, not only the last. */
  const asked: string[] = [];
  await page.route('**/api/plans/my/current**', (route) => {
    asked.push(route.request().url());
    return route.fulfill({ json: { status: 'no_plan', plan: null } });
  });
  await page.goto(`${basePath}/dashboard/patient-plan?plan=4`, { waitUntil: 'domcontentloaded' });
  await expect.poll(() => asked.filter((url) => /[?&]plan_id=4(?:&|$)/.test(url)).length).toBe(1);
  // ...and the latest plan, unqualified, to detect a replacement.
  await expect.poll(() => asked.filter((url) => !/plan_id=/.test(url)).length).toBe(1);
});

test('clinic join requests render as records with the doctor named', async ({ page }) => {
  await session(page, 'clinic_admin');
  // The specialty names come from the backend vocabulary (lib/specialties); an
  // unmocked call from a mocked session would 401 and end the session.
  await page.route('**/api/eb-feed/specialties', (route) => route.fulfill({ json: { specialties: [], labels: {} } }));
  await page.route('**/api/clinic/join-requests**', (route) =>
    route.fulfill({
      json: {
        requests: [{ id: 7, doctor_user_id: 12, doctor_name: 'Dr Aziz Karimov', doctor_specialty: 'Physiatry', clinic_id: 1, clinic_name: 'Main', status: 'invited', initiated_by: 'doctor', direction: 'incoming', title: 'Consultant', employment_type: 'employee', created_at: '2026-09-05T08:00:00Z' }],
        total: 1,
      },
    }),
  );
  await page.goto(`${basePath}/dashboard/clinic-requests`, { waitUntil: 'domcontentloaded' });
  /* The page used to render every row in one read-only table with a raw "Invited"
     status. A doctor-initiated `invited` row is a request awaiting this
     administrator's decision, so the oracle is now stronger: the record is named,
     sits under "Awaiting your decision", and carries the two decisions. */
  const awaiting = page.getByRole('region', { name: 'Awaiting your decision' });
  const table = awaiting.getByRole('table');
  await expect(table).toBeVisible();
  await expect(table.getByRole('columnheader', { name: /Specialty/ })).toBeVisible();
  const row = table.getByRole('row', { name: /Dr Aziz Karimov/ });
  await expect(row).toContainText('Dr Aziz Karimov');
  await expect(row).toContainText('Physiatry');
  await expect(row.getByRole('button', { name: 'Approve' })).toBeVisible();
  await expect(row.getByRole('button', { name: 'Decline' })).toBeVisible();
});
