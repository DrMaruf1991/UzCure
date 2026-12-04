/* Authenticated seven-role READ matrix (FINAL TEST-001..004, TEST-011, F09, F10, F11).
 *
 * DATA / SESSION MODE — reported before any pass count (TEST-001):
 *   authenticated password sessions for seven seeded synthetic accounts, signed in
 *   through the real /login form; unmocked network against the API the build was
 *   made for; READ-ONLY (the suite clicks navigation and links, never submits a
 *   form other than sign-in). It proves authorised reads, landing and reachability;
 *   it proves no write, approval, message or cross-role consequence.
 *
 * Why it exists: e2e/route-sweep.spec.ts is signed out and ignores every HTTP
 * error on /auth/session-context, so it cannot see an authorised page fail. Here
 * every API response a route makes must be 2xx unless it is listed, exactly, in
 * EXPECTED_NON_2XX — and a listed response that stops happening fails too.
 *
 * Credentials come from the environment (UZCURE_TEST_<ROLE>_PHONE / _PASSWORD,
 * the convention of e2e/support/workspace-session.ts); nothing secret is committed.
 * A role without credentials is SKIPPED with that reason, never passed.
 *
 * Matrix: every P0 desktop profile of FINAL Section 13 x en/ru/uz/uz-Cyrl. A run
 * may narrow it with UZCURE_MATRIX_PROFILES / UZCURE_MATRIX_LOCALES; the executed
 * values are attached to every test so a reduced run cannot pass for a full one.
 */
import { existsSync } from 'node:fs';
import path from 'node:path';

import { expect, test, type Page, type Request } from '@playwright/test';

import en from '../src/locales/en.json';
import ru from '../src/locales/ru.json';
import uz from '../src/locales/uz.json';
import uzCyrl from '../src/locales/uz-Cyrl.json';
import { routeManifest } from '../src/lib/route-manifest';
import { declaredShortfall, shortfall, validatedSelection } from './support/declared-selection';
import { ROLE_KEYS, WORKSPACE_MENUS, credentialsFor, rolesWithoutCredentials, type RoleKey } from './support/workspace-menu';

const WEB = path.resolve(__dirname, '..');

const PROFILES = [
  { id: 'P0-OFFICE', width: 1440, height: 900 },
  { id: 'P0-COMMON', width: 1366, height: 768 },
  { id: 'P0-LAPTOP', width: 1280, height: 800 },
  { id: 'P0-CHROMEBOOK', width: 1365, height: 768 },
  { id: 'P0-COMPACT', width: 1180, height: 720 },
  { id: 'P0-WIDE', width: 1920, height: 1080 },
] as const;
const LOCALES = ['en', 'ru', 'uz', 'uz-Cyrl'] as const;
type Locale = (typeof LOCALES)[number];

/* The oracle is written out, not derived from nav.ts or role-route.ts: a suite
 * that reads the code under test cannot notice that code changing. Landing routes,
 * menus and session role names live in e2e/support/workspace-menu.ts, shared with
 * the session-authorization matrix so the two suites cannot drift apart. Only the
 * contextual (menu-less) routes are specific to this suite. */
type Contextual = { page: string; from: string[]; link: string; query?: RegExp };
type RoleSpec = { env: string; session: string; landing: string; sidebar: string[]; contextual: Contextual[] };

const CONTEXTUAL: Record<RoleKey, Contextual[]> = {
  // DD-3 removed Patient chart from the menu; Section 06.1 still lists it as a sidebar item (DOC-002 drift, recorded).
  // The route needs a record id, so both its click path and its hard navigation use an id obtained from the click path.
  doctor: [{ page: 'patient-chart', from: ['patients'], link: 'main a[href^="/dashboard/patient-chart?patient_id="]', query: /^\?patient_id=\d+$/ }],
  patient: [],
  nurse: [],
  caregiver: [],
  clinic_admin: [],
  admin: [],
  // Section 06.7: manifest routes with no sidebar item. Reachability must be a click, never a typed URL (TEST-004).
  gp: ['gp-newly-enrolled', 'gp-returning-home', 'gp-follow-ups', 'gp-care-plans'].map((page) => ({
    page, from: ['gp-today', 'gp-population', 'gp-patients', 'gp-alerts'], link: `main a[href^="/dashboard/${page}"]`,
  })),
};

