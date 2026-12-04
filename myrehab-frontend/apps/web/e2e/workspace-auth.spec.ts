import { expect, test, type Page } from '@playwright/test';
import { enterWorkspace } from "./support/workspace-entry";

/**
 * Interactive targets below the 40px floor this product enforces.
 *
 * route-sweep.spec.ts applies the same rule but never authenticates, so it only
 * ever measured signed-out gate states. Authenticated screens went unchecked,
 * which is how a 143x20 video link shipped on /dashboard/patient-plan while the
 * suite stayed green. The visibility exclusions mirror route-sweep exactly,
 * including `clip-path: inset(50%)` so a focus-revealed skip link is not counted.
 */
async function undersizedTargetsOn(page: Page): Promise<string[]> {
  return page.evaluate(() =>
    [...document.querySelectorAll('a,button,[role="button"],input,select,summary')].flatMap(
      (element) => {
        const rect = element.getBoundingClientRect();
        const style = getComputedStyle(element);
        const visible =
          style.visibility !== 'hidden' &&
          style.display !== 'none' &&
          style.clipPath !== 'inset(50%)' &&
          rect.width > 0 &&
          rect.height > 0;
        if (!visible || (rect.width >= 40 && rect.height >= 40)) return [];
        const label = ((element as HTMLElement).innerText || '').trim().slice(0, 24);
        return [`${element.tagName}:${Math.round(rect.width)}x${Math.round(rect.height)}:${label}`];
      }
    )
  );
}

const basePath = process.env.NEXT_PUBLIC_BASE_PATH ?? '';
const apiBase = process.env.NEXT_PUBLIC_API_BASE_URL ?? 'http://127.0.0.1:8000/api';
const appOrigin = new URL(process.env.PLAYWRIGHT_BASE_URL ?? `http://127.0.0.1:${process.env.PLAYWRIGHT_PORT ?? '3100'}`).origin;
/* The sign-in page's role key for each workspace button (workspace-role-access.tsx). */
const ENTRY_KEY: Record<string, import('./support/workspace-entry').WorkspaceRole> = {
  Doctor: 'doctor', 'General practitioner': 'gp', Patient: 'patient',
  'Patronage nurse': 'nurse', Caregiver: 'caregiver', 'Clinic administrator': 'clinic_admin',
};

const workspaceRoles = [
  {
    requestedRole: 'doctor',
    buttonName: 'Doctor',
    sessionRole: 'doctor',
    clinicSlug: 'qa',
    expectedPath: '/dashboard/today'
  },
  // GP territory authority is independent of a specialist-clinic membership;
  // its approved workspace therefore resolves the platform default clinic
  // context, just as the live backend does.
  {
    requestedRole: 'gp',
    buttonName: 'General practitioner',
    sessionRole: 'gp',
    clinicSlug: 'default',
    expectedPath: '/dashboard/gp-today'
  },
  {
    requestedRole: 'patient',
    buttonName: 'Patient',
    sessionRole: 'patient',
    clinicSlug: 'qa',
    expectedPath: '/dashboard/patient-today'
  },
  {
    requestedRole: 'nurse',
    buttonName: 'Patronage nurse',
    sessionRole: 'nurse',
    clinicSlug: 'default',
    expectedPath: '/dashboard/nurse'
  },
  {
    requestedRole: 'caregiver',
    buttonName: 'Caregiver',
    sessionRole: 'caregiver',
    clinicSlug: 'qa',
    expectedPath: '/dashboard/caregiver'
  },
  {
    requestedRole: 'clinic_admin',
    buttonName: 'Clinic administrator',
    sessionRole: 'clinic_admin',
    clinicSlug: 'qa',
    expectedPath: '/dashboard/clinic'
  },
  // Administrator capability is covered separately; the ordinary six roles
  // remain available without enabling privileged staging access.
] as const;
const credentialEnv = (key: string) => process.env[`UZCURE_TEST_${key}`] ?? '';
const credentialRoles = [
  {
    label: 'Doctor',
    phone: credentialEnv('DOCTOR_PHONE'),
    password: credentialEnv('DOCTOR_PASSWORD'),
    sessionRole: 'doctor',
    expectedPath: '/dashboard/today',
    clinicSlug: 'qa'
  },
  {
    label: 'Clinic Admin',
    phone: credentialEnv('CLINIC_ADMIN_PHONE'),
    password: credentialEnv('CLINIC_ADMIN_PASSWORD'),
    sessionRole: 'clinic_admin',
    expectedPath: '/dashboard/clinic',
    clinicSlug: 'qa'
  },
  {
    label: 'Nurse',
    phone: credentialEnv('NURSE_PHONE'),
    password: credentialEnv('NURSE_PASSWORD'),
    sessionRole: 'nurse',
    expectedPath: '/dashboard/nurse',
    clinicSlug: null
  },
  {
    label: 'Patient',
    phone: credentialEnv('PATIENT_PHONE'),
    password: credentialEnv('PATIENT_PASSWORD'),
    sessionRole: 'patient',
    expectedPath: '/dashboard/patient-today',
    clinicSlug: 'qa'
  },
  {
    label: 'Caregiver',
    phone: credentialEnv('CAREGIVER_PHONE'),
    password: credentialEnv('CAREGIVER_PASSWORD'),
    sessionRole: 'caregiver',
    expectedPath: '/dashboard/caregiver',
    clinicSlug: null
  },
  {
    label: 'System Admin',
    phone: credentialEnv('SYSTEM_ADMIN_PHONE'),
    password: credentialEnv('SYSTEM_ADMIN_PASSWORD'),
    sessionRole: 'admin',
    expectedPath: '/dashboard/admin',
    clinicSlug: null
  }
] as const;
const runAllPreservedCredentials = process.env.RUN_ALL_PRESERVED_CREDENTIAL_LOGINS === '1';
const availableCredentialRoles = credentialRoles.filter((role) => role.phone && role.password);
const credentialSmokeRoles = runAllPreservedCredentials
  ? availableCredentialRoles
  : availableCredentialRoles.slice(0, 1);

