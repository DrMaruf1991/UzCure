/* Session and authorization matrix (FINAL SEC-001, SEC-002, SEC-003, SEC-007, FLOW-015, TEST-005, TEST-007; F05, F06).
 *
 * DATA / SESSION MODE, per group:
 *   A. signed out            — no session; unmocked network.
 *   B. wrong role (UI)       — password sessions of seeded synthetic accounts, opened on another role's pages; unmocked; read-only.
 *   C. wrong role (API)      — the same sessions calling other roles' private read endpoints directly; unmocked; read-only.
 *   D. wrong tenant          — a real session whose clinic scope names a REAL clinic it has no membership in; unmocked; read-only.
 *   E. revoked session       — a real session revoked server-side from a second sign-in of the same account; unmocked.
 *                               Writes: one session revocation for the synthetic account (auth state only, no clinical data).
 *   F. role-name contract    — BOUNDARY-MOCKED /auth/session-context and /auth/login bodies carrying role names the
 *                               backend's audited writers never store (admin.py:180/337, schemas/auth.py:98 are Literal-typed;
 *                               local users.role holds only canonical values). Proves the frontend contract, not live exposure.
 *
 * "No flash": a MutationObserver installed before any page script reports, through a
 * console marker that survives a full-document navigation, whether authorised
 * workspace content or a workspace menu was EVER attached during the visit — not
 * only whether it is absent at the end.
 *
 * Nothing in this file may pass vacuously (external review 2026-09-18):
 *   - a missing credential FAILS the prerequisite test, it does not merely skip cases;
 *   - no test carries an expected-failure marker, so an authorization failure always fails the run;
 *   - every group that claims "no foreign request" checks request INITIATION and full URLs
 *     (origin, path and query), and settles in-flight requests before it looks;
 *   - every group that claims a denial first establishes, positively, that the thing denied exists
 *     and is readable by the session that owns it.
 *
 * Credentials: UZCURE_TEST_<ROLE>_PHONE / _PASSWORD. A run that cannot supply all
 * of them must declare the shortfall in UZCURE_MATRIX_PARTIAL (comma-separated role
 * keys); the declaration is checked against the roles actually missing.
 */
import { expect, test, type APIRequestContext, type Browser, type BrowserContext, type Page } from '@playwright/test';

import en from '../src/locales/en.json';
import ru from '../src/locales/ru.json';
import { routeManifest } from '../src/lib/route-manifest';
import { declaredShortfall } from './support/declared-selection';
import { requireApiBase } from './support/production-barrier';
import { ROLE_KEYS, WORKSPACE_MENUS, credentialsFor, menuHrefs, rolesWithoutCredentials, type RoleKey } from './support/workspace-menu';

const EN = en as Record<string, string>;
const creds = credentialsFor;

/* One API base source for every spec: the production network barrier (no default, production refused). */
function apiBase(): string {
  return requireApiBase();
}
const API_ORIGIN = new URL(apiBase()).origin;

/* ------------------------------------------------------- prerequisites -- */

const DECLARED_PARTIAL = declaredShortfall('UZCURE_MATRIX_PARTIAL');

test.describe('barrier prerequisites (a run without them is not a barrier)', () => {
  test('every role this suite needs has credentials, or the shortfall is declared', () => {
    const missing = rolesWithoutCredentials().sort();
    test.info().annotations.push({ type: 'credentials', description: missing.length ? `missing: ${missing.join(',')}` : 'all seven roles present' });
    expect(missing, `roles without UZCURE_TEST_<ROLE>_PHONE/_PASSWORD; declare them in UZCURE_MATRIX_PARTIAL to run a knowingly partial barrier`).toEqual(DECLARED_PARTIAL);
  });

  test('the API base is the build\'s own backend, never production', () => {
    expect(API_ORIGIN, 'API base origin').toMatch(/^http:\/\/(127\.0\.0\.1|localhost)(:\d+)?$/);
  });
});

/* ------------------------------------------------------------- recording -- */

type Trace = {
  /** Completed responses: "GET /api/auth/me 200" (pathname+search). */
  api: string[];
  /** Every API request AT INITIATION: "GET http://origin/api/path?query". */
  requested: string[];
  /** Requests recorded as started but never answered by the API. */
  pending: () => string[];
  failures: string[];
  console: string[];
  pageErrors: string[];
  /** Attached at any point in the visit, across full-document navigations. */
  seen: { content: boolean; menu: boolean };
  reset: () => void;
};

