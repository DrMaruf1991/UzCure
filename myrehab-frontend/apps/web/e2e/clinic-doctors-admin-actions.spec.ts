import { expect, test } from "@playwright/test";

import { optionCount } from "./support/kit-select";
import { enterWorkspace } from "./support/workspace-entry";

/**
 * The clinic administrator's doctor screen offers the actions the role exists
 * for.
 *
 * Before this screen the route rendered a read-only table, so a clinic
 * administrator could see their doctors and do nothing with them: enrolling a
 * doctor, handing over sign-in details, setting a specialty, checking a licence
 * and reissuing a lost password all had to happen outside the product. This
 * asserts the actions are present and reachable, in every language, and that
 * the screen states the rule the backend enforces — an unverified doctor cannot
 * take patients.
 *
 * It uses the passwordless clinic-administrator workspace, the same entry the
 * other clinic contracts use, so it needs no stored credentials.
 */

const basePath = process.env.NEXT_PUBLIC_BASE_PATH ?? "";

async function openClinicDoctors(page: import("@playwright/test").Page) {
  await enterWorkspace(page, "clinic_admin", new RegExp(`${basePath}/dashboard/clinic`));
  await page.goto(`${basePath}/dashboard/clinic-doctors`, { waitUntil: "domcontentloaded" });
}

test("a clinic administrator can reach every doctor action", async ({ page }) => {
  await openClinicDoctors(page);

  // The enrolment entry point, and the rule the screen has to teach: a doctor
  // added here starts unverified and cannot be given patients.
  const add = page.getByRole("button", { name: "Add a doctor" });
  await expect(add).toBeVisible();
  await expect(page.getByText(/starts unverified/i)).toBeVisible();

  await add.click();
  const dialog = page.getByRole("dialog", { name: "Add a doctor to this clinic" });
  await expect(dialog).toBeVisible();
  await expect(dialog.getByLabel("Full name")).toBeVisible();
  await expect(dialog.getByLabel("Phone")).toBeVisible();

  /* The picker offers the backend vocabulary with its practitioner titles
     (ADD-SPEC-001/006: GET /api/eb-feed/specialties, 55 keys at backend
     bf9f9cb0), not the 28 field names that were baked into the build. */
  const specialty = dialog.getByLabel("Specialty (optional)");
  await expect(specialty).toBeVisible();
  /* The picker is the kit Select (a Base UI listbox with a search field), so
     its options are counted open, not as native <option>s. */
  await expect.poll(() => optionCount(specialty), { message: "vocabulary plus 'Set it later'" }).toBeGreaterThan(29);
  await specialty.click();
  await expect(page.getByRole("option", { name: "Cardiologist", exact: true })).toHaveCount(1);
  await page.keyboard.press("Escape");
  // The key itself must never reach the reader.
  await expect(dialog).not.toContainText("emergency_medicine");

  // A password is issued once and the screen says so before it is issued.
  await expect(dialog.getByText(/issued once/i)).toBeVisible();
});

test("the doctor roster states verification and specialty standing", async ({ page }) => {
  await openClinicDoctors(page);

  /* "Specialty status" is deliberately NOT a column: GET /clinic/doctors does
     not carry specialty_status — the backend note puts it on the per-doctor
     endpoint — so a column for it could only ever have rendered a dash. It is
     read on demand, in the dialog where the administrator decides. */
  for (const heading of ["Specialty", "Change requested", "Verified", "Actions"]) {
    await expect(page.getByRole("columnheader", { name: heading, exact: true })).toBeVisible();
  }

  // Whatever the clinic holds, no cell may print a backend key.
  await expect(page.locator("main")).not.toContainText(/[a-z]+_[a-z]+/);

  /* ADD-SPEC-010: the specialty is the system administrator's decision. The
     clinic administrator reads it; no assign or review control remains. */
  await expect(page.getByRole("button", { name: "Review change" })).toHaveCount(0);
  /* The quieter row actions (specialty, password, removal) live in the row's
     menu since the 2026-09-25 rebuild; "Verify" stays in the row. */
  await page.getByRole("button", { name: /^More actions/ }).first().click();
  await page.getByRole("menuitem", { name: "Specialty", exact: true }).click();
  const dialog = page.getByRole("dialog", { name: "Specialty" });
  await expect(dialog).toContainText("confirmed by the system administrator");
  // Read only: no field to edit and nothing to submit.
  await expect(dialog.locator("input, select, textarea")).toHaveCount(0);
  await expect(dialog.locator('button[type="submit"]')).toHaveCount(0);
});

test("the doctor actions are localized, not English behind a translated shell", async ({ page }) => {
  await openClinicDoctors(page);

  const cases = [
    ["uz", "Shifokor qoʻshish"],
    ["ru", "Добавить врача"],
    ["uz-Cyrl", "Шифокор қўшиш"],
  ] as const;

  for (const [locale, addLabel] of cases) {
    await page.evaluate((value) => localStorage.setItem("myrehab_lang", value), locale);
    await page.reload({ waitUntil: "domcontentloaded" });
    await expect(page.locator("html")).toHaveAttribute("lang", locale);
    await expect(page.getByRole("button", { name: addLabel })).toBeVisible();
  }
});
