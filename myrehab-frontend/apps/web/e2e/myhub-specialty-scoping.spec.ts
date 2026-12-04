/* PAGE-034 / PRODUCT-001 / ADD-SPEC-003..005: MyHub never presents content as
 * personalised to a specialty the platform does not hold, and never turns a
 * refused or failed section into "nothing published".
 *
 * Boundary-mocked with the answers measured on 127.0.0.1:8123 on 17 September
 * 2026 (evidence/opus-4/api/calls.jsonl): a placeholder doctor gets
 * `specialty: null, specialty_status: "unconfirmed"` and 409
 * verified_specialty_required from clinical-cases and cme/events; a verified
 * neurologist gets 200 [] everywhere. Live pass: the evidence walker. */
import { expect, test, type Page } from "@playwright/test";

const basePath = process.env.NEXT_PUBLIC_BASE_PATH ?? "";
const refused = { status: 409, json: { success: false, error: { code: "CONFLICT", message: "verified_specialty_required", details: [] } } };

type Answer = { status?: number; json: unknown };
async function hub(page: Page, locale: string, profile: Record<string, unknown>, feeds: Partial<Record<"journal" | "cases" | "cme" | "boards", Answer>>) {
  await page.addInitScript((code) => localStorage.setItem("uzcure.lang", code), locale);
  await page.route("**/api/**", async (route) => {
    const path = new URL(route.request().url()).pathname.replace(/^.*\/api/, "");
    const send = (answer: Answer) => route.fulfill({ status: answer.status ?? 200, json: answer.json });
    if (path === "/auth/session-context") return route.fulfill({ json: { authenticated: true, role: "doctor", user_id: 8, current_clinic_slug: "default" } });
    if (path === "/doctors/me/profile") return route.fulfill({ json: profile });
    if (path === "/eb-feed/specialties") return route.fulfill({ json: { specialties: ["neurology"], labels: { neurology: { en: "Neurologist", ru: "Невролог", uz: "Nevrolog", "uz-Cyrl": "Невролог" } } } });
    if (path === "/doctor/education/journal-feed") return send(feeds.journal ?? { json: [] });
    if (path === "/doctor/education/clinical-cases") return send(feeds.cases ?? { json: [] });
    if (path === "/doctor/education/cme/events") return send(feeds.cme ?? { json: [] });
    if (path === "/doctor/education/board-questions") return send(feeds.boards ?? { json: [] });
    if (path === "/doctor/education/stats") return route.fulfill({ json: { questions_answered: 0 } });
    return route.fulfill({ json: {} });
  });
  await page.goto(`${basePath}/dashboard/news`, { waitUntil: "domcontentloaded" });
}

test("a doctor without a recorded specialty sees no feed and no confirm prompt", async ({ page }) => {
  await hub(page, "en", { specialty: null, specialty_status: "unconfirmed", subspecialties: [] }, { cases: refused, cme: refused });
  await expect(page.getByRole("region", { name: "Professional specialty" })).toContainText("Not recorded");
  await expect(page.getByRole("note")).toContainText("Your specialty is not recorded yet");
  await expect(page.locator('[role="tab"]')).toHaveCount(0);
  await expect(page.locator("main")).not.toContainText(/Confirm your specialty|No eligible learning items|Nothing has been published/i);
});

test("the placeholder string is never read as a specialty", async ({ page }) => {
  await hub(page, "en", { specialty: "unspecified", specialty_status: "unconfirmed" }, { cases: refused, cme: refused });
  await expect(page.locator('[role="tab"]')).toHaveCount(0);
  await expect(page.getByRole("note")).toContainText("Your specialty is not recorded yet");
});

/* Names are the backend vocabulary's practitioner titles (bf9f9cb0), mocked here from its shape. */
for (const [locale, name, empty] of [["ru", "Невролог", "По специальности «Невролог» пока ничего не опубликовано."], ["uz-Cyrl", "Невролог", "«Невролог» мутахассислиги бўйича ҳозирча ҳеч нарса эълон қилинмаган."], ["en", "Neurologist", "Nothing has been published for Neurologist yet."]] as const) {
  test(`a verified neurologist with nothing published is told so for that specialty (${locale})`, async ({ page }) => {
    await hub(page, locale, { specialty: "neurology", specialty_status: "verified", subspecialties: [] }, {});
    await expect(page.getByRole("region").filter({ hasText: name }).first()).toBeVisible();
    /* The exact empty sentence names the vocabulary title — "Невролог" alone is
       also a substring of the old table's "Неврология", which proved nothing. */
    await expect(page.locator("main")).toContainText(empty);
    await expect(page.locator("main").getByRole("alert")).toHaveCount(0);
    await expect(page.locator('[role="tab"]')).toHaveCount(6);
  });
}

test("a failed section is reported, not shown as nothing published", async ({ page }) => {
  await hub(page, "en", { specialty: "neurology", specialty_status: "verified" }, { cases: { status: 500, json: { detail: "boom" } } });
  await expect(page.locator("main").getByRole("alert")).toContainText("Some sections could not be loaded");
  await expect(page.locator("main")).not.toContainText("Nothing has been published");
});

test("a declared specialty waiting for confirmation shows no feed, not even rows that were returned", async ({ page }) => {
  const journal = [{ id: 1, title: "O4 Acute ischaemic stroke: 2026 European Stroke Organisation thrombolysis update", specialty: "neurology", evidence_level: "GUIDE", pub_date: "2026-09-12", is_read: false, is_saved: false }];
  await hub(page, "en", { specialty: "neurology", specialty_status: "pending" }, { journal: { json: journal }, cases: refused, cme: refused });
  await expect(page.getByRole("note")).toContainText("is waiting for confirmation");
  await expect(page.locator('[role="tab"]')).toHaveCount(0);
  await expect(page.locator("main")).not.toContainText("O4 Acute ischaemic stroke");
});

test("saving a news item goes through the server and fills the Saved tab (backend 46cfe795)", async ({ page }) => {
  const journal = [{ id: 1, title: "O4 Acute ischaemic stroke: 2026 European Stroke Organisation thrombolysis update", specialty: "neurology", evidence_level: "GUIDE", pub_date: "2026-09-12", is_read: false, is_saved: false }];
  await hub(page, "en", { specialty: "neurology", specialty_status: "verified" }, { journal: { json: journal } });
  /* Registered after hub(): Playwright tries the newest route first, so this one wins over the catch-all. */
  const calls: string[] = [];
  await page.route("**/api/doctor/education/journal-feed/1/save", async (route) => {
    calls.push(route.request().method());
    await route.fulfill({ json: { ...journal[0], is_saved: route.request().method() === "POST" } });
  });
  await page.getByRole("tab", { name: "Saved" }).click();
  await expect(page.locator("main")).toContainText("Nothing saved yet.");
  await page.getByRole("tab", { name: "News" }).click();
  const card = page.locator("[data-myhub-item]").filter({ hasText: "O4 Acute ischaemic stroke" });
  await card.getByRole("button", { name: "Open", exact: true }).click();
  await card.getByRole("button", { name: "Save", exact: true }).click();
  await expect(card.getByRole("button", { name: "Remove from saved" })).toHaveAttribute("aria-pressed", "true");
  /* The item reads in a modal drawer; close it before using the page's tabs. */
  await page.keyboard.press("Escape");
  await page.getByRole("tab", { name: "Saved" }).click();
  await expect(page.locator("main")).toContainText("O4 Acute ischaemic stroke");
  expect(calls).toEqual(["POST"]);
});