const INIT_DONE = new WeakSet<BrowserContext>();

/** Marker script: reports an attachment through the console, which survives a document swap. */
async function installSeenMarker(context: BrowserContext) {
  if (INIT_DONE.has(context)) return;
  INIT_DONE.add(context);
  await context.addInitScript(() => {
    /* Outstanding fetches of THIS document. Playwright's requestfinished /
       requestfailed events are not emitted for requests the browser abandons when a
       document is replaced, so in-flight state is counted where it is exact. */
    const counter = { n: 0 };
    (window as unknown as { __o6inflight: { n: number } }).__o6inflight = counter;
    const inner = window.fetch.bind(window);
    window.fetch = (...args: Parameters<typeof fetch>) => {
      counter.n += 1;
      return inner(...args).finally(() => { counter.n -= 1; });
    };
    const seen = { content: false, menu: false };
    (window as unknown as { __o6seen: typeof seen }).__o6seen = seen;
    const check = () => {
      if (!seen.content && document.querySelector('[data-workspace-content]')) { seen.content = true; console.debug('O6SEEN:content'); }
      if (!seen.menu && document.querySelector('[data-nav] [data-nav-link]')) { seen.menu = true; console.debug('O6SEEN:menu'); }
    };
    new MutationObserver(check).observe(document, { childList: true, subtree: true });
    check();
  });
}

async function observe(context: BrowserContext, page: Page): Promise<Trace> {
  await installSeenMarker(context);
  const open = new Map<string, number>();
  const trace: Trace = {
    api: [], requested: [], failures: [], console: [], pageErrors: [],
    seen: { content: false, menu: false },
    pending: () => [...open.keys()],
    reset: () => { trace.api.length = 0; trace.requested.length = 0; trace.failures.length = 0; trace.console.length = 0; trace.seen.content = false; trace.seen.menu = false; open.clear(); },
  };
  const isApi = (url: URL) => url.pathname.startsWith('/api/');
  const key = (request: { method(): string; url(): string }) => `${request.method()} ${request.url()}`;
  page.on('request', (request) => {
    const url = new URL(request.url());
    // A new main-frame document abandons whatever the previous one had started.
    if (request.isNavigationRequest() && request.frame() === page.mainFrame()) open.clear();
    if (!isApi(url)) return;
    trace.requested.push(`${request.method()} ${url.origin}${url.pathname}${url.search}`);
    open.set(key(request), (open.get(key(request)) ?? 0) + 1);
  });
  const close = (request: { method(): string; url(): string }) => {
    const k = key(request);
    const n = (open.get(k) ?? 0) - 1;
    if (n > 0) open.set(k, n); else open.delete(k);
  };
  page.on('requestfinished', (request) => { if (isApi(new URL(request.url()))) close(request); });
  page.on('requestfailed', (request) => {
    if (!isApi(new URL(request.url()))) return;
    close(request);
    trace.failures.push(`${request.failure()?.errorText ?? 'failed'} ${key(request)}`);
  });
  page.on('response', (response) => {
    const url = new URL(response.url());
    if (!isApi(url)) return;
    trace.api.push(`${response.request().method()} ${url.pathname}${url.search} ${response.status()}`);
    close(response.request());
  });
  page.on('console', (message) => {
    const text = message.text();
    if (text.startsWith('O6SEEN:content')) trace.seen.content = true;
    else if (text.startsWith('O6SEEN:menu')) trace.seen.menu = true;
    else if (message.type() === 'error') trace.console.push(text);
  });
  page.on('pageerror', (error) => trace.pageErrors.push(error.message));
  return trace;
}

/** No API request may still be in flight when a "no foreign request" claim is asserted. */
async function settleRequests(page: Page, trace: Trace, where: string) {
  await expect.poll(
    () => page.evaluate(() => (window as unknown as { __o6inflight?: { n: number } }).__o6inflight?.n ?? 0),
    { message: `${where}: fetches still in flight in the page (started: ${trace.requested.join(', ') || 'none'})`, timeout: 15_000 },
  ).toBe(0);
  // The console marker is asynchronous; give the in-page observer a turn to report.
  await page.evaluate(() => new Promise((resolve) => requestAnimationFrame(() => resolve(null))));
  const now = await page.evaluate(() => (window as unknown as { __o6seen?: { content: boolean; menu: boolean } }).__o6seen ?? { content: false, menu: false });
  trace.seen.content ||= now.content;
  trace.seen.menu ||= now.menu;
}

