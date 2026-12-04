import { expect, test } from "@playwright/test";

const roleRoutes = [
  ["doctor", "/dashboard/today"],
  ["patient", "/dashboard/patient-today"],
  ["nurse", "/dashboard/nurse"],
  ["caregiver", "/dashboard/caregiver"],
  ["clinic_admin", "/dashboard/clinic"],
  ["gp", "/dashboard/gp-today"],
  ["system_admin", "/dashboard/admin"],
];

for (const [role, route] of roleRoutes) {
  test(`routes ${role} to its workspace`, async ({ page }) => {
    test.skip(Boolean(process.env.NEXT_PUBLIC_BASE_PATH), "Role routing is asserted against the root deployment path");
    await page.route("**/api/auth/session-context", async (routeRequest) => {
      await routeRequest.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({ authenticated: true, role }),
      });
    });
    await page.goto("/dashboard");
    await expect(page).toHaveURL(new RegExp(`${route.replaceAll("/", "\\/")}$`));
  });
}

test("login form never uses a credential-bearing GET fallback", async ({ page }) => {
  test.skip(Boolean(process.env.NEXT_PUBLIC_BASE_PATH), "Login fallback is asserted against the root deployment path");
  await page.goto("/login");
  await expect(page.locator("form")).toHaveAttribute("method", "post");
  await expect(page.locator("form")).toHaveAttribute("action", "/login");
  await expect(page.locator("form")).not.toHaveAttribute("novalidate", "");
});
