import { expect, test } from "@playwright/test";

const basePath = process.env.NEXT_PUBLIC_BASE_PATH ?? "";

test.beforeEach(async ({ page }) => {
  let managedActive = true;
  await page.route("**/api/**", async (route) => {
    const request = route.request();
    const url = new URL(request.url());
    if (url.pathname.endsWith("/auth/session-context")) {
      await route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify({ user_id: 7, role: "admin", full_name: "Current Admin" }) });
      return;
    }
    if (url.pathname.endsWith("/admin/users/management")) {
      const rows = [
        { id: 7, full_name: "Current Admin", phone: "+998900000007", role: "admin", status: "active", is_active: true },
        { id: 12, full_name: "Managed Doctor", phone: "+998900000012", role: "doctor", status: managedActive ? "active" : "suspended", is_active: managedActive },
      ];
      await route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify({ summary: { total_users: 2, active_users: managedActive ? 2 : 1, invited_users: 0, suspended_users: managedActive ? 0 : 1 }, users: rows, pagination: { total: 2, page: 1, limit: 25, total_pages: 1 } }) });
      return;
    }
    if (url.pathname.endsWith("/admin/users/12") && request.method() === "PATCH") {
      managedActive = (request.postDataJSON() as { is_active: boolean }).is_active;
      await route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify({ id: 12, is_active: managedActive }) });
      return;
    }
    await route.fulfill({ status: 200, contentType: "application/json", body: "{}" });
  });
});

test("admin filters users and confirms a reversible account state change", async ({ page }) => {
  const managementRequests: string[] = [];
  page.on("request", (request) => {
    if (request.url().includes("/admin/users/management")) managementRequests.push(request.url());
  });
  await page.goto(`${basePath}/dashboard/admin-users-mgmt`, { waitUntil: "domcontentloaded" });

  const currentRow = page.getByRole("row", { name: "Current Admin" });
  await expect(currentRow.getByRole("button", { name: "Deactivate" })).toBeDisabled();
  await expect(currentRow).toContainText("You");

  await page.getByRole("searchbox", { name: "Exact name, phone, or ID" }).fill("Managed Doctor");
  await page.getByRole("button", { name: "Search", exact: true }).click();
  await expect.poll(() => managementRequests.some((url) => url.includes("search=Managed+Doctor"))).toBe(true);

  const managedRow = page.getByRole("row", { name: "Managed Doctor" });
  await managedRow.getByRole("button", { name: "Deactivate" }).click();
  const dialog = page.getByRole("dialog", { name: "Deactivate this user?" });
  await expect(dialog).toBeVisible();
  await dialog.getByRole("button", { name: "Confirm" }).click();
  await expect(page.locator("[data-admin-notice]")).toHaveText("The user account was deactivated.");
  await expect(page.getByRole("row", { name: "Managed Doctor" }).getByRole("button", { name: "Reactivate" })).toBeVisible();
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= document.documentElement.clientWidth)).toBe(true);
});

for (const [code, searchLabel] of [
  ["uz", "Aniq ism, telefon yoki ID"],
  ["uz-Cyrl", "Аниқ исм, телефон ёки ID"],
  ["ru", "Точное имя, телефон или ID"],
] as const) {
  test(`user management controls are localized in ${code}`, async ({ page }) => {
    await page.addInitScript((locale) => localStorage.setItem("myrehab_lang", locale), code);
    await page.goto(`${basePath}/dashboard/admin-users-mgmt`, { waitUntil: "domcontentloaded" });
    await expect(page.getByRole("searchbox", { name: searchLabel })).toBeVisible();
    await expect(page.locator("html")).toHaveAttribute("lang", code);
  });
}

test("the deactivate confirmation opens focused on Cancel, not on the destructive action", async ({ page }) => {
  await page.goto(`${basePath}/dashboard/admin-users-mgmt`, { waitUntil: "domcontentloaded" });
  await page.getByRole("row", { name: "Managed Doctor" }).getByRole("button", { name: "Deactivate" }).click();
  const dialog = page.getByRole("dialog", { name: "Deactivate this user?" });
  await expect(dialog).toBeVisible();
  await expect(dialog.getByRole("button", { name: "Cancel" })).toBeFocused();
  await expect(dialog.getByRole("button", { name: "Confirm" })).not.toBeFocused();
});
