import { clearClinicalDrafts } from "@/lib/clinical-drafts";
import { STORAGE_KEYS, clearKey, readMigrated, writeKey } from "@/lib/storage-keys";

// A missing build-time origin must stay same-origin; it must never silently
// redirect credentials or clinical requests to a different environment.
const configuredApiBase = process.env.NEXT_PUBLIC_API_BASE_URL ?? "/api";
// Canonical key is uzcure.currentClinicSlug. readMigrated carries an existing
// "newmyrehab.currentClinicSlug" across on first read, so a signed-in user does
// not silently lose their active clinic scope and start sending requests without
// the X-Clinic-Slug header.
const clinicSlugStorageKey = STORAGE_KEYS.clinicSlug;
const csrfTokenStorageKey = "uzcure.csrfToken";
const csrfCookieName = process.env.NEXT_PUBLIC_CSRF_COOKIE_NAME ?? "mr_csrf";
export const sessionEndingEvent = "uzcure:session-ending";
/* An administrator-issued password is a one-time credential: until it is
   replaced, the API answers every call outside /api/auth/ with 403
   PASSWORD_CHANGE_REQUIRED (backend note 2026-09-11, §3.2). Every screen would
   otherwise read that as "your account may not see this" and show the
   restricted panel, leaving the user with no way out of a state that has one
   remedy. The decision is announced once, here, for the whole app. */
export const passwordChangeRequiredEvent = "uzcure:password-change-required";
/* A doctor without a recorded specialty is held by the API: every web request
   outside /api/auth/* and the specialty vocabulary/profession endpoints answers
   428 SPECIALTY_REQUIRED (ADD-SPEC-009, backend ecdcd984). Like the password
   change, it has exactly one remedy, so it is announced once for the whole app
   and components/doctor-specialty-gate.tsx routes to the selection step. */
export const specialtyRequiredEvent = "uzcure:specialty-required";
const safeMethods = new Set(["GET", "HEAD", "OPTIONS"]);

export function apiUrl(path: string): string {
  const normalizedBase = configuredApiBase.replace(/\/$/, "");
  const normalizedPath = path.startsWith("/") ? path : `/${path}`;
  return `${normalizedBase}${normalizedPath}`;
}

export function rememberClinicSlug(slug: string | null | undefined): void {
  if (typeof window === "undefined") return;
  if (slug) {
    writeKey(clinicSlugStorageKey, slug);
    return;
  }
  // clearKey removes the legacy entry too, so signing out of a clinic cannot
  // leave a stale slug behind under the retired name.
  clearKey(clinicSlugStorageKey);
}

// The API's double-submit CSRF token is intentionally readable by the client.
// Keep it per-tab so authenticated cross-origin mutations can echo it without
// persisting it beyond the browser session.
/* SIGNED OUT IN THIS TAB. Set by a successful POST /auth/logout, cleared by
   the next sign-in (which always stores a new token here). A request that was
   already in flight when the user signed out answers 401 after logout; without
   this it started a refresh with the still-readable `mr_csrf` cookie and got a
   guaranteed 400 (no refresh cookie), logged as a console error. Measured with
   the Today work queue's /doctor/today in flight during "Sign out securely":
   401 /doctor/today → 400 POST /auth/refresh (workspace-auth sign-out spec). */
let signedOutHere = false;

export function rememberCsrfToken(token: string | null | undefined): void {
  if (typeof window === "undefined") return;
  if (token) {
    signedOutHere = false;
    window.sessionStorage.setItem(csrfTokenStorageKey, token);
    return;
  }
  window.sessionStorage.removeItem(csrfTokenStorageKey);
}

function csrfTokenFromCookie(): string | null {
  if (typeof document === "undefined") return null;
  const prefix = `${encodeURIComponent(csrfCookieName)}=`;
  for (const part of document.cookie.split(";")) {
    const cookie = part.trim();
    if (!cookie.startsWith(prefix)) continue;
    try {
      return decodeURIComponent(cookie.slice(prefix.length));
    } catch {
      return null;
    }
  }
  return null;
}

export function apiHeaders(initHeaders: HeadersInit = {}): Headers {
  const headers = new Headers(initHeaders);
  if (!headers.has("Accept")) headers.set("Accept", "application/json");
  if (typeof window !== "undefined" && !headers.has("X-Clinic-Slug")) {
    const clinicSlug = readMigrated(clinicSlugStorageKey);
    if (clinicSlug) headers.set("X-Clinic-Slug", clinicSlug);
  }
  return headers;
}

