import type { Browser, BrowserContext } from '@playwright/test';

/**
 * One workspace sign-in per role, reused by every test that needs it.
 *
 * `/auth/workspace-access` is unauthenticated at call time, so the limiter keys
 * on the caller's IP, not on a user (app/core/client_ip.py). A CI runner is one
 * IP, and the preview smoke ran 15 specs x 4 locales x 3 projects, each test
 * signing in again -- roughly 180 sign-ins from a single address. Two things
 * followed from that:
 *
 *   * the suite is pinned at --workers=1 to avoid tripping the limiter, which is
 *     why 423 tests take ~30 minutes;
 *   * it trips anyway. A 429 renders an empty workspace, which surfaces as a
 *     missing heading, so a deployment fails for a reason unrelated to the
 *     change under test. Run 32236340698 failed exactly this way.
 *
 * The locale of a page is a client-side preference; the SESSION behind it is
 * identical across all four. So the sign-in is done once per role per worker and
 * the resulting cookies are replayed into each test's context.
 *
 * This removes redundant sign-ins only. Every test still drives a real
 * authenticated session against the real API and asserts the same things.
 */
let signInCount = 0;
const cachedState = new Map<string, Awaited<ReturnType<BrowserContext['storageState']>>>();

/**
 * Credentials for a role, when the run was given them.
 *
 * THE DEFECT THIS CLOSES. `/auth/workspace-access` refuses `system_admin` with
 * 422, deliberately: the role carries an RLS bypass and an unauthenticated door
 * must never mint it (sign-in-form.tsx records the production incident). But
 * this helper only ever used that door, while admin-localization-contract.spec
 * skips itself on `UZCURE_TEST_SYSTEM_ADMIN_PHONE` being absent — so the spec
 * announced that it needs credentials and then signed in without them. While
 * nobody set the variables the four tests skipped and the contradiction was
 * invisible; the moment credentials exist they fail at the door, before
 * asserting anything.
 *
 * A role with credentials signs in properly. Everything else keeps the
 * passwordless door, which is what makes the suite runnable without secrets.
 */
function credentialsFor(role: string): { phone: string; password: string } | null {
  const prefix = `UZCURE_TEST_${role.toUpperCase()}`;
  const phone = process.env[`${prefix}_PHONE`] ?? '';
  const password = process.env[`${prefix}_PASSWORD`] ?? '';
  return phone && password ? { phone, password } : null;
}

export async function workspaceStorageState(
  browser: Browser,
  role: string,
  apiBase: string,
  basePath: string,
) {
  const existing = cachedState.get(role);
  if (existing) return existing;

  // One line per REAL sign-in. This is the number that has to stay small: it is
  // what the IP-keyed limiter counts, and what made the suite both slow and
  // intermittently red.
  signInCount += 1;
  console.log(`[workspace-session] sign-in #${signInCount} role=${role}${credentialsFor(role) ? " (credentialed)" : ""}`);

  const credentials = credentialsFor(role);
  const context = await browser.newContext();
  try {
    const page = await context.newPage();
    await page.goto(`${basePath}/login`, { waitUntil: 'domcontentloaded' });
    const status = credentials
      ? await page.evaluate(
          async ({ endpoint, phone, password }) => {
            const response = await fetch(`${endpoint}/auth/login`, {
              method: 'POST',
              credentials: 'include',
              headers: { 'Content-Type': 'application/json', Accept: 'application/json' },
              body: JSON.stringify({ phone, password }),
            });
            return response.status;
          },
          { endpoint: apiBase.replace(/\/$/, ''), ...credentials },
        )
      : await page.evaluate(
          async ({ endpoint, requestedRole }) => {
            const response = await fetch(`${endpoint}/auth/workspace-access`, {
              method: 'POST',
              credentials: 'include',
              headers: { 'Content-Type': 'application/json', Accept: 'application/json' },
              body: JSON.stringify({ role: requestedRole }),
            });
            return response.status;
          },
          { endpoint: apiBase.replace(/\/$/, ''), requestedRole: role },
        );
    if (status !== 200) {
      throw new Error(
        `${credentials ? 'credentialed sign-in' : 'workspace access'} failed for ${role}: ${status}`,
      );
    }

    const state = await context.storageState();
    cachedState.set(role, state);
    return state;
  } finally {
    await context.close();
  }
}

/** A context carrying the cached role session, plus a language preference. */
export async function workspaceContext(
  browser: Browser,
  role: string,
  apiBase: string,
  basePath: string,
  language: string,
): Promise<BrowserContext> {
  const storageState = await workspaceStorageState(browser, role, apiBase, basePath);
  const context = await browser.newContext({ storageState });
  await context.addInitScript((value) => {
    try {
      localStorage.setItem('myrehab_lang', value);
    } catch {
      /* storage unavailable — the choice still applies for this session */
    }
  }, language);
  return context;
}
