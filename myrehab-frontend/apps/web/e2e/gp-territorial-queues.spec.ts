import { expect, test, type Page } from "@playwright/test";

const apiBase = (process.env.NEXT_PUBLIC_API_BASE_URL ?? "http://127.0.0.1:8000/api").replace(/\/$/, "");
/* The queue page's list card is titled by its queue (the name the queue navigation
   used to lead here); an empty queue says so inside that card. The page purpose is
   the card's description line, no longer a separate "What this page shows" card. */
const localeHeadings = [
  { code: "en", queue: /^(Nobody in this queue\.|Hospital to home)$/ },
  { code: "uz", queue: /^(Bu navbatda hech kim yoʻq\.|Shifoxonadan uyga)$/ },
  { code: "uz-Cyrl", queue: /^(Бу навбатда ҳеч ким йўқ\.|Шифохонадан уйга)$/ },
  { code: "ru", queue: /^(В этой очереди никого нет\.|Из больницы домой)$/ },
] as const;

async function openWorkspace(page: Page, role: "gp" | "doctor") {
  await page.goto("/login", { waitUntil: "domcontentloaded" });
  const status = await page.evaluate(async ({ endpoint, requestedRole }) => {
    const response = await fetch(`${endpoint}/auth/workspace-access`, {
      method: "POST",
      credentials: "include",
      headers: { "Content-Type": "application/json", Accept: "application/json" },
      body: JSON.stringify({ role: requestedRole }),
    });
    return response.status;
  }, { endpoint: apiBase, requestedRole: role });
  expect(status).toBe(200);
}

async function queueStatus(page: Page, queue: "handover" | "follow_up") {
  return page.evaluate(async ({ endpoint, queueName }) => {
    const response = await fetch(`${endpoint}/territory/queues/${queueName}`, {
      credentials: "include",
      headers: { Accept: "application/json" },
    });
    return response.status;
  }, { endpoint: apiBase, queueName: queue });
}

test("GP handover and follow-up routes use real authorised territorial queues", async ({ page }) => {
  await openWorkspace(page, "gp");

  expect(await queueStatus(page, "handover")).toBe(200);
  await page.goto("/dashboard/gp-returning-home", { waitUntil: "domcontentloaded" });
  await expect(page.getByRole("heading", { name: "No data is available yet" })).toHaveCount(0);
  await expect(page.getByRole("heading", { level: 2, name: /^(Nobody in this queue\.|Hospital to home)$/ }).first()).toBeVisible();
  // A queue page never claims the whole caseload is empty (it filters that caseload).
  await expect(page.getByRole("heading", { name: "No active territorial assignments" })).toHaveCount(0);

  expect(await queueStatus(page, "follow_up")).toBe(200);
  await page.goto("/dashboard/gp-follow-ups", { waitUntil: "domcontentloaded" });
  await expect(page.getByRole("heading", { name: "No data is available yet" })).toHaveCount(0);
  await expect(page.getByRole("heading", { level: 2, name: /^(Nobody in this queue\.|Follow-up)$/ }).first()).toBeVisible();
  // A queue page never claims the whole caseload is empty (it filters that caseload).
  await expect(page.getByRole("heading", { name: "No active territorial assignments" })).toHaveCount(0);
});

test("GP territorial route is rendered from all four governed locale corpora", async ({ page }) => {
  await openWorkspace(page, "gp");
  for (const locale of localeHeadings) {
    await page.evaluate(code => localStorage.setItem("myrehab_lang", code), locale.code);
    await page.goto("/dashboard/gp-returning-home", { waitUntil: "domcontentloaded" });
    await expect(page.locator("html")).toHaveAttribute("lang", locale.code);
    await expect(page.getByRole("heading", { level: 2, name: locale.queue }).first()).toBeVisible();
    if (locale.code !== "en") {
      await expect(page.getByRole("heading", { name: "Hospital to home" })).toHaveCount(0);
      await expect(page.getByRole("heading", { name: "No data is available yet" })).toHaveCount(0);
    }
  }
});

test("specialist doctor cannot read GP territorial queues", async ({ page }) => {
  await openWorkspace(page, "doctor");
  expect(await queueStatus(page, "handover")).toBe(403);
  expect(await queueStatus(page, "follow_up")).toBe(403);
});