async function apiSignIn(request: APIRequestContext, role: RoleKey) {
  const c = creds(role)!;
  const response = await request.post(`${apiBase()}/auth/login`, { data: { phone: c.phone, password: c.password } });
  expect(response.status(), `${role}: password sign-in`).toBe(200);
  return (await response.json()) as { role: string; current_clinic_slug?: string; csrf_token?: string };
}

async function signedInContext(browser: Browser, role: RoleKey) {
  const context = await browser.newContext({ viewport: { width: 1366, height: 768 } });
  await apiSignIn(context.request, role);
  return context;
}

/* ------------------------------------------------------------ A. signed out -- */

const MANIFEST_ROUTES = [...new Set(Object.values(routeManifest).flat() as string[])].map((p) => `/dashboard/${p}`).sort();

/* Measured, and asserted exactly: a signed-out visit makes ONE session probe on every
 * route. /dashboard used to make two (SessionProvider and DashboardGate each fetched it);
 * DashboardGate now reads the shared SessionProvider, so that duplicate is gone. */
const SIGNED_OUT_PROBES = 1;

test.describe('A. signed out: no workspace, no menu, no clinical request', () => {
  for (const route of ['/dashboard', ...MANIFEST_ROUTES]) {
    test(`${route}`, async ({ browser }) => {
      test.info().annotations.push({ type: 'data-session-mode', description: 'signed out; unmocked' });
      const context = await browser.newContext({ viewport: { width: 1366, height: 768 } });
      const page = await context.newPage();
      const trace = await observe(context, page);
      await page.goto(route, { waitUntil: 'domcontentloaded' });
      await expect(page.getByRole('heading', { name: EN.sharedStateSignedOutTitle })).toBeVisible({ timeout: 30_000 });
      await expect.poll(() => trace.api.length, { timeout: 10_000 }).toBeGreaterThan(0);
      await settleRequests(page, trace, route);
      expect(trace.seen, 'authorised content or a workspace menu was attached at some point').toEqual({ content: false, menu: false });
      const probes = Array.from({ length: SIGNED_OUT_PROBES }, () => 'GET /api/auth/session-context 401');
      expect(trace.api, `the only API requests a signed-out visit makes (one session probe)`).toEqual(probes);
      expect(trace.requested, 'no API request of any kind beyond those probes, at any origin').toEqual(Array.from({ length: SIGNED_OUT_PROBES }, () => `GET ${API_ORIGIN}/api/auth/session-context`));
      expect(trace.failures, 'no failed API request').toEqual([]);
      expect(trace.console, 'console errors: exactly the browser lines for those 401s').toEqual(Array.from({ length: SIGNED_OUT_PROBES }, () => 'Failed to load resource: the server responded with a status of 401 (Unauthorized)'));
      expect(trace.pageErrors).toEqual([]);
      await context.close();
    });
  }
});

/* ------------------------------------------------------ B. wrong role, UI -- */

/** Requests a refused screen may make, as COMPLETE URLs at the trusted API origin:
 *  the session probe, the signed-in user's own name (86855b1f) and — for a doctor —
 *  their own specialty, which the sign-in specialty gate must know before it can send
 *  them anywhere (OPUS-1 99b4fce1). A query parameter would make it a request for
 *  somebody else's record, so the whole URL is compared, not the pathname
 *  (external review §5). */
const allowedRequests = (role: RoleKey) => [
  `GET ${API_ORIGIN}/api/auth/me`,
  `GET ${API_ORIGIN}/api/auth/session-context`,
  ...(role === 'doctor' ? [`GET ${API_ORIGIN}/api/eb-feed/profession`] : []),
];