test.describe('workspace authenticated React handoff', () => {
  /* The sign-in page was rebuilt from the approved redesign (42e957da,
     2026-09-23): the role comes from the server after sign-in, so there is no
     role selector, and the six passwordless workspaces are offered inline in
     one named group rather than behind a dialog. */
  test('signed-out UzCure login without administrator capability offers six passwordless entries', async ({
    page
  }) => {
    await page.route(`${apiBase.replace(/\/$/, '')}/public/client-config`, route => route.fulfill({
      contentType: 'application/json', body: JSON.stringify({ workspace_system_admin_access_enabled: false }),
    }));
    await page.goto(`${basePath}/login`, { waitUntil: 'domcontentloaded' });
    await expect(page.getByRole('heading', { name: 'Sign in', exact: true })).toBeVisible();
    const workspaces = page.getByRole('group', { name: 'Explore all six workspaces' });
    await expect(workspaces).toHaveAttribute('data-workspace-roles', '');
    await expect(workspaces.locator('[data-workspace-role]')).toHaveCount(6);
    await expect(workspaces.getByRole('button', { name: 'Doctor', exact: true })).toBeVisible();
    await expect(workspaces.getByRole('button', { name: 'General practitioner', exact: true })).toBeVisible();
    // Without the explicit staging capability, administrator access stays credential-only.
    await expect(workspaces.getByRole('button', { name: 'System administrator', exact: true })).toHaveCount(0);
    await expect(page.getByText('without a phone number or password', { exact: false })).toBeVisible();
    expect(
      await page.evaluate(
        () => document.documentElement.scrollWidth <= document.documentElement.clientWidth
      )
    ).toBe(true);
  });

  test('request access preserves real SMS OTP registration contract without touching demo users', async ({
    page
  }) => {
    const registerPayloads: string[] = [];
    await page.route(`${apiBase.replace(/\/$/, '')}/auth/register`, async (route) => {
      registerPayloads.push(route.request().postData() ?? '');
      await route.fulfill({
        contentType: 'application/json',
        body: JSON.stringify({
          status: 'otp_sent',
          registration_id: 'reg-contract-proof',
          expires_in: 300,
          message: 'Verification code sent'
        })
      });
    });

    await page.goto(`${basePath}/login`, { waitUntil: 'domcontentloaded' });
    await page.getByRole('tab', { name: 'Request access' }).click();
    await expect(
      page.getByText('Clinic assignment is confirmed after administrator review.')
    ).toBeVisible();
    await page.locator('select[name="role"]').selectOption('doctor');
    await page.locator('input[name="full_name"]').fill('Registration Contract Proof');
    await page.locator('input[name="phone"]').fill('+998 90 000 99 91');
    await page.locator('input[name="password"]').fill('Contract1991@');
    await page.getByRole('button', { name: 'Register and verify phone' }).click();
    await expect(page.getByText('Enter SMS code')).toBeVisible();
    await expect(page.locator('input[name="otp"]')).toHaveAttribute('maxlength', '6');
    expect(JSON.parse(registerPayloads[0])).toMatchObject({
      phone: '+998 90 000 99 91',
      password: 'Contract1991@',
      full_name: 'Registration Contract Proof',
      role: 'doctor'
    });
    expect(
      await page.evaluate(
        () => document.documentElement.scrollWidth <= document.documentElement.clientWidth
      )
    ).toBe(true);
  });

  test('Explore workspace Doctor button opens the connected doctor dashboard', async ({ page }) => {
    await enterWorkspace(page, 'doctor', new RegExp(`${basePath}/dashboard/today$`));
    await expect(page.getByRole('heading', { level: 1 }).first()).toBeVisible();
    await expect(page.getByRole('heading', { name: 'Clinical command center' })).toBeVisible();
    await expect(page.getByRole('link', { name: 'Open patient directory' })).toBeVisible();
    await expect(page.getByRole('table').getByText('Patient').first()).toBeVisible();
    expect(
      await page.evaluate(
        () => document.documentElement.scrollWidth <= document.documentElement.clientWidth
      )
    ).toBe(true);
  });

  for (const workspaceRole of workspaceRoles) {
    test(`${workspaceRole.buttonName} expert entry opens its connected passwordless workspace`, async ({ page }) => {
      const entry = page.locator(`[data-workspace-roles] [data-workspace-role="${ENTRY_KEY[workspaceRole.buttonName]}"]`);
      await page.goto(`${basePath}/login`, { waitUntil: 'domcontentloaded' });
      await expect(entry).toHaveAccessibleName(workspaceRole.buttonName);
      await enterWorkspace(page, ENTRY_KEY[workspaceRole.buttonName], new RegExp(`${basePath}${workspaceRole.expectedPath}$`));
      await expect(page.locator('main h1')).toBeVisible();
    });
  }

  test('doctor Today restores the original clinical command-center priorities without fake alert counts', async ({
    page
  }) => {
    const doctorTodayRequests: string[] = [];
    page.on('request', (request) => {
      if (
        request.url().includes('/auth/session-context') ||
        request.url().includes('/doctor-patient/my')
      ) {
        doctorTodayRequests.push(request.url());
      }
    });
    await page.route(`${apiBase.replace(/\/$/, '')}/auth/session-context`, async (route) => {
      await route.fulfill({
        contentType: 'application/json',
        body: JSON.stringify({
          authenticated: true,
          user_id: 1,
          role: 'doctor',
          current_clinic_id: 22,
          current_clinic_slug: 'qa',
          workspace_context_available: true
        })
      });
    });
    await page.route(`${apiBase.replace(/\/$/, '')}/doctor-patient/my`, async (route) => {
      await route.fulfill({
        contentType: 'application/json',
        body: JSON.stringify([
          {
            patient_id: 150,
            patient_user_id: 157,
            name: 'Sobir Amirov',
            diagnosis: null,
            assignment_role: 'specialist'
          }
        ])
      });
    });
    await page.goto(`${basePath}/login`, { waitUntil: 'domcontentloaded' });
    const workspace = await page.evaluate(
      async (endpoint) => {
        const response = await fetch(`${endpoint}/auth/workspace-access`, {
          method: 'POST',
          credentials: 'include',
          headers: { 'Content-Type': 'application/json', Accept: 'application/json' },
          body: JSON.stringify({ role: 'doctor' })
        });
        return { status: response.status, body: await response.text() };
      },
      apiBase.replace(/\/$/, '')
    );
    expect(workspace.status, workspace.body).toBe(200);
    await page.goto(`${basePath}/dashboard/today`, { waitUntil: 'domcontentloaded' });
    await expect
      .poll(() => doctorTodayRequests.some((url) => url.includes('/auth/session-context')))
      .toBe(true);
    await expect
      .poll(() => doctorTodayRequests.some((url) => url.includes('/doctor-patient/my')))
      .toBe(true);
    await expect(page.getByRole('heading', { name: 'Clinical command center' })).toBeVisible();
    for (const signal of [
      'High-risk alerts',
      'Deterioration watch',
      'Abnormal monitoring',
      'Missed rehabilitation',
      'Plans awaiting approval',
      'Scheduled reviews',
      'Unread clinical messages',
      'MDT actions',
      'Plan progression'
    ]) {
      await expect(
        page.getByRole('article').filter({ has: page.getByRole('heading', { name: signal }) })
      ).toBeVisible();
    }
    await expect(page.getByRole('tab', { name: 'Today' })).toHaveAttribute('aria-selected', 'true');
    await expect(page.getByRole('heading', { name: 'Priority queue' })).toBeVisible();
    await expect(
      page.getByText('A dash means no count was recorded; it does not mean zero.')
    ).toBeVisible();
    await expect(page.locator('main')).not.toContainText(/fake counts|evidence boundary/i);
    expect(
      await page.evaluate(
        () => document.documentElement.scrollWidth <= document.documentElement.clientWidth
      )
    ).toBe(true);
  });

  test('doctor workspace preserves the original eight-item clinical menu', async ({ page }) => {
    await enterWorkspace(page, 'doctor', new RegExp(`${basePath}/dashboard/today$`));
    const menu = page.getByRole('navigation', { name: 'Workspace navigation' });
    for (const item of [
      'Today',
      'Patients',
      'New plan',
      'Monitoring',
      'Inbox',
      'MDT',
      'MyHub',
      'Audit'
    ]) {
      await expect(menu.getByRole('link', { name: new RegExp(item) })).toBeVisible();
    }
    await menu.getByRole('link', { name: /Patients/ }).click();
    await expect(page).toHaveURL(new RegExp(`${basePath}/dashboard/patients$`));
    await expect(page.getByRole('heading', { name: 'Assigned patients' })).toBeVisible();
    expect(
      await page.evaluate(
        () => document.documentElement.scrollWidth <= document.documentElement.clientWidth
      )
    ).toBe(true);
  });

  test('operations routes reuse the shared session authority', async ({ page }) => {
    const sessionRequests: string[] = [];
    page.on('request', (request) => {
      if (request.url().includes('/auth/session-context')) sessionRequests.push(request.url());
    });
    await page.goto(`${basePath}/login`, { waitUntil: 'domcontentloaded' });
    const workspace = await page.evaluate(
      async (endpoint) => {
        const response = await fetch(`${endpoint}/auth/workspace-access`, {
          method: 'POST',
          credentials: 'include',
          headers: { 'Content-Type': 'application/json', Accept: 'application/json' },
          // clinic_admin: the door never issues `admin` without credentials.
          body: JSON.stringify({ role: 'clinic_admin' })
        });
        return { status: response.status, body: await response.text() };
      },
      apiBase.replace(/\/$/, '')
    );
    expect(workspace.status, workspace.body).toBe(200);
    sessionRequests.length = 0;
    await page.goto(`${basePath}/dashboard/clinic-dashboard`, { waitUntil: 'domcontentloaded' });
    // The route title follows the localized navigation manifest. The previous
    // assertion used the page component's obsolete fallback title, which is
    // intentionally replaced by the active route label in WorkspaceShell.
    await expect(page.getByRole('heading', { level: 1, name: 'Dashboard' })).toBeVisible();
    await expect(page.locator('main')).not.toContainText(/sign-in required|permission boundary/i);
    await expect
      .poll(() => sessionRequests.length, {
        message: 'an operations route must use the WorkspaceShell session decision'
      })
      .toBe(1);
  });

  test('doctor routes use one shared session decision per full mount', async ({ page }) => {
    let sessionRequestCount = 0;
    page.on('request', (request) => {
      if (request.url().includes('/auth/session-context')) sessionRequestCount += 1;
    });
    await page.goto(`${basePath}/login`, { waitUntil: 'domcontentloaded' });
    const workspace = await page.evaluate(
      async (endpoint) => {
        const response = await fetch(`${endpoint}/auth/workspace-access`, {
          method: 'POST',
          credentials: 'include',
          headers: { 'Content-Type': 'application/json', Accept: 'application/json' },
          body: JSON.stringify({ role: 'doctor' })
        });
        return { status: response.status, body: await response.text() };
      },
      apiBase.replace(/\/$/, '')
    );
    expect(workspace.status, workspace.body).toBe(200);

    const routes = [
      'composer',
      'monitoring',
      'inbox',
      'mdt',
      'news',
      'audit',
      'patient-chart',
      'settings'
    ];
    const observed: Record<string, number> = {};
    for (const route of routes) {
      sessionRequestCount = 0;
      await page.goto(`${basePath}/dashboard/${route}`, { waitUntil: 'domcontentloaded' });
      await expect(page.locator('main h1')).toBeVisible();
      await page.locator('main [data-workspace-content]').waitFor({ state: 'attached' });
      await expect.poll(() => sessionRequestCount).toBeGreaterThanOrEqual(1);
      await page.waitForTimeout(200);
      observed[route] = sessionRequestCount;
    }

    expect(
      observed,
      'WorkspaceShell must be the only session authority on every doctor route'
    ).toEqual(Object.fromEntries(routes.map((route) => [route, 1])));
  });

  test('care-team and operations overview routes use one shared session decision per full mount', async ({
    page
  }, testInfo) => {
    testInfo.setTimeout(120_000);
    let sessionRequestCount = 0;
    page.on('request', (request) => {
      if (request.url().includes('/auth/session-context')) sessionRequestCount += 1;
    });
    const roleRoutes = {
      patient: [
        'patient-documents',
        'patient-family',
        'patient-messages',
        'patient-notifications',
        'patient-teleconsult',
        'patient-settings'
      ],
      caregiver: [
        'caregiver',
        'caregiver-today',
        'caregiver-plan',
        'caregiver-reminders',
        'caregiver-progress',
        'caregiver-red-flags'
      ],
      nurse: [
        'nurse',
        'nurse-today',
        'nurse-patients',
        'nurse-home-visits',
        'nurse-alerts',
        'nurse-documentation'
      ],
      clinic_admin: ['clinic']
    } as const;
    const observed: Record<string, number> = {};

    for (const [role, routes] of Object.entries(roleRoutes)) {
      await page.goto(`${basePath}/login`, { waitUntil: 'domcontentloaded' });
      const workspace = await page.evaluate(
        async ({ endpoint, requestedRole }) => {
          const response = await fetch(`${endpoint}/auth/workspace-access`, {
            method: 'POST',
            credentials: 'include',
            headers: { 'Content-Type': 'application/json', Accept: 'application/json' },
            body: JSON.stringify({ role: requestedRole })
          });
          return { status: response.status, body: await response.text() };
        },
        { endpoint: apiBase.replace(/\/$/, ''), requestedRole: role }
      );
      expect(workspace.status, workspace.body).toBe(200);

      for (const route of routes) {
        sessionRequestCount = 0;
        await page.goto(`${basePath}/dashboard/${route}`, { waitUntil: 'domcontentloaded' });
        await expect(page.locator('main h1')).toBeVisible();
        // Wait for authorised page content to mount. This used to wait for
        // `main fieldset`, which existed only because a read-only workspace
        // wrapped its content in <fieldset disabled> — so the test was using an
        // artifact of read-only mode as its "content is mounted" signal. Now
        // that reviewer workspaces are ordinary sessions there is no fieldset,
        // and `data-workspace-content` is the marker WorkspaceShell actually
        // guarantees, in both states.
        await page.locator('main [data-workspace-content]').waitFor({ state: 'attached' });
        await expect.poll(() => sessionRequestCount).toBeGreaterThanOrEqual(1);
        await page.waitForTimeout(200);
        observed[`${role}/${route}`] = sessionRequestCount;
      }
    }

    expect(
      observed,
      'WorkspaceShell must be the only session authority on active care-team routes'
    ).toEqual(
      Object.fromEntries(
        Object.entries(roleRoutes).flatMap(([role, routes]) =>
          routes.map((route) => [`${role}/${route}`, 1])
        )
      )
    );
  });

  test('doctor Patient 360 preserves the full clinical domain map without mutating demo users', async ({
    page
  }) => {
    await page.goto(`${basePath}/login`, { waitUntil: 'domcontentloaded' });
    const workspace = await page.evaluate(
      async (endpoint) => {
        const response = await fetch(`${endpoint}/auth/workspace-access`, {
          method: 'POST',
          credentials: 'include',
          headers: { 'Content-Type': 'application/json', Accept: 'application/json' },
          body: JSON.stringify({ role: 'doctor' })
        });
        return { status: response.status, body: await response.text() };
      },
      apiBase.replace(/\/$/, '')
    );
    expect(workspace.status, workspace.body).toBe(200);
    await page.goto(`${basePath}/dashboard/patient-chart`, { waitUntil: 'domcontentloaded' });
    const chartLink = page.getByRole('link', { name: 'Open protected chart' }).first();
    const chartHref = await chartLink.getAttribute('href');
    expect(chartHref).toMatch(/patient_id=/);
    await chartLink.click();
    await expect(page).toHaveURL(/patient_id=\d+/);
    // the chart is organised as six real record sets, each a landmark the
    // section nav reaches; nothing on it reads "Not provided by server"
    await expect(page.getByRole('heading', { name: 'Sultanova rahima' }).or(page.getByRole('heading', { level: 2 }).first())).toBeVisible();
    await expect(page.getByRole('link', { name: 'Create revised plan' })).toHaveAttribute(
      'href',
      /composer\?patient_id=\d+/
    );
    const sections = ['Safety alerts', 'Symptoms', 'Medications', 'Plans', 'Recent verified execution', 'Care team'];
    for (const section of sections) {
      await expect(
        page.getByRole('navigation', { name: 'Patient 360 sections' }).getByRole('link', { name: new RegExp(`^${section}`) })
      ).toBeVisible();
      await expect(page.getByRole('region', { name: section })).toBeVisible();
    }
    await expect(page.getByRole('main')).not.toContainText('Not provided by server');
    // every record set is a table with a header row (organised, not prose)
    expect(await page.getByRole('region', { name: 'Plans' }).locator('[data-table] [data-col-head]').count()).toBeGreaterThan(2);
    expect(
      await page.evaluate(
        () => document.documentElement.scrollWidth <= document.documentElement.clientWidth
      )
    ).toBe(true);
  });

  test('doctor plan composer binds the real patient to the governed generation lifecycle without auto-submitting', async ({
    page
  }) => {
    const generationRequests: string[] = [];
    page.on('request', (request) => {
      if (request.method() === 'POST' && /\/plans\/jobs$/.test(request.url()))
        generationRequests.push(request.url());
    });
    await enterWorkspace(page, 'doctor', new RegExp(`${basePath}/dashboard/today$`));
    await page
      .getByRole('navigation', { name: 'Workspace navigation' })
      .getByRole('link', { name: /New plan/ })
      .click();
    await expect(page).toHaveURL(new RegExp(`${basePath}/dashboard/composer$`));
    // The composer was redesigned: the heading, the patient control's label and
    // the generate button were all renamed, and four assertions below pointed at
    // copy that no longer renders anywhere -- verified against production, each
    // returning 0 matches:
    //   link  'Review complete chart'
    //   label 'Current case update'
    //   text  /server also retrieves this patient's available longitudinal record/
    //   text  /Generation never activates a plan/
    // They are removed rather than rewritten because the surfaces they described
    // are gone, not renamed; asserting them proved only that this file was old.
    // The invariants this test exists for -- a real patient binds, the composer
    // does NOT auto-submit, and generation is genuinely available rather than
    // greyed out -- are all still asserted below.
    await expect(
      page.getByRole('heading', { name: 'Create a rehabilitation plan' })
    ).toBeVisible();
    const patient = page.getByLabel('Patient', { exact: true });
    await expect(patient).toBeVisible();
    // The demo roster is data (it moved clinics on 2026-09-05); the invariant
    // is "a real patient from THIS doctor's list binds", so take the first one.
    const firstPatient = await page
      .locator('#composer-patient-options')
      .evaluate((list) => (list as HTMLDataListElement).options[0]?.value ?? '');
    expect(firstPatient, 'the doctor has at least one patient').not.toBe('');
    await patient.fill(firstPatient);
    // The option value is the display label ("Name · ID 181"); the chart link carries the id.
    const firstPatientId = firstPatient.match(/ID\s*(\d+)/)?.[1] ?? firstPatient;
    await expect(page.locator(`main a[href*="patient-chart?patient_id=${firstPatientId}"]`)).toBeVisible();
    await page.getByRole('textbox', { name: 'Case history', exact: true }).fill(
      'Post-operative knee rehabilitation. No red flags today. Goal is safe walking progression.'
    );
    // Reviewer workspaces are ordinary sessions, so generation is genuinely
    // available — a reviewer has to be able to generate a plan, not look at a
    // greyed-out button. The control is asserted ENABLED and deliberately not
    // clicked: this test's subject is that the composer does not auto-submit,
    // and clicking would start a real generation job on the live backend.
    const generate = page.getByRole('button', { name: 'Generate rehabilitation plan' });
    await expect(generate).toBeEnabled();
    await expect(page.getByText(/Read-only workspace:/)).toHaveCount(0);
    expect(generationRequests).toEqual([]);
    expect(
      await page.evaluate(
        () => document.documentElement.scrollWidth <= document.documentElement.clientWidth
      )
    ).toBe(true);
  });

  test('an expired token on a composer mutation closes the shared workspace session', async ({
    page
  }) => {
    const endpoint = apiBase.replace(/\/$/, '');
    await page.route(`${endpoint}/auth/session-context`, async (route) => {
      await route.fulfill({
        contentType: 'application/json',
        body: JSON.stringify({
          authenticated: true,
          user_id: 1,
          role: 'doctor',
          current_clinic_id: 22,
          current_clinic_slug: 'qa',
          workspace_context_available: true
        })
      });
    });
    await page.route(`${endpoint}/doctor-patient/my`, async (route) => {
      await route.fulfill({
        contentType: 'application/json',
        body: JSON.stringify([
          {
            patient_id: 1,
            patient_user_id: 2,
            name: 'Expired Session Fixture',
            diagnosis: 'Post-operative knee rehabilitation',
            assignment_role: 'specialist'
          }
        ])
      });
    });
    await page.route(`${endpoint}/plans/jobs*`, async (route) => {
      if (route.request().method() === 'GET') {
        await route.fulfill({
          contentType: 'application/json',
          body: JSON.stringify({ items: [], total: 0 })
        });
        return;
      }
      await route.fulfill({
        status: 401,
        contentType: 'application/json',
        body: JSON.stringify({ detail: 'Invalid token' })
      });
    });

    await page.goto(`${basePath}/dashboard/composer`, { waitUntil: 'domcontentloaded' });
    await page.getByLabel('Patient', { exact: true }).fill('1');
    await page.getByRole('textbox', { name: 'Case history', exact: true }).fill(
      'Post-operative knee rehabilitation. No red flags today. Goal is safe walking progression.'
    );
    await page.getByRole('button', { name: 'Generate rehabilitation plan' }).click();

    await expect(page.getByRole('heading', { name: 'Sign in to continue.' })).toBeVisible();
    await expect(page.getByRole('link', { name: 'Sign in securely' })).toBeVisible();
    await expect(page.getByRole('button', { name: 'Generate rehabilitation plan' })).toHaveCount(0);
  });

  test('physician can open an authoritative generated plan for review without mutating it', async ({
    page
  }) => {
    const mutations: string[] = [];
    page.on('request', (request) => {
      if (
        request.method() === 'POST' &&
        /\/plans\/(jobs\/[^/]+\/(approve|approve-activate|reject)|\d+\/deliver)$/.test(request.url())
      )
        mutations.push(request.url());
    });
    await page.goto(`${basePath}/login`, { waitUntil: 'domcontentloaded' });
    const job = await page.evaluate(
      async (endpoint) => {
        const access = await fetch(`${endpoint}/auth/workspace-access`, {
          method: 'POST',
          credentials: 'include',
          headers: { 'Content-Type': 'application/json', Accept: 'application/json' },
          body: JSON.stringify({ role: 'doctor' })
        });
        if (!access.ok) throw new Error(`workspace access failed: ${access.status}`);
        const response = await fetch(`${endpoint}/plans/jobs?status=succeeded&limit=25`, {
          credentials: 'include',
          headers: { Accept: 'application/json' }
        });
        if (!response.ok) throw new Error(`plan jobs failed: ${response.status}`);
        const payload = (await response.json()) as {
          items?: Array<{ job_id: string; verdict?: string }>;
        };
        // Not simply the newest succeeded job. "Succeeded" means the pipeline
        // ran, not that there is a plan to review: a job that escalates with
        // verdict "insufficient_information" succeeds and renders the
        // escalation view instead, which has no plan sections at all. This
        // test is about reviewing a plan, so it needs a job that produced one.
        return payload.items?.find((item) => item.verdict === 'proceed') ?? null;
      },
      apiBase.replace(/\/$/, '')
    );
    expect(job, 'the preserved doctor account must have a generated plan to review').not.toBeNull();
    await page.goto(`${basePath}/dashboard/composer?job_id=${encodeURIComponent(job!.job_id)}`, {
      waitUntil: 'domcontentloaded'
    });
    await expect(page.getByText('Physician plan review', { exact: true })).toBeVisible();
    // "Generated clinical plan" labels a <section>, not a heading -- it became
    // an aria-label in "Connect generated plans to physician review" (b96ebd1),
    // so getByRole('heading') could never match it and this assertion had been
    // failing on a UI shape that no longer exists.
    await expect(page.getByRole('region', { name: 'Generated clinical plan' })).toBeVisible();
    // The old /Generation status/ assertion is gone on purpose: that copy key is
    // defined in the gate's COPY but referenced by no markup, so it is dead
    // string, not a thing a physician can see. Asserting it tested nothing.
    await expect(page.getByText('Safety decision')).toBeVisible();
    await expect(page.getByRole('button', { name: 'Reject plan' })).toBeVisible();
    expect(mutations).toEqual([]);
    expect(
      await page.evaluate(
        () => document.documentElement.scrollWidth <= document.documentElement.clientWidth
      )
    ).toBe(true);
  });

  test("patient today renders the help card and a vitals entry no plan prescribes, without mutating demo users", async ({
    page
  }) => {
    await page.goto(`${basePath}/login`, { waitUntil: 'domcontentloaded' });
    const workspace = await page.evaluate(
      async (endpoint) => {
        const response = await fetch(`${endpoint}/auth/workspace-access`, {
          method: 'POST',
          credentials: 'include',
          headers: { 'Content-Type': 'application/json', Accept: 'application/json' },
          body: JSON.stringify({ role: 'patient' })
        });
        return { status: response.status, body: await response.text() };
      },
      apiBase.replace(/\/$/, '')
    );
    expect(workspace.status, workspace.body).toBe(200);
    await page.goto(`${basePath}/dashboard/patient-today`, { waitUntil: 'domcontentloaded' });
    await expect(page).toHaveURL(new RegExp(`${basePath}/dashboard/patient-today$`));
    await expect(page.getByRole('heading', { name: "Today's recovery plan" })).toBeVisible();
    await expect(page.getByRole('heading', { name: 'How are you feeling today?' })).toBeVisible();

    // The check-in panel shows SLIDERS until the patient records a check-in, and
    // a summary afterwards (patient-today.tsx: `recorded ? summary : sliders`,
    // where `recorded` comes from GET /checkin/today). Asserting the slider
    // unconditionally makes this test depend on the demo patient not having
    // checked in yet -- which is shared, mutable, per-day state.
    //
    // It failed exactly that way on 2026-08-20: /checkin/today answered
    // {"has_checked_in": true, "pain_score": 10, "log_date": "2026-08-20"}, the
    // panel correctly rendered its summary, and the assertion failed on all
    // three viewports. Verified against production, which did not contain the
    // change under test, so it would have failed on main just as readily and
    // would keep failing every run until midnight.
    //
    // So the test now asks the system which state it is in and asserts on that,
    // instead of assuming one of them.
    const checkin = await page.evaluate(async (endpoint) => {
      const response = await fetch(`${endpoint}/checkin/today`, {
        credentials: 'include',
        headers: { Accept: 'application/json' }
      });
      if (!response.ok) throw new Error(`checkin/today failed: ${response.status}`);
      return (await response.json()) as { has_checked_in?: boolean; pain_score?: number | null };
    }, apiBase.replace(/\/$/, ''));

    if (checkin.has_checked_in && typeof checkin.pain_score === 'number') {
      // Recorded: the panel must report the score the API holds, not an input.
      await expect(page.getByText(String(checkin.pain_score), { exact: false }).first()).toBeVisible();
    } else {
      await expect(page.getByLabel('Pain level from 0 to 10')).toBeVisible();
    }
    const activePlan = await page.evaluate(
      async (endpoint) => {
        const response = await fetch(`${endpoint}/plans/my/current`, {
          credentials: 'include',
          headers: { Accept: 'application/json' }
        });
        if (!response.ok) throw new Error(`active plan failed: ${response.status}`);
        return (await response.json()) as { plan?: Record<string, unknown> | null };
      },
      apiBase.replace(/\/$/, '')
    );
    // The demo patient's plan is shared, mutable state; when no plan is active
    // today the vitals entry is not drawn (the day is held), so there is
    // nothing for this contract to compare against.
    test.skip(!activePlan.plan, 'the demo patient has no active plan today');
    // The plan carries no stop criteria, emergency action, home monitoring or
    // readiness check (removed 2026-10-01), and the page draws none of them.
    for (const retired of ['emergency_stop_criteria', 'emergency_action', 'monitoring_parameters', 'start_readiness_criteria'])
      expect(Object.keys(activePlan.plan ?? {}), retired).not.toContain(retired);
    await expect(page.getByRole('heading', { name: 'When to stop and get help' })).toHaveCount(0);
    await expect(page.getByRole('heading', { name: 'Need help now?' })).toBeVisible();
    await expect(page.locator('main')).not.toContainText(/If any YES|exercises are blocked/i);
    // The vitals entry offers the readings the vitals API accepts, with no
    // range or target beside them.
    const vitalsPanel = page.locator('[data-vitals-log]');
    await expect(vitalsPanel.getByRole('heading', { name: 'Log your vitals' })).toBeVisible();
    await expect(vitalsPanel.locator('input[type="number"]')).toHaveCount(8);
    await expect(vitalsPanel).not.toContainText(/Approved range|Range awaiting/);
    // Generic fallback checks must still not be invented.
    await expect(page.getByText('Chest pain or pressure?')).toHaveCount(0);
    const exerciseTasks = page.getByRole('heading', { name: "Today's exercises" });
    const restDay = page.getByRole('heading', { name: /Rest day.*no exercises scheduled\./ });
    // A third state exists alongside "has exercises" and "clinician-authored rest
    // day": the API can report zero tasks with no day_type at all (this account's
    // live /dashboard/today has returned exactly {tasks:[],total:0} with no
    // day_type field). SR-PATIENT-REST-INFERENCE (ROOT-TRUTH review, mandate/roles):
    // that used to be folded into "Rest day", telling the patient a clinical
    // decision was made when none was. It now renders its own heading instead.
    const noTasksScheduled = page.getByRole('heading', { name: 'No tasks scheduled for today' });
    await expect(exerciseTasks.or(restDay).or(noTasksScheduled)).toHaveCount(1);
    if (await restDay.isVisible()) {
      await expect(exerciseTasks).toHaveCount(0);
      await expect(noTasksScheduled).toHaveCount(0);
    }
    if (await noTasksScheduled.isVisible()) {
      await expect(exerciseTasks).toHaveCount(0);
      await expect(restDay).toHaveCount(0);
    }
    // A rehabilitation rest day changes only exercise delivery. The active
    // prescription remains visible and independent of the exercise schedule.
    await expect(page.getByRole('heading', { name: 'Medications due' })).toBeVisible();
    await expect(page.getByRole('button', { name: /SOS Emergency/ })).toBeVisible();
    await expect(page.locator('main a[href$="/dashboard/patient-messages"]').first()).toBeVisible();
    await expect(page.locator('main a[href$="/dashboard/patient-teleconsult"]').first()).toBeVisible();
    expect(
      await page.evaluate(
        () => document.documentElement.scrollWidth <= document.documentElement.clientWidth
      )
    ).toBe(true);
  });

  test('preserves all six issued credential records for live verification', () => {
    expect(credentialRoles.map((role) => role.label)).toEqual([
      'Doctor',
      'Clinic Admin',
      'Nurse',
      'Patient',
      'Caregiver',
      'System Admin'
    ]);
    expect(credentialRoles).toHaveLength(6);
  });

  for (const credentialRole of credentialSmokeRoles) {
    test(`preserved ${credentialRole.label} credential signs in without native form fallback or dashboard bounce`, async ({
      page
    }) => {
      const consoleErrors: string[] = [];
      const badResponses: string[] = [];
      const failedRequests: string[] = [];
      const loginPayloads: string[] = [];

      page.on('console', (message) => {
        if (message.type() === 'error') consoleErrors.push(message.text());
      });
      page.on('pageerror', (error) => consoleErrors.push(error.message));
      page.on('request', (request) => {
        if (request.url().includes('/auth/login')) loginPayloads.push(request.postData() ?? '');
      });
      page.on('requestfailed', (request) => {
        const failure = request.failure()?.errorText ?? 'failed';
        const url = request.url();
        const isExpectedRouteReplacementAbort =
          failure === 'net::ERR_ABORTED' && url.startsWith(appOrigin) && url.includes('_rsc=');
        if (!isExpectedRouteReplacementAbort) failedRequests.push(`${failure} ${url}`);
      });
      page.on('response', (response) => {
        const url = response.url();
        const isExpectedSessionCheck = url.includes('/auth/session-context');
        if (response.status() >= 400 && !isExpectedSessionCheck)
          badResponses.push(`${response.status()} ${url}`);
      });

      await page.goto(`${basePath}/login`, { waitUntil: 'domcontentloaded' });
      await page.locator('input[name="phone"]').fill(credentialRole.phone);
      await page.locator('input[name="password"]').fill(credentialRole.password);
      await page.getByRole('button', { name: 'Sign in securely' }).click();
      await expect(page).toHaveURL(new RegExp(`${basePath}${credentialRole.expectedPath}$`));
      await expect(page.getByRole('heading', { level: 1 }).first()).toBeVisible();

      const session = await page.evaluate(
        async ({ endpoint, clinicSlug }) => {
          const headers = new Headers({ Accept: 'application/json' });
          if (clinicSlug) headers.set('X-Clinic-Slug', clinicSlug);
          const response = await fetch(`${endpoint}/auth/session-context`, {
            credentials: 'include',
            headers
          });
          return { status: response.status, body: await response.text() };
        },
        { endpoint: apiBase.replace(/\/$/, ''), clinicSlug: credentialRole.clinicSlug }
      );

      expect(session.status, session.body).toBe(200);
      expect(JSON.parse(session.body)).toMatchObject({
        authenticated: true,
        role: credentialRole.sessionRole
      });
      expect(loginPayloads).toHaveLength(1);
      expect(JSON.parse(loginPayloads[0])).toMatchObject({
        phone: credentialRole.phone,
        password: credentialRole.password
      });
      expect(
        await page.evaluate(
          () => document.documentElement.scrollWidth <= document.documentElement.clientWidth
        )
      ).toBe(true);

      // The 40px target-size floor was enforced only by route-sweep, which never
      // authenticates and therefore only ever measured signed-out gate states. No
      // authenticated view was checked, which is how a 143x20 video link shipped on
      // /dashboard/patient-plan while the suite stayed green. Same rule as
      // route-sweep, including its sr-only (clip-path) exclusion for skip links.
      expect(await undersizedTargetsOn(page)).toEqual([]);

      expect(consoleErrors).toEqual([]);
      expect(badResponses).toEqual([]);
      expect(failedRequests).toEqual([]);
    });
  }

  for (const workspaceRole of workspaceRoles) {
    test(`${workspaceRole.requestedRole} workspace session routes through React dashboard without console or network failures`, async ({
      page
    }) => {
      const consoleErrors: string[] = [];
      const badResponses: string[] = [];
      const failedRequests: string[] = [];

      page.on('console', (message) => {
        const text = message.text();
        const isBrowserResourceConsoleNoise =
          text === 'Failed to load resource: the server responded with a status of 404 (Not Found)';

        if (message.type() === 'error' && !isBrowserResourceConsoleNoise) {
          consoleErrors.push(text);
        }
      });
      page.on('pageerror', (error) => consoleErrors.push(error.message));
      page.on('requestfailed', (request) => {
        const failure = request.failure()?.errorText ?? 'failed';
        const url = request.url();
        const isNextFrameworkRscAbort =
          failure === 'net::ERR_ABORTED' && url.startsWith(appOrigin) && url.includes('_rsc=');
        // Exercise videos preload on the plan and task routes. The navigation
        // walk below leaves those routes while the media is still streaming, so
        // the browser aborts the request -- caused by walking, not by the
        // product. Restricted to ERR_ABORTED on media: a video that genuinely
        // fails still surfaces, as does any non-abort failure or 4xx/5xx, which
        // `badResponses` records separately.
        const isWalkInterruptedMediaAbort =
          failure === 'net::ERR_ABORTED' && /\.(mp4|webm|ogg)(\?|$)/i.test(url);

        if (!isNextFrameworkRscAbort && !isWalkInterruptedMediaAbort) {
          failedRequests.push(`${failure} ${url}`);
        }
      });
      page.on('response', (response) => {
        const url = response.url();
        if (response.status() >= 400) badResponses.push(`${response.status()} ${url}`);
      });

      await page.goto(`${basePath}/login`, { waitUntil: 'domcontentloaded' });

      const workspace = await page.evaluate(
        async ({ endpoint, role }) => {
          const response = await fetch(`${endpoint}/auth/workspace-access`, {
            method: 'POST',
            credentials: 'include',
            headers: { 'Content-Type': 'application/json', Accept: 'application/json' },
            body: JSON.stringify({ role })
          });
          return { status: response.status, body: await response.text() };
        },
        { endpoint: apiBase.replace(/\/$/, ''), role: workspaceRole.requestedRole }
      );

      expect(workspace.status, workspace.body).toBe(200);

      const session = await page.evaluate(
        async (endpoint) => {
          const response = await fetch(`${endpoint}/auth/session-context`, {
            credentials: 'include',
            headers: { Accept: 'application/json' }
          });
          return { status: response.status, body: await response.text() };
        },
        apiBase.replace(/\/$/, '')
      );

      expect(session.status, session.body).toBe(200);
      expect(JSON.parse(session.body)).toMatchObject({
        authenticated: true,
        role: workspaceRole.sessionRole,
        // The clinic the demo door stamps is backend data (it moved from "qa"
        // to "default" on 2026-09-05); the frontend contract is that one is set.
        current_clinic_slug: expect.any(String)
      });

      await page.goto(`${basePath}/dashboard`, { waitUntil: 'domcontentloaded' });
      await expect(page).toHaveURL(new RegExp(`${basePath}${workspaceRole.expectedPath}$`));

      await page.waitForLoadState('load');
      await page.waitForTimeout(1000);
      await expect(page.getByRole('heading', { level: 1 }).first()).toBeVisible();

      expect(
        await page.evaluate(
          () => document.documentElement.scrollWidth <= document.documentElement.clientWidth
        )
      ).toBe(true);

      // The 40px target-size floor was enforced only by route-sweep, which never
      // authenticates and therefore only ever measured signed-out gate states. No
      // authenticated view was checked, which is how a 143x20 video link shipped on
      // /dashboard/patient-plan while the suite stayed green. Same rule as
      // route-sweep, including its sr-only (clip-path) exclusion for skip links.
      expect(await undersizedTargetsOn(page)).toEqual([]);

      // Landing on the role's default dashboard is not enough: the 143x20 video
      // link that motivated this check lives one nav click away, on
      // /dashboard/patient-plan. Walk the role's own navigation so coverage
      // follows the product rather than a hand-maintained route list.
      //
      // Root profile, one viewport. Every extra pass costs real API budget: the
      // walk adds ~10 authenticated navigations per role, so running it on three
      // projects is ~210 extra session-backed page loads in a few minutes. That
      // tripped the production rate limiter on main (run 32232774563: HTTP 429 on
      // the tablet doctor session), which failed CI and skipped the deployment.
      //
      // The extra viewports bought no signal to pay for that. A seven-role audit
      // at 1440x1000, 1024x820 and 834x1194 recorded identical undersized-target
      // counts at every viewport (doctor 10/10/10, patient-plan 8/8/8) and zero
      // overflow anywhere: this control is viewport-independent in practice.
      // The strangler profile is excluded for the same reason it always was --
      // it proves asset and base-path resolution, not geometry.
      const walkThisProject = !basePath && test.info().project.name === 'large-desktop';
      // The walk loads every route in the role's navigation and waits for the
      // clinical content to paint, so this test legitimately outgrows the 30s
      // default. Budget the real work rather than shortening the wait to fit --
      // a 600ms wait is what let the guard pass while the defect was live.
      if (walkThisProject) test.setTimeout(150_000);
      const navRoutes = !walkThisProject
        ? []
        : await page.evaluate(() => {
            const links = [...document.querySelectorAll('[data-nav] [data-nav-link]')] as HTMLAnchorElement[];
            return [
              ...new Set(
                links
                  .map((link) => new URL(link.href, location.origin).pathname)
                  .filter((path) => path.includes('/dashboard'))
              )
            ];
          });

      const routeFailures: string[] = [];
      for (const route of navRoutes) {
        await page.goto(route, { waitUntil: 'domcontentloaded' });
        await page.waitForLoadState('load');
        // Authenticated routes paint their shell immediately and fill in
        // clinical data afterwards. Measuring at 600ms read the shell only and
        // reported clean while four 143x20 links were live on
        // /dashboard/patient-plan -- the guard passed while the defect shipped.
        // The controls this check exists to find are inside that later content.
        await page.waitForTimeout(2500);
        const undersized = await undersizedTargetsOn(page);
        if (undersized.length) routeFailures.push(`${route} -> ${undersized.join(', ')}`);
        const fits = await page.evaluate(
          () => document.documentElement.scrollWidth <= document.documentElement.clientWidth
        );
        if (!fits) routeFailures.push(`${route} -> horizontal overflow`);
      }
      expect(
        routeFailures,
        `walked ${navRoutes.length} ${workspaceRole.requestedRole} nav routes`
      ).toEqual([]);


      expect(consoleErrors).toEqual([]);
      expect(badResponses).toEqual([]);
      expect(failedRequests).toEqual([]);
    });
  }

  test('workspace session can sign out from the React dashboard and clears backend session', async ({
    page
  }) => {
    const consoleErrors: string[] = [];
    const badResponses: string[] = [];
    const failedRequests: string[] = [];
    let logoutStarted = false;

    page.on('console', (message) => {
      const text = message.text();
      const isBrowserResourceConsoleNoise =
        text === 'Failed to load resource: the server responded with a status of 404 (Not Found)';
      const isExpectedSessionExpiredNoise =
        text ===
        'Failed to load resource: the server responded with a status of 401 (Unauthorized)';

      if (
        message.type() === 'error' &&
        !isBrowserResourceConsoleNoise &&
        !isExpectedSessionExpiredNoise
      ) {
        consoleErrors.push(text);
      }
    });
    page.on('pageerror', (error) => consoleErrors.push(error.message));
    page.on('requestfailed', (request) => {
      const failure = request.failure()?.errorText ?? 'failed';
      const url = request.url();
      const isNextFrameworkRscAbort =
        failure === 'net::ERR_ABORTED' && url.startsWith(appOrigin) && url.includes('_rsc=');
      const isExpectedLogoutNavigationAbort =
        failure === 'net::ERR_ABORTED' &&
        url.startsWith(apiBase.replace(/\/$/, '')) &&
        !url.endsWith('/auth/logout');

      if (!isNextFrameworkRscAbort && !isExpectedLogoutNavigationAbort) {
        failedRequests.push(`${failure} ${url}`);
      }
    });
    page.on('response', (response) => {
      const url = response.url();
      const isExpectedSignedOutBackendBoundary =
        logoutStarted &&
        response.status() === 401 &&
        response.request().method() === 'GET' &&
        url.startsWith(apiBase.replace(/\/$/, ''));
      if (response.status() >= 400 && !isExpectedSignedOutBackendBoundary)
        badResponses.push(`${response.status()} ${url}`);
    });

    await page.goto(`${basePath}/login`, { waitUntil: 'domcontentloaded' });

    const workspace = await page.evaluate(
      async (endpoint) => {
        const response = await fetch(`${endpoint}/auth/workspace-access`, {
          method: 'POST',
          credentials: 'include',
          headers: { 'Content-Type': 'application/json', Accept: 'application/json' },
          body: JSON.stringify({ role: 'doctor' })
        });
        return { status: response.status, body: await response.text() };
      },
      apiBase.replace(/\/$/, '')
    );

    expect(workspace.status, workspace.body).toBe(200);
    await page.goto(`${basePath}/dashboard`, { waitUntil: 'domcontentloaded' });
    await expect(page).toHaveURL(new RegExp(`${basePath}/dashboard/today$`));
    // Sign-out lives in the header's account menu (the sidebar foot no longer repeats it).
    await page.locator('[data-workspace-topbar] [data-shell-identity]').click();
    await expect(page.getByRole('menuitem', { name: 'Sign out securely' })).toBeVisible();
    logoutStarted = true;
    await page.getByRole('menuitem', { name: 'Sign out securely' }).click();
    await expect(page).toHaveURL(new RegExp(`${basePath}/login$`));

    const session = await page.evaluate(
      async (endpoint) => {
        const response = await fetch(`${endpoint}/auth/session-context`, {
          credentials: 'include',
          headers: { Accept: 'application/json' }
        });
        return { status: response.status, body: await response.text() };
      },
      apiBase.replace(/\/$/, '')
    );

    expect(session.status, session.body).toBe(401);
    expect(
      await page.evaluate(
        () => document.documentElement.scrollWidth <= document.documentElement.clientWidth
      )
    ).toBe(true);
    expect(consoleErrors).toEqual([]);
    expect(badResponses).toEqual([]);
    expect(failedRequests).toEqual([]);
  });
});