const ROLES: Record<string, RoleSpec> = Object.fromEntries(
  ROLE_KEYS.map((key) => [key, { ...WORKSPACE_MENUS[key], contextual: CONTEXTUAL[key] }]),
) as Record<string, RoleSpec>;

/* Every non-2xx response an authorised read is EXPECTED to make, with its reason.
 * Matching is exact in both directions per route visit. */
const EXPECTED_NON_2XX: Array<{ role: string; page: string; method: string; path: string; status: number; reason: string }> = [
  /* Empty since backend bf9f9cb0: the seeded Test Doctor was assigned "rehabilitation" (verified) by the system admin, so
     GET /doctor/education/clinical-cases and /cme/events no longer answer 409 verified_specialty_required. Measured by this
     suite on 2026-09-17 17:10 (both-way match failed: the listed 409s stopped happening). A doctor WITHOUT a specialty is
     now held with 428 SPECIALTY_REQUIRED on every workspace request (ADD-SPEC-009) and belongs to its own suite. */
];

/* An authorised read that reads nothing is not evidence of authorisation: a screen
 * whose data loader was removed keeps its title, menu, language and empty shell and
 * satisfies every state check (external review §1). Each visit must therefore make
 * at least one successful NON-AUTH API read. The exceptions are measured, not
 * assumed: a route listed here made no data request in a full seven-role run, and
 * the reason is recorded next to it. A route that starts reading data is no longer
 * exempt and must be removed from this list (the check is exact in both directions).
 */
const NO_DATA_READ: Array<{ role: string; page: string; reason: string }> = [];

/* Endpoints that only establish WHO is signed in. A visit that made nothing but
 * these read no data. /api/auth/sessions is deliberately NOT here: the signed-in
 * device list is the Settings screen's own content (measured 2026-09-18: every
 * role's /dashboard/settings visit reads exactly /api/auth/me + /api/auth/sessions). */
const IDENTITY_ONLY = new Set(['/api/auth/session-context', '/api/auth/me', '/api/auth/login', '/api/auth/logout', '/api/auth/refresh']);

const STATE_TITLE_KEYS = ['sharedStateForbiddenTitle', 'sharedStateSignedOutTitle', 'sharedStateLoadErrorTitle'];
const CORPORA: Record<Locale, Record<string, string>> = { en, ru, uz, 'uz-Cyrl': uzCyrl } as Record<Locale, Record<string, string>>;
const FAILURE_TITLES = [...new Set(LOCALES.flatMap((l) => STATE_TITLE_KEYS.map((k) => CORPORA[l][k]).filter(Boolean)))];

/* One selection rule for every barrier in this repository (e2e/support/declared-selection.ts):
 * an unknown value throws at registration, and a narrowed run must declare itself. */
const RUN_PROFILES = PROFILES.filter((p) => validatedSelection(PROFILES.map((x) => x.id), 'UZCURE_MATRIX_PROFILES').includes(p.id));
const RUN_LOCALES = validatedSelection(LOCALES, 'UZCURE_MATRIX_LOCALES');
/* UZCURE_MATRIX_ROLES is validated like the other selectors: an unknown value
 * throws at registration instead of silently registering nothing. A run that
 * narrows the matrix at all must declare it in UZCURE_MATRIX_PARTIAL, and the
 * declaration is checked below against what was actually left out - a barrier
 * that quietly runs zero authenticated cases is worse than no barrier. */
const RUN_ROLES = validatedSelection(ROLE_KEYS, 'UZCURE_MATRIX_ROLES');
const DECLARED_PARTIAL = declaredShortfall('UZCURE_MATRIX_PARTIAL');

function credentials(role: RoleSpec) {
  return credentialsFor(ROLE_KEYS.find((key) => WORKSPACE_MENUS[key].env === role.env)!);
}

/* ---------------------------------------------------------------- network -- */

type Window = { label: string; responses: string[]; unexpectedFailures: string[]; cancelledAfterResponse: string[]; consoleErrors: string[]; pageErrors: string[] };

/** Records what the page does, attributed to the route visit that started it. */
class Recorder {
  windows: Window[] = [];
  private startedIn = new WeakMap<Request, number>();
  private inflight = 0;
  private lastChange = Date.now();
  apiOrigin: string | null = null;
  sessionRoles: string[] = [];
  /** Late callbacks (request.response(), response.json()) that must finish before
   *  a visit's recorded network evidence is judged. */
  private settling: Promise<unknown>[] = [];