export function announceSessionEnding(): void {
  if (typeof window === "undefined") return;
  rememberCsrfToken(null);
  window.dispatchEvent(new Event(sessionEndingEvent));
}

export function announcePasswordChangeRequired(): void {
  if (typeof window === "undefined") return;
  window.dispatchEvent(new Event(passwordChangeRequiredEvent));
}

export function announceSpecialtyRequired(): void {
  if (typeof window === "undefined") return;
  window.dispatchEvent(new Event(specialtyRequiredEvent));
}

/**
 * The `code` of a failed response, or null.
 *
 * The API's error envelope is `{success, error: {code, message, ...}}` and the
 * code is the stable part — `error.message` is localised prose and must not be
 * parsed. The body is read from a clone so the caller still owns the original
 * stream and can read it for its own purposes.
 */
export async function apiErrorCode(response: Response): Promise<string | null> {
  try {
    const payload = (await response.clone().json()) as { error?: { code?: unknown } } | null;
    const code = payload?.error?.code;
    return typeof code === "string" ? code : null;
  } catch {
    return null;
  }
}

export function bindSessionEndingAbort(controller: AbortController): () => void {
  if (typeof window === "undefined") return () => undefined;
  const abort = () => controller.abort();
  window.addEventListener(sessionEndingEvent, abort, { once: true });
  return () => window.removeEventListener(sessionEndingEvent, abort);
}

// sessionStorage is deliberately per-tab. A newly opened/restored tab still
// carries the signed, readable double-submit cookie, so recover from it
// instead of making every mutation fail until the user signs in again.
const storedCsrfToken = () => window.sessionStorage.getItem(csrfTokenStorageKey) ?? csrfTokenFromCookie();

/* A 401 on anything but the auth routes first tries ONE refresh of the
   session (POST /auth/refresh reads the httpOnly refresh cookie and is
   CSRF-exempt, backend middleware/csrf.py:46) and, if the server rotates it,
   repeats the request once. Concurrent 401s share one refresh. The web client
   never refreshed, so every session ended hard at access-token expiry,
   mid-generation (480 polls answered 401 in 14 days, prod-facts). */
const NO_REFRESH = /^\/auth\/(refresh|login|logout|workspace-access)/;
let refreshing: Promise<boolean> | null = null;

function refreshSession(): Promise<boolean> {
  if (refreshing) return refreshing;
  /* The CSRF proof is optional on this exempt route, and it is what lets
     another tab's refresh with the same parent token recover the rotation
     instead of reading as token reuse, which revokes the session (backend
     core/refresh_retry.py). */
  const csrfToken = storedCsrfToken();
  /* NO SESSION, NO REFRESH. `mr_csrf` is the readable sibling of the httpOnly
     `mr_rt`: one sign-in sets both, with the same thirty-day lifetime, while
     the access token lasts a day. So its absence does not mean "expired", it
     means no sign-in ever happened in this browser — and a refresh without
     `mr_rt` is a guaranteed 400 MISSING_REFRESH_TOKEN (backend
     api/endpoints/auth.py:1189).

     A signed-out visitor loads a dashboard route, its session probe answers
     401 as designed, and this fired a doomed refresh on every one of them:
     54 of the 61 routes in route-sweep, each with a 400 and a console error.
     Reading the sibling first keeps the case the refresh exists for — an
     access token that expired while `mr_csrf` is still valid still refreshes. */
  if (!csrfToken || signedOutHere) return Promise.resolve(false);
  const headers = apiHeaders({ "Content-Type": "application/json" });
  headers.set("X-CSRF-Token", csrfToken);
  refreshing = fetch(apiUrl("/auth/refresh"), {
    method: "POST",
    credentials: "include",
    cache: "default",
    headers,
    body: "{}",
    // Bounded like every other request: a refresh that never answers must not
    // hold the request behind it, and the poll behind that, forever.
    signal: AbortSignal.timeout(12000),
  })
    .then(async (response) => {
      if (!response.ok) return false;
      try {
        const body = (await response.json()) as { csrf_token?: string | null };
        if (body.csrf_token) rememberCsrfToken(body.csrf_token);
      } catch {
        /* the cookie rotated; a token in the body is optional */
      }
      return true;
    })
    .catch(() => false)
    .finally(() => {
      window.setTimeout(() => {
        refreshing = null;
      }, 0);
    });
  return refreshing;
}

