/**
 * Intercept the API by PATH, not by origin.
 *
 * A spec that computes its route pattern from
 * `process.env.NEXT_PUBLIC_API_BASE_URL` binds to the wrong host: the value
 * lives in `.env.local`, which the dev server reads and the Playwright process
 * does not. So the fallback wins, every `page.route` is registered against the
 * production origin, and none of the mocks ever fire. The page then makes real
 * unauthenticated requests and renders "Sign in to continue" — and the
 * assertions below the mock are not failing, they are never reached.
 *
 * Four specs shipped that way and passed review. Matching the path works
 * whatever origin the build points at, which is the property a contract test
 * about failure states actually needs.
 */
export const API_GLOB = '**/api/**';

/** The path an intercepted request is asking for, with the `/api` prefix off. */
export function apiPath(url: string): string {
  return new URL(url).pathname.replace(/^\/api/, '');
}