  constructor(page: Page) {
    const isApi = (url: string) => new URL(url).pathname.startsWith('/api/');
    page.on('request', (request) => {
      this.startedIn.set(request, this.windows.length - 1);
      if (isApi(request.url())) { this.inflight += 1; this.lastChange = Date.now(); }
    });
    const settle = (request: Request) => {
      if (isApi(request.url())) { this.inflight = Math.max(0, this.inflight - 1); this.lastChange = Date.now(); }
    };
    page.on('requestfinished', settle);
    page.on('requestfailed', (request) => {
      settle(request);
      const window = this.current;
      const started = this.startedIn.get(request) ?? -1;
      const error = request.failure()?.errorText ?? 'failed';
      // A navigation cancels the previous route's pending fetches; that abort is
      // expected, and only for requests the PREVIOUS visit started.
      if (error === 'net::ERR_ABORTED' && started < this.windows.length - 1) return;
      this.settling.push(request.response().then((response) => {
        const line = `${error} ${request.method()} ${request.url()} [${request.resourceType()}; response ${response ? response.status() : 'none'}; started window ${started}]`;
        // The App Router reads a React flight (?_rsc=) response and then cancels its
        // body stream: Chrome reports ERR_ABORTED although a complete 2xx arrived
        // (measured: every sidebar click, response 200). Recorded, not a failure.
        // Any other abort, or an abort without a 2xx response, stays a failure.
        const flightAfterOk = error === 'net::ERR_ABORTED' && request.resourceType() === 'fetch' && new URL(request.url()).searchParams.has('_rsc') && !!response && response.status() >= 200 && response.status() < 300;
        (flightAfterOk ? window?.cancelledAfterResponse : window?.unexpectedFailures)?.push(line);
      }));
    });
    page.on('response', (response) => {
      const url = new URL(response.url());
      if (!url.pathname.startsWith('/api/')) return;
      this.apiOrigin ??= url.origin;
      const line = `${response.request().method()} ${url.pathname} ${response.status()}`;
      this.current?.responses.push(line);
      if (url.pathname === '/api/auth/session-context' && response.status() === 200) {
        this.settling.push(response.json().catch(() => null).then((body: { role?: string } | null) => {
          if (body?.role) this.sessionRoles.push(body.role);
        }));
      }
    });
    page.on('console', (message) => { if (message.type() === 'error') this.current?.consoleErrors.push(message.text()); });
    page.on('pageerror', (error) => this.current?.pageErrors.push(error.message));
  }

  /** Await every late callback; new ones can appear while awaiting. */
  async drain() {
    for (let i = 0; i < 5 && this.settling.length; i += 1) {
      const pending = this.settling;
      this.settling = [];
      await Promise.all(pending);
    }
  }

  get current(): Window | undefined { return this.windows[this.windows.length - 1]; }
  open(label: string) { this.windows.push({ label, responses: [], unexpectedFailures: [], cancelledAfterResponse: [], consoleErrors: [], pageErrors: [] }); }
  quietFor(): number { return this.inflight === 0 ? Date.now() - this.lastChange : 0; }
}

/** Semantic readiness: authorised shell content, one visible route title, no busy
 *  region, and the API quiet for 500 ms. Never a fixed sleep (TEST-003). */
async function settle(page: Page, recorder: Recorder, where: string) {
  await expect.soft(page.locator('[data-workspace-content]'), `${where}: authorised workspace content`).toBeAttached({ timeout: 30_000 });
  await expect.soft(page.locator('h1#uz-route-title'), `${where}: route title visible`).toBeVisible({ timeout: 30_000 });
  await expect.soft(page.locator('[aria-busy="true"]'), `${where}: nothing still loading`).toHaveCount(0, { timeout: 30_000 });
  await expect.soft.poll(() => recorder.quietFor(), { message: `${where}: API quiet for 500 ms`, timeout: 30_000 }).toBeGreaterThanOrEqual(500);
  await expect.soft(page.locator('[aria-busy="true"]'), `${where}: nothing loading after the network settled`).toHaveCount(0);
}