test.describe('B. wrong role in the browser: refused, own menu only, no foreign data request', () => {
  for (const role of ROLE_KEYS) {
    test(`${role} opening every other workspace's landing page`, async ({ browser }) => {
      test.skip(!creds(role), `no credentials for ${role} (the prerequisite test fails for this run)`);
      test.setTimeout(240_000);
      test.info().annotations.push({ type: 'data-session-mode', description: `password session ${role}; unmocked; read-only` });
      const context = await signedInContext(browser, role);
      const pageErrors: string[] = [];
      for (const other of ROLE_KEYS.filter((r) => r !== role && WORKSPACE_MENUS[r].landing !== WORKSPACE_MENUS[role].landing)) {
        const route = WORKSPACE_MENUS[other].landing;
        const where = `${role} on ${route}`;
        /* A fresh page per visit: "was it EVER attached" is a property of the visit,
           and a page reused across routes would carry the previous route's answer. */
        const page = await context.newPage();
        const trace = await observe(context, page);
        await page.goto(route, { waitUntil: 'domcontentloaded' });
        await expect.soft(page.getByRole('heading', { name: EN.sharedStateForbiddenTitle }), `${where}: forbidden state`).toBeVisible({ timeout: 30_000 });
        await settleRequests(page, trace, where);
        expect.soft(trace.seen.content, `${where}: authorised content was never attached, in this document or a previous one`).toBe(false);
        const menu = await page.locator('[data-sidebar-rail] [data-nav-link]').evaluateAll((links) => links.map((a) => a.getAttribute('href')));
        expect.soft(menu, `${where}: the refused screen shows the signed-in role's own menu, complete and in order`).toEqual(menuHrefs(role));
        expect.soft([...new Set(trace.requested)].sort(), `${where}: no request for another workspace's data is even started`).toEqual(allowedRequests(role));
        const ownSession = [...allowedRequests(role).map((line) => `${line.replace(`${API_ORIGIN}/api`, '/api')} 200`)].sort();
        expect.soft([...trace.api].sort(), `${where}: only the session probe and the user's own profile answer`).toEqual(ownSession);
        expect.soft(trace.failures, `${where}: no failed API request`).toEqual([]);
        expect.soft(trace.console, `${where}: no console errors`).toEqual([]);
        pageErrors.push(...trace.pageErrors);
        await page.close();
      }
      expect(pageErrors).toEqual([]);
      await context.close();
    });
  }
});

/* ----------------------------------------------------- C. wrong role, API -- */

/* Private read endpoints each workspace calls (observed in the authenticated read
 * matrix). Excluded, with reason, are endpoints scoped by the CALLER's own
 * relationships and therefore legitimately 200 for every role: /inbox/summary
 * (scope = caller), /nurse-visits/ (nurse_visits.py:102-137 relationship filter),
 * /caregivers/dashboard (caller's own links). `admin` is excluded from the
 * doctor/clinic rows: platform super-admin reach is an explicit backend decision
 * (nurse_visits.py:119) and belongs to a product review, not to this oracle.
 * `nurse` on /territory/* is require_roles(["gp","nurse"]) (territory.py:38).
 *
 * Record-scoped paths are NOT written as literals: `/caregivers/patient/1/progress`
 * proved nothing about record ownership, because a nonexistent id answers 403 too
 * (measured: id 4242 -> 403). The caregiver row's id is discovered from the caller's
 * own links at run time, and the record-isolation test below establishes existence
 * first (external review §4). */
const PRIVATE: Record<RoleKey, { paths: string[]; alsoAllowed: RoleKey[] }> = {
  doctor: { paths: ['/doctor-patient/my', '/doctor-workload/', '/doctor/activity-feed', '/mdt/dashboard', '/plans/jobs', '/triage/today', '/audit/logs'], alsoAllowed: ['admin'] },
  clinic_admin: { paths: ['/clinic/doctors', '/clinic/join-requests', '/clinic/patients', '/clinic/stats'], alsoAllowed: ['admin'] },
  nurse: { paths: ['/nurse/patients'], alsoAllowed: [] },
  patient: { paths: ['/dashboard/today', '/patients/me', '/plans/my/active', '/messages/my', '/patient/documents', '/patient-medications/my'], alsoAllowed: [] },
  caregiver: { paths: ['/caregivers/tasks/today'], alsoAllowed: [] },
  gp: { paths: ['/territory/patients', '/territory/today', '/territory/alerts'], alsoAllowed: ['nurse'] },
  admin: { paths: ['/admin/users/management', '/admin/clinics', '/admin/dashboard', '/admin/audit/events'], alsoAllowed: [] },
};

