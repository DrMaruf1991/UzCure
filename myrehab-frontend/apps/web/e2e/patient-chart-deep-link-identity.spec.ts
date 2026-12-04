import { expect, test, type Page } from "@playwright/test";
import { requireApiBase } from "./support/production-barrier";

import { workspaceContext } from "./support/workspace-session";

const apiBase = requireApiBase();
const basePath = process.env.NEXT_PUBLIC_BASE_PATH ?? "";

/**
 * FLOW-016 — Patient chart deep link keeps one patient identity.
 *
 * Roster (/dashboard/patients) → Patient 360 by patient_id → contextual
 * conversation (/dashboard/inbox?patient_id=) → browser Back → reload. At every
 * step the screen names the same patient, measured structurally: the chart
 * header's "ID" value, and the selected conversation heading. Read-only.
 * NAV-104: /dashboard/patient-chart stays the Patient 360 path.
 */
async function chartPatientId(page: Page): Promise<string | null> {
  return page.evaluate(() => {
    const term = [...document.querySelectorAll("main [data-fact-label]")].find((dt) => dt.textContent?.trim() === "ID");
    return term?.nextElementSibling?.textContent?.trim() ?? null;
  });
}

test("roster → chart → conversation → Back → reload keeps the same patient", async ({ browser }) => {
  test.setTimeout(90_000);
  const context = await workspaceContext(browser, "doctor", apiBase, basePath, "en");
  try {
    const page = await context.newPage();
    await page.setViewportSize({ width: 1366, height: 768 });
    await page.goto(`${basePath}/dashboard/patients`, { waitUntil: "domcontentloaded" });
    const links = page.locator('main a[href*="/dashboard/patient-chart?patient_id="]');
    await expect(links.first()).toBeVisible({ timeout: 20_000 });
    // The LAST roster row, so the test does not pass merely by landing on the first patient.
    const href = (await links.last().getAttribute("href"))!;
    const patientId = new URL(href, "http://x.invalid").searchParams.get("patient_id")!;
    await links.last().click();

    await expect(page).toHaveURL(new RegExp(`/dashboard/patient-chart\\?patient_id=${patientId}$`));
    await expect.poll(() => chartPatientId(page), { timeout: 20_000 }).toBe(patientId);

    // Contextual action bound to the same patient.
    const message = page.getByRole("link", { name: "Message patient" });
    await expect(message).toHaveAttribute("href", `/dashboard/inbox?patient_id=${patientId}`);
    const conversations = page.waitForResponse((r) => r.url().endsWith("/messages/conversations"));
    await message.click();
    await expect(page).toHaveURL(new RegExp(`/dashboard/inbox\\?patient_id=${patientId}$`));
    const rows = (await (await conversations).json()) as Array<{ patient_id: number; patient_name: string }>;
    const name = rows.find((row) => String(row.patient_id) === patientId)?.patient_name;
    expect(name, "the roster patient must have a conversation row").toBeTruthy();
    await expect(page.locator("main").getByRole("heading", { level: 3, name: name! })).toBeVisible({ timeout: 20_000 });

    await page.goBack();
    await expect(page).toHaveURL(new RegExp(`/dashboard/patient-chart\\?patient_id=${patientId}$`));
    await expect.poll(() => chartPatientId(page), { timeout: 20_000 }).toBe(patientId);

    await page.reload({ waitUntil: "domcontentloaded" });
    await expect.poll(() => chartPatientId(page), { timeout: 20_000 }).toBe(patientId);
  } finally {
    await context.close();
  }
});

test("an unassigned or invalid patient_id never renders a chart", async ({ browser }) => {
  const context = await workspaceContext(browser, "doctor", apiBase, basePath, "en");
  try {
    const page = await context.newPage();
    for (const id of ["999999", "abc", "-1"]) {
      await page.goto(`${basePath}/dashboard/patient-chart?patient_id=${id}`, { waitUntil: "domcontentloaded" });
      await expect(page.getByRole("heading", { level: 1 })).toBeVisible({ timeout: 20_000 });
      await page.waitForTimeout(1_500);
      expect(await chartPatientId(page), `patient_id=${id} rendered a chart`).toBeNull();
    }
  } finally {
    await context.close();
  }
});