export function apiFetch(path: string, init: RequestInit = {}, timeoutMs = 12000): Promise<Response> {
  const controller = new AbortController();
  const timeout = window.setTimeout(() => controller.abort(), timeoutMs);
  /* THE CALLER'S SIGNAL IS HONOURED. `{...init, signal: controller.signal}`
     silently replaced it, so every AbortController a screen created to cancel
     a request on patient change did nothing: the request ran on, and its late
     answer was installed over the next patient's record (Astra audit
     2026-09-05, P1 — intake-patient-record's chart fetch). The timeout and the
     caller now abort the same request. */
  const callerSignal = init.signal;
  const forwardAbort = () => controller.abort();
  if (callerSignal) {
    if (callerSignal.aborted) controller.abort();
    else callerSignal.addEventListener("abort", forwardAbort, { once: true });
  }
  const headers = apiHeaders(init.headers);
  const method = (init.method ?? "GET").toUpperCase();
  const withCsrf = () => {
    if (safeMethods.has(method)) return;
    const csrfToken = storedCsrfToken();
    if (csrfToken) headers.set("X-CSRF-Token", csrfToken);
  };
  if (!headers.has("X-CSRF-Token")) withCsrf();
  /* THE API IS TOLD WHICH LANGUAGE THE READER CHOSE.

     No Accept-Language was sent, so the browser's own header decided what the
     server said. That was invisible while the server answered in English
     whatever it was asked; the moment /doctor/today and the MDT labels began
     honouring the header, a doctor whose Chrome reports ru-RU but who had
     selected Uzbek read Russian alert text on an Uzbek screen:

       /dashboard/today (uz)  "Сегодня нет записанных показателей"
       /dashboard/mdt   (uz)  "Пациент #2"

     The application owns an explicit language selector, so the browser's
     preference is not the answer to which language the user asked for.
     documentElement.lang is what applyDocumentLang() already wrote for the
     chosen locale, which is also what the page is rendered in, so the request
     and the screen cannot disagree. A caller that sets the header itself is
     left alone. */
  if (!headers.has("Accept-Language")) {
    const chosen = typeof document !== "undefined" ? document.documentElement.lang : "";
    if (chosen) headers.set("Accept-Language", chosen);
  }
  /* A request body is resent as given: every caller passes a string or a
     FormData, both of which can be sent twice. */
  const send = () =>
    fetch(apiUrl(path), {
      ...init,
      credentials: init.credentials ?? "include",
      /* THE SERVER OWNS FRESHNESS; THE BROWSER KEEPS ITS PREFLIGHTS (S12).
         Every API response states its own policy (host security_headers:
         `private, no-store` unless the route chose `private, no-cache` with
         an ETag), so nothing stale is ever served from the HTTP cache. A
         request-side `no-store` or `no-cache` added nothing to that, and made
         Chrome bypass its CORS preflight cache: measured on staging
         2026-10-11, 3 fetches of /auth/me cost 3 OPTIONS + 3 GET with
         no-store or no-cache and 0 OPTIONS + 3 GET with default
         (staging-probes/S12/before.txt: every GET of today, patients, inbox
         and composer preflighted). */
      cache: init.cache ?? "default",
      headers,
      signal: controller.signal,
    });

  return send()
    .then(async (first) => {
      let response = first;
      if (/^\/auth\/logout/.test(path) && response.ok) {
        signedOutHere = true;
        rememberCsrfToken(null);
        /* The next account in this tab must not be handed this doctor's
           unsent clinical text (N4 / EX-1): every sign-out reaches here. */
        clearClinicalDrafts();
      }
      if (response.status === 401 && !NO_REFRESH.test(path) && (await refreshSession())) {
        withCsrf(); // the refresh may have rotated the double-submit token
        response = await send();
      }
      // A 401 is an authority decision for the whole mounted workspace, not a
      // local form error. Broadcasting it here prevents mutation panels from
      // remaining writable with an expired token while each panel invents a
      // different (and usually misleading) error message.
      if (response.status === 401) announceSessionEnding();
      /* A forced password change is the same kind of decision: it applies to
         the whole session, not to the panel that happened to ask first. Read
         the code rather than assuming, because an ordinary authorisation 403
         must keep producing the restricted panel. */
      else if (response.status === 403 && (await apiErrorCode(response)) === "PASSWORD_CHANGE_REQUIRED") {
        announcePasswordChangeRequired();
      } else if (response.status === 428 && (await apiErrorCode(response)) === "SPECIALTY_REQUIRED") {
        announceSpecialtyRequired();
      }
      return response;
    })
    .finally(() => {
      window.clearTimeout(timeout);
      /* A long-lived caller signal (one controller per screen, many requests)
         would otherwise keep one listener per completed request — measured
         three after three requests (Astra challenge 2026-09-05). */
      callerSignal?.removeEventListener("abort", forwardAbort);
    });
}