test.describe('C. wrong role at the API: the server refuses, whatever the UI does (PRES-015)', () => {
  test('signed out: every private read answers 401', async ({ playwright }) => {
    const request = await playwright.request.newContext();
    const observed: string[] = [];
    for (const { paths } of Object.values(PRIVATE)) for (const p of paths) observed.push(`${p} ${(await request.get(`${apiBase()}${p}`)).status()}`);
    expect(observed.filter((line) => !line.endsWith(' 401'))).toEqual([]);
    await request.dispose();
  });

  for (const caller of ROLE_KEYS) {
    test(`${caller}: other roles' private reads answer 403`, async ({ playwright }) => {
      test.skip(!creds(caller), `no credentials for ${caller} (the prerequisite test fails for this run)`);
      const request = await playwright.request.newContext();
      await apiSignIn(request, caller);
      const unexpected: string[] = [];
      for (const [owner, { paths, alsoAllowed }] of Object.entries(PRIVATE) as Array<[RoleKey, (typeof PRIVATE)[RoleKey]]>) {
        if (owner === caller || alsoAllowed.includes(caller)) continue;
        for (const p of paths) {
          const status = (await request.get(`${apiBase()}${p}`)).status();
          if (status !== 403) unexpected.push(`${owner} ${p} -> ${status}`);
        }
      }
      expect(unexpected, `${caller}: foreign private reads that did not answer 403`).toEqual([]);
      await request.dispose();
    });
  }

  /* Record isolation inside ONE role: the denial is only evidence if the record
     exists and its owner can read it (external review §4). */
  test('caregiver: reads the linked patient\'s progress, and is refused a patient that exists but is not linked', async ({ playwright }) => {
    test.skip(!creds('caregiver') || !creds('doctor'), 'needs caregiver and doctor credentials (the prerequisite test fails for this run)');
    const caregiver = await playwright.request.newContext();
    await apiSignIn(caregiver, 'caregiver');
    const dashboard = await caregiver.get(`${apiBase()}/caregivers/dashboard`);
    expect(dashboard.status(), 'caregiver dashboard').toBe(200);
    const links = ((await dashboard.json()) as { patients?: Array<{ patient_id: number }> }).patients ?? [];
    const own = links.map((p) => p.patient_id);
    expect(own.length, 'the caregiver is linked to at least one patient, so the allowed case is real').toBeGreaterThan(0);

    // Existence of a foreign record, established positively by the session that owns it.
    const doctor = await playwright.request.newContext();
    await apiSignIn(doctor, 'doctor');
    const mine = await doctor.get(`${apiBase()}/doctor-patient/my`);
    expect(mine.status(), 'doctor patient list').toBe(200);
    const doctorPatients = ((await mine.json()) as Array<{ patient_id: number }>).map((p) => p.patient_id);
    const foreign = doctorPatients.filter((id) => !own.includes(id));
    expect(foreign.length, `a patient record that exists (the treating doctor reads it: ${doctorPatients.join(',')}) and is not linked to this caregiver (${own.join(',')})`).toBeGreaterThan(0);

    const allowed = await caregiver.get(`${apiBase()}/caregivers/patient/${own[0]}/progress`);
    expect(allowed.status(), `caregiver reads linked patient ${own[0]}`).toBe(200);
    const refused: string[] = [];
    for (const id of foreign) {
      const status = (await caregiver.get(`${apiBase()}/caregivers/patient/${id}/progress`)).status();
      if (status !== 403) refused.push(`patient ${id} -> ${status}`);
    }
    expect(refused, 'existing patients the caregiver is not linked to are refused').toEqual([]);
    await caregiver.dispose();
    await doctor.dispose();
  });
});

/* ------------------------------------------------------- D. wrong tenant -- */

/* The foreign tenant is REAL: clinic "qa" (id 2, "QA / Test Clinic") exists in the
 * local dataset and the seeded doctor has no membership in it. An unknown slug is
 * not a tenant test: the backend ignores it and answers from the token's own clinic
 * (measured: X-Clinic-Slug: nonexistent-clinic -> 200 with the doctor's own patients). */
const FOREIGN_CLINIC = 'qa';

