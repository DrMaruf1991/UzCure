import type { Page } from "@playwright/test";
import fs from "node:fs";
import path from "node:path";

export type LocaleCode = "en" | "ru" | "uz" | "uz-Cyrl";

export const LOCALES: LocaleCode[] = ["en", "ru", "uz", "uz-Cyrl"];

/** Doctor nav destinations from src/components/uz/nav.ts (doctorNav), plus a
 *  contextual Patient 360 open. `route` is relative; `needsPatientId` marks
 *  the one route that requires a real id captured from the live patients list. */
export const DOCTOR_PAGES: { key: string; route: string; needsPatientId?: boolean }[] = [
  { key: "today", route: "/dashboard/today" },
  { key: "patients", route: "/dashboard/patients" },
  { key: "composer", route: "/dashboard/composer" }, // New Plan screen 1
  { key: "monitoring", route: "/dashboard/monitoring" },
  { key: "inbox", route: "/dashboard/inbox" },
  { key: "mdt", route: "/dashboard/mdt" },
  { key: "news", route: "/dashboard/news" }, // MyHub
  { key: "audit", route: "/dashboard/audit" },
  { key: "patient-chart", route: "/dashboard/patient-chart", needsPatientId: true }, // Patient 360
  { key: "settings", route: "/dashboard/settings" },
];

/** Contract destinations (mandate doctor page list) that have NO corresponding
 *  route anywhere in src/app or src/components/uz/nav.ts as of this build.
 *  Confirmed by grep across src/app + src/components for earnings/subscription/billing
 *  (2026-09-13): only price-DISPLAY components exist (plan-price.tsx, news gate paywall
 *  copy) — there is no /dashboard/earnings, /dashboard/subscriptions, or /dashboard/billing
 *  route, no nav entry, and no page.tsx under src/app/dashboard for any of those names. */
export const MISSING_DOCTOR_ROUTES = [
  { destination: "Earnings", note: "No /dashboard/earnings route or nav item exists in doctorNav (nav.ts) or src/app/dashboard." },
  { destination: "Subscriptions", note: "No /dashboard/subscriptions route or nav item exists; only plan-price.tsx (patient-facing price display) and doctor-news-gate.tsx (MyHub paywall copy) reference pricing." },
];

export type Profile = {
  name: string;
  width: number;
  height: number;
  deviceScaleFactor: number;
  cpuThrottle?: number; // CDP Emulation.setCPUThrottlingRate
  category: "100pct" | "scaled" | "chromebook";
};

function scaled(physicalW: number, physicalH: number, scale: number): { w: number; h: number } {
  return { w: Math.round(physicalW / scale), h: Math.round(physicalH / scale) };
}

export const PROFILES: Profile[] = [
  { name: "1366x768@100", width: 1366, height: 768, deviceScaleFactor: 1, category: "100pct" },
  { name: "1440x900@100", width: 1440, height: 900, deviceScaleFactor: 1, category: "100pct" },
  { name: "1536x864@100", width: 1536, height: 864, deviceScaleFactor: 1, category: "100pct" },
  { name: "1600x900@100", width: 1600, height: 900, deviceScaleFactor: 1, category: "100pct" },
  { name: "1920x1080@100", width: 1920, height: 1080, deviceScaleFactor: 1, category: "100pct" },
  ...([1366, 1536, 1920] as const).flatMap((physW) => {
    const physH = physW === 1366 ? 768 : physW === 1536 ? 864 : 1080;
    return [1.25, 1.5].map((scale) => {
      const { w, h } = scaled(physW, physH, scale);
      return {
        name: `${physW}x${physH}@${Math.round(scale * 100)}`,
        width: w,
        height: h,
        deviceScaleFactor: scale,
        category: "scaled" as const,
      };
    });
  }),
  { name: "1366x768@100-cpu4x", width: 1366, height: 768, deviceScaleFactor: 1, cpuThrottle: 4, category: "chromebook" },
];

export function profilesByNames(names: string[]): Profile[] {
  return PROFILES.filter((p) => names.includes(p.name));
}

/* NO SIGN-IN HELPER, BY CONTRACT.
 *
 * A LIVE-READ run aborts every non-GET request to the live site
 * (e2e/support/production-barrier.ts, guardLiveReadOnly), including a sign-in
 * POST, so a probe that signed itself in could never run. The doctor session is
 * exported once by the integrator and named in UZCURE_LIVE_READ_SESSION_DOCTOR
 * (optionally per locale, e.g. UZCURE_LIVE_READ_SESSION_DOCTOR_UZ_CYRL); the
 * suite only reads it via liveReadSession(). Do not reintroduce
 * loginDoctor()/loginDoctorForLanguage() here. */

export async function setLocale(page: Page, lang: LocaleCode) {
  await page.addInitScript((code) => localStorage.setItem("myrehab_lang", code), lang);
}

export async function waitForMainReady(page: Page) {
  await page.waitForFunction(() => !document.querySelector('main [aria-busy="true"], main[aria-busy="true"]'), null, { timeout: 30_000 }).catch(() => {});
  await page.locator("main").first().waitFor({ state: "visible", timeout: 15_000 }).catch(() => {});
}

/* A credentialed cross-origin fetch needs a real page origin. Called before any
   navigation the page is still about:blank, whose origin is opaque: the browser
   sends `Origin: null`, the API cannot echo it back, and the fetch rejects with
   "TypeError: Failed to fetch" -- killing the whole locale rather than returning
   null. The helper now guarantees its own precondition instead of depending on a
   navigation the caller happens not to have made yet.

   The endpoint was also wrong for the subject that uses it. Measured on staging
   (00ceb1a7 / 4ec827f7) with a doctor session:
     GET /patients/?limit=5      -> 404 Not Found      (what this helper asked)
     GET /patients?limit=5       -> 403 patient access required
     GET /doctor/patients?limit=5-> 200 {"patients":[{"patient_id":1,...}]}
   A 404 is not ok, so the old code returned null and every needsPatientId page
   was recorded as "no live patient id available" -- the patient chart was never
   measured, and nothing in the run said so out loud. The list key `patients` was
   not among the shapes unwrapped either, so the endpoint fix alone was not
   enough. */
export async function fetchFirstPatientId(page: Page, apiBase: string): Promise<string | null> {
  if ((await page.evaluate(() => location.origin)) === "null") {
    await page.goto("/", { waitUntil: "domcontentloaded" });
  }
  const info = await page.evaluate(async (endpoint) => {
    const r = await fetch(`${endpoint}/doctor/patients?limit=5`, { credentials: "include" });
    if (!r.ok) return null;
    const j = await r.json().catch(() => null);
    const list = j?.patients ?? j?.items ?? j?.results ?? j?.data ?? (Array.isArray(j) ? j : []);
    return list?.[0]?.patient_id ?? list?.[0]?.id ?? null;
  }, apiBase);
  return info ? String(info) : null;
}

export function appendJsonl(filePath: string, record: unknown) {
  fs.mkdirSync(path.dirname(filePath), { recursive: true });
  fs.appendFileSync(filePath, JSON.stringify(record) + "\n", "utf8");
}

export function sleep(ms: number) {
  return new Promise((resolve) => setTimeout(resolve, ms));
}
