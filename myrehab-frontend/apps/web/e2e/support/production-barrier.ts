/**
 * Playwright face of the NETWORK BARRIER (default-deny).
 *
 * The policy, the Node enforcement, the browser args and the full COVERED /
 * NOT COVERED statement live in ONE place: scripts/lib/production-barrier.mjs
 * (also imported by plain Node scripts). Read its header before relying on it.
 *
 * This file adds what only Playwright runs need:
 *  - requireApiBase(): no default API base; the base must be loopback, a host in
 *    UZCURE_NETWORK_ALLOW, or (UZCURE_LIVE_READ=1, or UZCURE_DEPLOY_VERIFY=1 in
 *    GitHub Actions) the live site by name.
 *  - guardLiveReadOnly(): in a LIVE-READ probe, abort every non-GET browser
 *    request to the live site.
 */
import { existsSync } from "node:fs";

import type { BrowserContext, Page } from "@playwright/test";

import {
  BARRIER_MESSAGE,
  BARRIER_SENTINEL_HOST,
  DEAD_PROXY,
  DEPLOY_VERIFY,
  LIVE_READ,
  LIVE_SITE_PATTERN,
  LIVE_SITE_SOURCE,
  assertDeployVerifyContext,
  browserBarrierArgs,
  hostOf,
  installNodeBarrier,
  isAllowedHost,
  isLoopbackAddress,
  refuse,
} from "../../scripts/lib/production-barrier.mjs";

export { BARRIER_MESSAGE, BARRIER_SENTINEL_HOST, DEAD_PROXY, DEPLOY_VERIFY, LIVE_READ, LIVE_SITE_PATTERN, LIVE_SITE_SOURCE, browserBarrierArgs, installNodeBarrier, isAllowedHost, isLoopbackAddress };

/** The API base every spec and config uses. There is no default. */
export function requireApiBase(): string {
  assertDeployVerifyContext();
  const value = process.env.NEXT_PUBLIC_API_BASE_URL?.trim();
  if (!value) {
    throw new Error(`${BARRIER_MESSAGE}: NEXT_PUBLIC_API_BASE_URL is not set. There is no fallback; use the local API, e.g. NEXT_PUBLIC_API_BASE_URL=http://127.0.0.1:8123/api.`);
  }
  const host = hostOf(value);
  if (host === null || !isAllowedHost(host)) refuse(String(host), "API base");
  return value.replace(/\/$/, "");
}

/** Live probes: abort any non-GET browser request to the live site, so a probe
 *  can read but never sign in, write or open a session. */
export async function guardLiveReadOnly(target: Page | BrowserContext): Promise<void> {
  await target.route(
    (url) => LIVE_SITE_PATTERN.test(url.hostname),
    (route) => {
      const method = route.request().method().toUpperCase();
      if (method === "GET" || method === "HEAD") return route.continue();
      return route.abort("blockedbyclient");
    },
  );
}

/** Skip a live probe unless the integrator named it for a LIVE-READ run. */
export const LIVE_READ_SKIP_REASON = "LIVE-READ probe: runs only with UZCURE_LIVE_READ=1 (integrator-named, GET-only).";

/* ---------------------------------------------------------------------------
 * READ-ONLY LIVE SESSIONS (the LIVE-READ sign-in contract)
 *
 * guardLiveReadOnly aborts EVERY non-GET request to the live site, including a
 * probe's own POST /auth/workspace-access. A suite that signs itself in can
 * therefore never run: without UZCURE_LIVE_READ=1 it skips, with it the probe
 * aborts its own sign-in. The guard is correct and is NOT widened.
 *
 * The contract instead: the integrator opens the read-only session ONCE,
 * outside any probe, saves a Playwright storageState file, and names it per
 * subject. Probes only read it.
 *
 *   UZCURE_LIVE_READ_SESSION_DOCTOR=D:/UzCureWork/live-sessions/doctor.json
 *   UZCURE_LIVE_READ_SESSION_PATIENT=...
 *   UZCURE_LIVE_READ_SESSION_CLINIC_ADMIN=...
 *   UZCURE_LIVE_READ_SESSION_DOCTOR_UZ_CYRL=...   (optional per-locale variant,
 *                                                  falls back to _DOCTOR)
 *
 * Unnamed -> the suite skips with liveReadSessionSkipReason(). Named but
 * missing on disk -> a loud barrier error, never a silent unauthenticated run.
 * ------------------------------------------------------------------------- */

const SESSION_ENV_PREFIX = "UZCURE_LIVE_READ_SESSION_";

const envSuffix = (value: string): string => value.trim().toUpperCase().replace(/[^A-Z0-9]+/g, "_").replace(/^_|_$/g, "");

/** The environment variable that names a subject's read-only session file. */
export function liveReadSessionEnvName(subject: string, variant?: string): string {
  return SESSION_ENV_PREFIX + [envSuffix(subject), variant ? envSuffix(variant) : ""].filter(Boolean).join("_");
}

/** Path of the integrator-supplied read-only session, or undefined if none is
 *  named. A variant (e.g. a locale) falls back to the plain subject. */
export function liveReadSession(subject: string, variant?: string): string | undefined {
  const names = variant ? [liveReadSessionEnvName(subject, variant), liveReadSessionEnvName(subject)] : [liveReadSessionEnvName(subject)];
  for (const name of names) {
    const value = process.env[name]?.trim();
    if (!value) continue;
    if (!existsSync(value)) {
      throw new Error(`${BARRIER_MESSAGE}: ${name} names "${value}", which does not exist. A LIVE-READ probe may not sign in; supply the exported read-only storageState file.`);
    }
    return value;
  }
  return undefined;
}

/** Skip reason when no read-only session is supplied for a subject. */
export function liveReadSessionSkipReason(subject: string, variant?: string): string {
  return `LIVE-READ probe: no read-only session supplied. Set ${liveReadSessionEnvName(subject, variant)} (or ${liveReadSessionEnvName(subject)}) to an integrator-exported storageState file; probes may not sign in themselves.`;
}