async function assertRoute(page: Page, recorder: Recorder, roleKey: string, pageKey: string, locale: Locale, expectedPath: string) {
  const where = `${roleKey} ${expectedPath} [${locale}]`;
  await expect.soft(page, `${where}: URL`).toHaveURL((url) => url.pathname === expectedPath, { timeout: 30_000 });
  await settle(page, recorder, where);
  await expect.soft(page.locator('h1'), `${where}: exactly one h1`).toHaveCount(1);
  expect.soft((await page.locator('h1#uz-route-title').textContent())?.trim() ?? '', `${where}: non-empty route title`).not.toBe('');
  await expect.soft(page.locator('html'), `${where}: document language`).toHaveAttribute('lang', locale);
  const shownStates = await page.locator('main h2').evaluateAll((hs, titles) => hs.map((h) => h.textContent?.trim() ?? '').filter((t) => titles.includes(t)), FAILURE_TITLES);
  expect.soft(shownStates, `${where}: no forbidden / signed-out / load-error state`).toEqual([]);
  const overflow = await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth);
  expect.soft(overflow, `${where}: no horizontal page overflow (px)`).toBeLessThanOrEqual(0);

  await recorder.drain();
  const visit = recorder.current!;
  const dataReads = visit.responses.filter((line) => / (2\d\d|304)$/.test(line) && !IDENTITY_ONLY.has(line.split(' ')[1].split('?')[0]));
  const exempt = NO_DATA_READ.some((e) => e.role === roleKey && e.page === pageKey);
  expect.soft(dataReads.length > 0, `${where}: the visit read data from the API (${visit.responses.length} response(s): ${visit.responses.join(', ') || 'none'})`).toBe(!exempt);
  const observedBad = visit.responses.filter((line) => !/ (2\d\d|304)$/.test(line)).sort();
  const expectedBad = EXPECTED_NON_2XX.filter((e) => e.role === roleKey && e.page === pageKey).map((e) => `${e.method} ${e.path} ${e.status}`).sort();
  expect.soft(observedBad, `${where}: non-2xx API responses are exactly the expected ones`).toEqual(expectedBad);
  expect.soft(visit.unexpectedFailures, `${where}: no failed requests`).toEqual([]);
  expect.soft(visit.pageErrors, `${where}: no uncaught page errors`).toEqual([]);
  const expectedConsole = expectedBad.map((line) => Number(line.split(' ').pop())).sort();
  const resourceConsole = visit.consoleErrors
    .map((text) => /^Failed to load resource: the server responded with a status of (\d{3})/.exec(text)?.[1])
    .filter(Boolean).map(Number).sort();
  const otherConsole = visit.consoleErrors.filter((text) => !/^Failed to load resource: the server responded with a status of \d{3}/.test(text));
  expect.soft(resourceConsole, `${where}: resource console errors match the expected non-2xx responses`).toEqual(expectedConsole);
  expect.soft(otherConsole, `${where}: no other console errors`).toEqual([]);
  return { path: expectedPath, title: (await page.locator('h1#uz-route-title').textContent())?.trim(), responses: visit.responses.length, nonOk: observedBad, overflow };
}

async function signIn(page: Page, recorder: Recorder, role: RoleSpec, roleKey: string, locale: Locale) {
  const creds = credentials(role)!;
  recorder.open(`sign-in ${roleKey}`);
  await page.goto('/login', { waitUntil: 'domcontentloaded' });
  const submit = page.locator('#sign-in-form [type="submit"]').first();
  await expect(submit).toBeEnabled({ timeout: 30_000 });
  await page.locator('input[name="phone"]').fill(creds.phone);
  await page.locator('input[name="password"]').fill(creds.password);
  recorder.open(`landing ${roleKey}`);
  await submit.click();
  await expect(page, `${roleKey}: signed in lands on ${role.landing}`).toHaveURL((url) => url.pathname === role.landing, { timeout: 30_000 });
  const landing = await assertRoute(page, recorder, roleKey, role.landing.replace('/dashboard/', ''), locale, role.landing);
  expect(recorder.sessionRoles.at(-1), `${roleKey}: session-context role`).toBe(role.session);
  return landing;
}

/** Walks the role's own pages until a visible in-app link to the contextual route
 *  is found, and returns its href. Fails loudly when no page offers one (F08). */
