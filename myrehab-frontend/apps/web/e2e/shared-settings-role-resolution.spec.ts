/* NAV-105 / PAGE-053: /dashboard/settings resolves its content from the
 * authenticated role, through the same alias registry as the navigation shell.
 *
 * Boundary-mocked (session-context and the account endpoints are fulfilled at the
 * network edge) so every role and alias can be driven without seven live
 * accounts; the live, unmocked role pass is clinic-membership-lifecycle.spec.ts
 * and the evidence walker. What the mocks cannot hide: the component tree that
 * renders for each role.
 *
 * Defects this pins:
 *   - `physician` reached DoctorSettingsGate, which compared the raw role to
 *     "doctor" and answered "forbidden" to a doctor;
 *   - no non-doctor workspace could see or end its own sessions;
 *   - the session list printed the backend identifier "password" in every
 *     language, and signing a session out reported "Preference saved.".
 *
 * Settings is a tabbed page (2026-09-25): Profile · Clinic · Notifications ·
 * Appearance · Security for a doctor, Profile · Appearance · Security for the
 * other workspaces. Each assertion opens the tab its content lives in. */
import { expect, test, type Page } from "@playwright/test";

const basePath = process.env.NEXT_PUBLIC_BASE_PATH ?? "";

const sessions = {
  active_count: 2,
  sessions: [
    { id: 41, is_active: true, is_current: true, device_info: "password | Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/152.0.0.0 Safari/537.36", last_seen_at: "2026-09-17T09:40:00Z" },
    { id: 42, is_active: true, is_current: false, device_info: "workspace:clinic_admin | Mozilla/5.0 (Windows NT 10.0) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/151.0 Safari/537.36 Edg/151.0", last_seen_at: "2026-09-16T18:05:00Z" },
  ],
};

/** A settings tab by its name (its accessible name also carries the hint line). */
const openTab = (page: Page, name: string) => page.getByRole("tab", { name: new RegExp(`^${name}`) }).click();

async function mockAccount(page: Page, role: string, onRevoke?: (path: string) => void) {
  await page.addInitScript(() => localStorage.setItem("uzcure.lang", "en"));
  await page.route("**/api/**", async (route) => {
    const request = route.request();
    const path = new URL(request.url()).pathname.replace(/^.*\/api/, "");
    if (path === "/auth/session-context") return route.fulfill({ json: { authenticated: true, role, user_id: 91, current_clinic_slug: "default", workspace_session: false, specialty_required: false } });
    if (path === "/auth/me") return route.fulfill({ json: { id: 91, role, full_name: "O4 Gulnora Saidakbarovna Mirzaahmedova-Yusupova", phone: "+998907740499", phone_verified: true, onboarding_completed: true, current_clinic_id: 1, current_clinic_name: "Toshkent shahar 3-son koʻp tarmoqli klinikasi", has_clinic_access: true, is_doctor_verified: true } });
    if (path === "/auth/sessions" && request.method() === "GET") return route.fulfill({ json: sessions });
    if (path.startsWith("/auth/sessions/") && request.method() === "DELETE") { onRevoke?.(path); return route.fulfill({ status: 204, body: "" }); }
    if (path === "/notifications/preferences") return route.fulfill({ json: { push_enabled: true, task_reminders: true, doctor_messages: true, push_token_linked: false, tier1_enabled: true, tier2_enabled: true, tier3_enabled: true, tier4_enabled: true, digest_morning_time: "09:00", digest_evening_time: "18:00", mute_news: false, mute_clinical_cases: true, mute_eb_digest: false, mute_documentation: false, mute_expiration: false, quiet_hours_start: null, quiet_hours_end: null, daily_push_cap: 15 } });
    if (path === "/doctors/join-requests") return route.fulfill({ json: { requests: [{ id: 5, clinic_id: 1, clinic_name: "Default Clinic", status: "active", initiated_by: "admin" }], total: 1 } });
    if (path === "/doctors/clinics") return route.fulfill({ json: { clinics: [], total: 0 } });
    return route.fulfill({ json: {} });
  });
}

for (const role of ["doctor", "physician"]) {
  test(`${role} reaches doctor settings, with clinic memberships and learning digest preferences`, async ({ page }) => {
    await mockAccount(page, role);
    await page.goto(`${basePath}/dashboard/settings`, { waitUntil: "domcontentloaded" });
    await expect(page.getByText("Doctor settings", { exact: true })).toBeVisible();
    await openTab(page, "Clinic");
    await expect(page.getByRole("heading", { name: "Member of 1" })).toBeVisible();
    await openTab(page, "Notifications");
    const learning = page.locator("article").filter({ has: page.getByRole("heading", { name: "Learning in your digest" }) });
    await expect(learning.getByLabel("News")).toBeChecked();
    // mute_clinical_cases: true is shown as the clinical-cases switch being OFF.
    await expect(learning.getByLabel("Clinical cases")).not.toBeChecked();
    await openTab(page, "Security");
    await expect(page.locator("[data-session-row]").filter({ hasText: "Password sign-in · Chrome" })).toContainText("Current");
  });
}

for (const [role, workspace] of [
  ["admin", "System administration"],
  ["system_admin", "System administration"],
  ["clinic_admin", "Clinic management"],
  ["nurse", "Shifts & visits"],
  ["gp", "Family practice"],
  ["caregiver", "Care circle"],
] as const) {
  test(`${role} gets workspace account settings, never doctor settings`, async ({ page }) => {
    const revoked: string[] = [];
    await mockAccount(page, role, (path) => revoked.push(path));
    await page.goto(`${basePath}/dashboard/settings`, { waitUntil: "domcontentloaded" });
    await expect(page.getByRole("heading", { name: `Preferences for ${workspace}` })).toBeVisible();
    await expect(page.getByRole("heading", { name: "O4 Gulnora Saidakbarovna Mirzaahmedova-Yusupova" })).toBeVisible();
    const main = page.locator("main");
    await expect(main).not.toContainText(/Doctor settings|Quiet hours|Learning in your digest|Clinic memberships|Morning digest/);

    /* Sessions: readable labels, and ending one says what happened. */
    await openTab(page, "Security");
    await expect(page.locator("[data-session-row]").filter({ hasText: "Password sign-in · Chrome" })).toContainText("Current");
    await expect(page.getByText("Workspace · Clinic admin · Edge")).toBeVisible();
    await expect(main).not.toContainText(/password ·/);
    await page.locator("[data-session-row]").filter({ hasText: "Edge" }).getByRole("button", { name: "Log out" }).click();
    await page.getByRole("dialog", { name: "Sign this session out?" }).getByRole("button", { name: "Log out" }).click();
    const sessionsCard = page.locator('[aria-labelledby="account-sessions-title"]');
    await expect(sessionsCard.getByRole("status")).toHaveText("That session was signed out.");
    expect(revoked).toEqual(["/auth/sessions/42"]);
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= document.documentElement.clientWidth)).toBe(true);
  });
}

test("caregiver workspace name in Russian comes from the shared workspace label registry", async ({ page }) => {
  await mockAccount(page, "caregiver");
  await page.addInitScript(() => localStorage.setItem("uzcure.lang", "ru"));
  await page.goto(`${basePath}/dashboard/settings`, { waitUntil: "domcontentloaded" });
  const heading = page.locator("#workspace-settings-title");
  await expect(heading).toBeVisible();
  await expect(heading).not.toContainText(/caregiver|Care circle/i);
});
