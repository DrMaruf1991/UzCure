/**
 * ENTERING A PASSWORDLESS WORKSPACE, IN ONE PLACE.
 *
 * Six specs each wrote out the sign-in page's own steps ("open the Explore
 * all six workspaces dialog, click a role"). The sign-in page was rebuilt from
 * the approved redesign (42e957da, 2026-09-23): the workspaces are offered
 * inline in one named group, and every one of those specs broke at once.
 * Specs enter a workspace through this helper; the sign-in page's shape is
 * written down here and nowhere else.
 */
import { expect, type Page } from "@playwright/test";

export type WorkspaceRole = "doctor" | "gp" | "clinic_admin" | "nurse" | "patient" | "caregiver" | "system_admin";

const basePath = process.env.NEXT_PUBLIC_BASE_PATH ?? "";

/** Open /login and enter `role`'s passwordless workspace; resolves once the
 *  browser has left the sign-in page for `destination` (a path regex). */
export async function enterWorkspace(page: Page, role: WorkspaceRole, destination: RegExp) {
  await page.goto(`${basePath}/login`, { waitUntil: "domcontentloaded" });
  const entry = page.locator(`[data-workspace-roles] [data-workspace-role="${role}"]`);
  await expect(entry).toBeEnabled();
  await entry.click();
  await expect(page).toHaveURL(destination);
}