async function findContextualHref(page: Page, recorder: Recorder, role: RoleSpec, roleKey: string, locale: Locale, ctx: Contextual) {
  const searched: string[] = [];
  for (const from of ctx.from) {
    const href = `/dashboard/${from}`;
    if (new URL(page.url()).pathname !== href) {
      recorder.open(href);
      await page.locator(`[data-sidebar-rail] [data-nav-link][href="${href}"]`).click();
      await assertRoute(page, recorder, roleKey, from, locale, href);
    }
    const link = page.locator(ctx.link).filter({ visible: true }).first();
    searched.push(`${href}: ${await page.locator(ctx.link).count()} link(s)`);
    if (await link.count()) {
      const found = await link.getAttribute('href');
      if (found) return found;
    }
  }
  throw new Error(`${roleKey}: no visible in-app link to /dashboard/${ctx.page} on ${searched.join('; ')} (role ${role.session})`);
}

async function openContext(browser: import('@playwright/test').Browser, profile: (typeof PROFILES)[number], locale: Locale) {
  const context = await browser.newContext({ viewport: { width: profile.width, height: profile.height } });
  await context.addInitScript((value) => { try { localStorage.setItem('uzcure.lang', value); } catch { /* storage blocked */ } }, locale);
  return context;
}

function annotate(profile: (typeof PROFILES)[number], locale: Locale) {
  test.info().annotations.push(
    { type: 'data-session-mode', description: 'authenticated password session (seeded synthetic account); unmocked API; read-only' },
    { type: 'executed-viewport', description: `${profile.id} ${profile.width}x${profile.height} CSS px, zoom 100%, DPR default` },
    { type: 'executed-locale', description: locale },
    { type: 'executed-matrix', description: `profiles=${RUN_PROFILES.map((p) => p.id).join(',')} locales=${RUN_LOCALES.join(',')} roles=${RUN_ROLES.join(',') || 'all'}` },
  );
}

/* ------------------------------------------------------ source contracts -- */

test.describe('barrier prerequisites (a run without them is not a barrier)', () => {
  test('every role is selected and has credentials, or the shortfall is declared', () => {
    const notSelected = ROLE_KEYS.filter((key) => !RUN_ROLES.includes(key));
    const noCredentials = rolesWithoutCredentials(RUN_ROLES);
    /* Narrowing profiles or locales omits registrations rather than reporting
       skips, so it counts as a shortfall too and must be declared by name. */
    const missing = shortfall({
      roles: [...notSelected, ...noCredentials],
      profiles: RUN_PROFILES.length !== PROFILES.length,
      locales: RUN_LOCALES.length !== LOCALES.length,
    });
    test.info().annotations.push({ type: 'executed-roles', description: RUN_ROLES.join(',') || 'none' });
    test.info().annotations.push({ type: 'executed-matrix', description: `profiles=${RUN_PROFILES.map((p) => p.id).join(',')} locales=${RUN_LOCALES.join(',')}` });
    test.info().annotations.push({ type: 'credentials', description: noCredentials.length ? `missing: ${noCredentials.join(',')}` : 'all selected roles present' });
    expect(missing, 'roles not run (UZCURE_MATRIX_ROLES) or without credentials, and "profiles"/"locales" when the matrix is narrowed; declare each in UZCURE_MATRIX_PARTIAL to run a knowingly partial barrier').toEqual(DECLARED_PARTIAL);
  });

  test('the matrix registers an authenticated case for every selected role', () => {
    expect(RUN_ROLES.length, 'roles registered').toBeGreaterThan(0);
    expect(RUN_PROFILES.length * RUN_LOCALES.length, 'profile x locale cells registered').toBeGreaterThan(0);
  });
});

test.describe('role read matrix oracle matches the manifest (TEST-004, NAV-101)', () => {
  test('every manifest binding is in the oracle exactly once, as sidebar or contextual', () => {
    const oracle = Object.entries(ROLES).flatMap(([role, spec]) => [...spec.sidebar, ...spec.contextual.map((c) => c.page)].map((page) => `${role}/${page}`)).sort();
    const manifest = Object.entries(routeManifest).flatMap(([role, pages]) => (pages as readonly string[]).map((page) => `${role}/${page}`)).sort();
    expect(oracle).toEqual(manifest);
    expect(manifest).toHaveLength(59);
    expect(new Set(manifest.map((binding) => binding.split('/')[1])).size).toBe(54);
  });

  test('every manifest route has an implementation file', () => {
    const pages = [...new Set(Object.values(routeManifest).flat() as string[])];
    expect(pages.filter((page) => !existsSync(path.join(WEB, 'src/app/dashboard', page, 'page.tsx')))).toEqual([]);
  });
});