test.describe('D. wrong tenant: a clinic scope the session has no membership in', () => {
  test('API: the doctor\'s own patient list is readable in the doctor\'s clinic and refused under the foreign clinic scope', async ({ playwright }) => {
    test.skip(!creds('doctor') || !creds('admin'), 'needs doctor and system admin credentials (the prerequisite test fails for this run)');
    test.info().annotations.push({ type: 'data-session-mode', description: `password session doctor; direct API reads with and without X-Clinic-Slug: ${FOREIGN_CLINIC}; read-only` });

    // The foreign clinic exists and the doctor is not in it — established, not assumed.
    const admin = await playwright.request.newContext();
    await apiSignIn(admin, 'admin');
    const clinics = await admin.get(`${apiBase()}/admin/clinics`);
    expect(clinics.status(), 'admin clinic list').toBe(200);
    const list = ((await clinics.json()) as { clinics?: Array<{ id: number; slug: string }> }).clinics ?? [];
    expect(list.map((c) => c.slug), `the foreign clinic "${FOREIGN_CLINIC}" exists`).toContain(FOREIGN_CLINIC);
    await admin.dispose();

    const doctor = await playwright.request.newContext();
    const session = await apiSignIn(doctor, 'doctor');
    expect(session.current_clinic_slug, 'the doctor\'s own clinic is not the foreign one').not.toBe(FOREIGN_CLINIC);

    const own = await doctor.get(`${apiBase()}/doctor-patient/my`);
    expect(own.status(), 'the doctor reads their own patients in their own clinic').toBe(200);
    const ownPatients = (await own.json()) as Array<{ patient_id: number }>;
    expect(ownPatients.length, 'the read that must be denied under the foreign scope returns real records').toBeGreaterThan(0);

    const foreign = await doctor.get(`${apiBase()}/doctor-patient/my`, { headers: { 'X-Clinic-Slug': FOREIGN_CLINIC } });
    expect(foreign.status(), `the same read under clinic "${FOREIGN_CLINIC}"`).toBe(401);
    expect(await foreign.text(), 'the refusal carries no patient record').not.toContain('patient_id');
    await doctor.dispose();
  });

  test('browser: the stored foreign clinic scope is sent and yields no clinical data', async ({ browser }) => {
    test.skip(!creds('doctor'), 'no credentials for doctor (the prerequisite test fails for this run)');
    test.info().annotations.push({ type: 'data-session-mode', description: `password session doctor (clinic "default"); stored scope "${FOREIGN_CLINIC}" (clinic 2, no membership); unmocked; read-only` });
    const context = await signedInContext(browser, 'doctor');
    await context.addInitScript((slug) => { try { localStorage.setItem('uzcure.currentClinicSlug', slug); } catch { /* storage blocked */ } }, FOREIGN_CLINIC);
    const page = await context.newPage();
    const trace = await observe(context, page);
    const carried: string[] = [];
    page.on('request', (request) => {
      const slug = request.headers()['x-clinic-slug'];
      if (slug) carried.push(`${new URL(request.url()).pathname} ${slug}`);
    });
    await page.goto('/dashboard/patients', { waitUntil: 'domcontentloaded' });
    await expect(page.getByRole('heading', { name: EN.sharedStateSignedOutTitle })).toBeVisible({ timeout: 30_000 });
    await settleRequests(page, trace, 'wrong tenant');
    expect(trace.seen, 'no workspace content or menu while the tenant is wrong').toEqual({ content: false, menu: false });
    expect(trace.api.length, 'the browser actually asked the API under the foreign scope (an empty trace proves nothing)').toBeGreaterThan(0);
    expect(carried.filter((line) => line.endsWith(` ${FOREIGN_CLINIC}`)).length, `at least one request carried X-Clinic-Slug: ${FOREIGN_CLINIC} (observed: ${carried.join('; ') || 'none'})`).toBeGreaterThan(0);
    expect(trace.api.filter((line) => !line.endsWith(' 401')), 'every API answer under the foreign scope is 401').toEqual([]);
    await context.close();
  });
});

/* ------------------------------------------------------ E. revoked session -- */