/* ------------------------------------------------------------ the matrix -- */

for (const profile of RUN_PROFILES) {
  for (const locale of RUN_LOCALES) {
    test.describe(`${profile.id} ${profile.width}x${profile.height} ${locale}`, () => {
      for (const roleKey of RUN_ROLES) {
        const role = ROLES[roleKey];
        test(`${roleKey}: signs in, lands, and every sidebar route renders an authorised read`, async ({ browser }) => {
          test.skip(!credentials(role), `no credentials in UZCURE_TEST_${role.env}_PHONE/_PASSWORD`);
          test.setTimeout(240_000);
          annotate(profile, locale);
          const context = await openContext(browser, profile, locale);
          const page = await context.newPage();
          const recorder = new Recorder(page);
          const visited = [await signIn(page, recorder, role, roleKey, locale)];

          const rendered = await page.locator('[data-sidebar-rail] [data-nav-link]').evaluateAll((links) => links.map((a) => a.getAttribute('href')));
          expect.soft(rendered, `${roleKey}: sidebar is exactly the role's menu`).toEqual(role.sidebar.map((p) => `/dashboard/${p}`));
          for (const pageKey of role.sidebar) {
            const href = `/dashboard/${pageKey}`;
            if (href === role.landing) continue;
            recorder.open(href);
            await page.locator(`[data-sidebar-rail] [data-nav-link][href="${href}"]`).click();
            visited.push(await assertRoute(page, recorder, roleKey, pageKey, locale, href));
            await expect.soft(page.locator(`[data-sidebar-rail] [data-nav-link][href="${href}"]`), `${roleKey} ${href}: menu marks the current page`).toHaveAttribute('aria-current', 'page');
          }
          await test.info().attach('visits.json', { body: JSON.stringify({ role: roleKey, profile, locale, sessionRoles: recorder.sessionRoles, visited }, null, 1), contentType: 'application/json' });
          await context.close();
        });

        for (const ctx of role.contextual) {
          test(`${roleKey}: /dashboard/${ctx.page} is reached by an in-app click and renders an authorised read`, async ({ browser }) => {
            test.skip(!credentials(role), `no credentials in UZCURE_TEST_${role.env}_PHONE/_PASSWORD`);
            test.setTimeout(240_000);
            annotate(profile, locale);
            const context = await openContext(browser, profile, locale);
            const page = await context.newPage();
            const recorder = new Recorder(page);
            await signIn(page, recorder, role, roleKey, locale);
            const clicked = await findContextualHref(page, recorder, role, roleKey, locale, ctx);
            recorder.open(`/dashboard/${ctx.page}`);
            await page.locator(`main a[href="${clicked}"]`).filter({ visible: true }).first().click();
            await assertRoute(page, recorder, roleKey, ctx.page, locale, `/dashboard/${ctx.page}`);
            if (ctx.query) expect.soft(new URL(page.url()).search, `${roleKey}: deep-link query`).toMatch(ctx.query);
            expect.soft(new URL(page.url()).search, `${roleKey}: URL carries the clicked link's query`).toBe(new URL(clicked, page.url()).search);
            await context.close();
          });

          test(`${roleKey}: /dashboard/${ctx.page} opened as a deep link renders an authorised read`, async ({ browser }) => {
            test.skip(!credentials(role), `no credentials in UZCURE_TEST_${role.env}_PHONE/_PASSWORD`);
            test.setTimeout(240_000);
            annotate(profile, locale);
            const context = await openContext(browser, profile, locale);
            const page = await context.newPage();
            const recorder = new Recorder(page);
            await signIn(page, recorder, role, roleKey, locale);
            /* A route that needs a record id is opened on the id its own click path
               produces: skipping it left a route that works through client navigation
               and fails on a fresh document untested (external review §1). */
            const target = ctx.query ? await findContextualHref(page, recorder, role, roleKey, locale, ctx) : `/dashboard/${ctx.page}`;
            recorder.open(`deep link ${target}`);
            await page.goto(target, { waitUntil: 'domcontentloaded' });
            await assertRoute(page, recorder, roleKey, ctx.page, locale, `/dashboard/${ctx.page}`);
            expect.soft(new URL(page.url()).search, `${roleKey}: the deep link keeps its query`).toBe(new URL(target, page.url()).search);
            await context.close();
          });
        }
      }
    });
  }
}