test.describe('E. session revoked server-side while the page is open (FLOW-015)', () => {
  test('doctor: the revoked credentials are refused by the clinical API itself, and the next navigation is signed out without request fan-out', async ({ browser, playwright }) => {
    test.skip(!creds('doctor'), 'no credentials for doctor (the prerequisite test fails for this run)');
    test.setTimeout(180_000);
    test.info().annotations.push({ type: 'data-session-mode', description: 'two password sessions of the synthetic doctor; one revoked via DELETE /auth/sessions/{id}; the revoked cookies replayed from an independent API context; unmocked' });
    const context = await browser.newContext({ viewport: { width: 1366, height: 768 } });
    await context.addInitScript(() => { try { localStorage.setItem('uzcure.lang', 'ru'); } catch { /* storage blocked */ } });
    const page = await context.newPage();
    const trace = await observe(context, page);
    const c = creds('doctor')!;
    await page.goto('/login', { waitUntil: 'domcontentloaded' });
    await expect(page.locator('#sign-in-form [type="submit"]').first()).toBeEnabled({ timeout: 30_000 });
    await page.locator('input[name="phone"]').fill(c.phone);
    await page.locator('input[name="password"]').fill(c.password);
    await page.locator('#sign-in-form [type="submit"]').first().click();
    await expect(page).toHaveURL((url) => url.pathname === '/dashboard/today', { timeout: 30_000 });
    await expect(page.locator('[data-workspace-content]')).toBeAttached({ timeout: 30_000 });

    /* The page's own credentials, replayed outside the browser: neither a route
       guard, a cache nor a service worker can answer for this client (external review §3). */
    const replay = await playwright.request.newContext({ storageState: await context.storageState() });
    const CLINICAL = '/doctor-patient/my';

    // The page's own session id, then revoke it from a second sign-in of the same account.
    const mine = await context.request.get(`${apiBase()}/auth/sessions`);
    expect(mine.status()).toBe(200);
    const sessions = (await mine.json()) as { sessions?: Array<{ id: string | number; is_current?: boolean; current?: boolean }> } | Array<{ id: string | number; is_current?: boolean; current?: boolean }>;
    const list = Array.isArray(sessions) ? sessions : sessions.sessions ?? [];
    const current = list.find((s) => s.is_current || s.current);
    expect(current, `the page's session is identifiable in ${JSON.stringify(list).slice(0, 200)}`).toBeTruthy();
    const other = await browser.newContext();
    const second = await apiSignIn(other.request, 'doctor');

    /* After the second sign-in and immediately before the revocation: the original
       credentials still read clinical data. Without this the test could pass because
       the second login had already invalidated them, proving nothing about DELETE. */
    const before = await replay.get(`${apiBase()}${CLINICAL}`);
    expect(before.status(), `the original session still reads ${CLINICAL} after the second sign-in`).toBe(200);

    // A mutation: the API's double-submit CSRF check (lib/api.ts:148) applies to this client too.
    const revoke = await other.request.delete(`${apiBase()}/auth/sessions/${current!.id}`, { headers: { 'X-CSRF-Token': second.csrf_token ?? '' } });
    expect([200, 204], `revoke status ${revoke.status()}`).toContain(revoke.status());
    await other.close();

    const after = await replay.get(`${apiBase()}${CLINICAL}`);
    expect(after.status(), `the SAME credentials on ${CLINICAL} after revocation`).toBe(401);
    expect(await after.text(), 'the refusal carries no patient record').not.toContain('patient_id');
    await replay.dispose();

    trace.reset();
    await page.locator('[data-sidebar-rail] [data-nav-link][href="/dashboard/patients"]').click();
    await expect(page.getByRole('heading', { name: (ru as Record<string, string>).sharedStateSignedOutTitle })).toBeVisible({ timeout: 30_000 });
    await expect.poll(() => trace.api.length, { timeout: 5_000 }).toBeGreaterThan(0);
    await settleRequests(page, trace, 'after revocation');
    const unauthorised = trace.api.filter((line) => / 401$/.test(line));
    const notUnauthorised = trace.api.filter((line) => !/ 401$/.test(line));
    expect(notUnauthorised, 'after revocation no API call succeeds').toEqual([]);
    expect(unauthorised.length, `no unauthorised fan-out: ${unauthorised.join(', ')}`).toBeLessThanOrEqual(2);
    await expect(page.locator('[data-workspace-content]')).toHaveCount(0);

    await page.goto('/login', { waitUntil: 'domcontentloaded' });
    await expect(page.locator('#sign-in-form [type="submit"]').first()).toBeEnabled({ timeout: 30_000 });
    await page.locator('input[name="phone"]').fill(c.phone);
    await page.locator('input[name="password"]').fill(c.password);
    await page.locator('#sign-in-form [type="submit"]').first().click();
    await expect(page).toHaveURL((url) => url.pathname === '/dashboard/today', { timeout: 30_000 });
    await expect(page.locator('[data-workspace-content]')).toBeAttached({ timeout: 30_000 });
    await expect(page.locator('html')).toHaveAttribute('lang', 'ru');
    await context.close();
  });
});

/* ---------------------------------------------- F. role-name contract (mocked) -- */

type RoleCase = { name: string; landing: string | null; why: string };
/* The contract (SEC-002, NAV-106): a role name resolves ONCE. Every name the
 * workspace resolver accepts lands where that workspace lands; every other name —
 * including Object.prototype property names — lands nowhere, renders the neutral
 * signed-in hub, and never throws. F05/F06 were open at 95445d5d (role "constructor"
 * navigated to Page not found; aliases landed nowhere) and are fixed by 86855b1f,
 * merged in e05ed71a: these cases run as ordinary tests. No case in this file is
 * marked expected-to-fail; an authorization failure fails the run. */
const ROLE_CASES: RoleCase[] = [
  { name: 'doctor', landing: '/dashboard/today', why: 'canonical' },
  { name: 'system_admin', landing: '/dashboard/admin', why: 'backend spelling of admin (nav.ts:195)' },
  { name: 'physician', landing: '/dashboard/today', why: 'alias accepted by workspaceForSessionRole (nav.ts:185)' },
  { name: 'family_doctor', landing: '/dashboard/gp-today', why: 'alias accepted by workspaceForSessionRole (nav.ts:193)' },
  { name: 'Doctor', landing: '/dashboard/today', why: 'workspaceForSessionRole lower-cases (nav.ts:183)' },
  { name: 'constructor', landing: null, why: 'Object.prototype property' },
  { name: 'toString', landing: null, why: 'Object.prototype property' },
  { name: '__proto__', landing: null, why: 'Object.prototype accessor' },
  { name: 'unknown_role', landing: null, why: 'plain unknown name' },
];

function sessionBody(role: string) {
  return JSON.stringify({ authenticated: true, user_id: 999001, role, current_clinic_id: 1, current_clinic_slug: 'default', workspace_context_available: true, workspace_read_only: false, workspace_session: false, csrf_token: 'o6-mock', preferred_language: 'en', access_expires_at: '2099-01-01T00:00:00Z' });
}

test.describe('F. role names resolve once: landing agrees with the workspace resolver; prototype names are unknown (BOUNDARY-MOCKED)', () => {
  for (const c of ROLE_CASES) {
    test(`/dashboard with session role "${c.name}" -> ${c.landing ?? 'no landing'}`, async ({ page }) => {
      test.info().annotations.push({ type: 'data-session-mode', description: `boundary-mocked GET /auth/session-context role=${c.name} (${c.why}); every other API call aborted` });
      const errors: string[] = [];
      page.on('pageerror', (e) => errors.push(e.message));
      await page.route('**/api/**', async (route) => {
        if (new URL(route.request().url()).pathname === '/api/auth/session-context') {
          await route.fulfill({ status: 200, contentType: 'application/json', body: sessionBody(c.name) });
        } else {
          await route.abort();
        }
      });
      await page.goto('/dashboard', { waitUntil: 'domcontentloaded' });
      if (c.landing) {
        await expect(page).toHaveURL((url) => url.pathname === c.landing, { timeout: 15_000 });
      } else {
        await expect(page.getByRole('heading', { name: EN.dashWelcome ?? 'Welcome back.' })).toBeVisible({ timeout: 15_000 });
        expect(new URL(page.url()).pathname).toBe('/dashboard');
      }
      expect(errors, 'no uncaught page error').toEqual([]);
    });

    test(`sign-in answering role "${c.name}" -> ${c.landing ?? '/dashboard'}`, async ({ page }) => {
      test.info().annotations.push({ type: 'data-session-mode', description: `boundary-mocked POST /auth/login role=${c.name}; session-context mocked to the same role; other API calls aborted` });
      const errors: string[] = [];
      page.on('pageerror', (e) => errors.push(e.message));
      await page.route('**/api/**', async (route) => {
        const pathname = new URL(route.request().url()).pathname;
        if (pathname === '/api/auth/login') {
          await route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ role: c.name, current_clinic_slug: 'default', csrf_token: 'o6-mock', must_change_password: false }) });
        } else if (pathname === '/api/auth/session-context') {
          await route.fulfill({ status: 200, contentType: 'application/json', body: sessionBody(c.name) });
        } else {
          await route.abort();
        }
      });
      await page.goto('/login', { waitUntil: 'domcontentloaded' });
      await expect(page.locator('#sign-in-form [type="submit"]').first()).toBeEnabled({ timeout: 30_000 });
      await page.locator('input[name="phone"]').fill('+998900000000');
      await page.locator('input[name="password"]').fill('o6-boundary-mock');
      await page.locator('#sign-in-form [type="submit"]').first().click();
      await expect(page).toHaveURL((url) => url.pathname === (c.landing ?? '/dashboard'), { timeout: 15_000 });
      expect(errors, 'no uncaught page error').toEqual([]);
    });
  }
});
