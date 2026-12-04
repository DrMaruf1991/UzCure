import { expect, test, type Page } from "@playwright/test";

import { workspaceContext } from "./support/workspace-session";

/**
 * Recurrence barrier for unit F6-patients (DD-§7, Doctor PATIENTS directory).
 *
 * ROUND 2. The screen now joins two existing endpoints client-side:
 *   - GET /doctor/patients — fetched in full (every page) for the current
 *     plan_status filter, once per filter change, not per keystroke.
 *   - GET /doctor-patient/my — fetched once, for the Role / Assigned-since
 *     join.
 * Search (name, diagnosis, ID) and pagination are entirely client-side over
 * the fetched roster.
 *
 * This file fails on the ROUND-1 code (search debounced into a per-keystroke
 * `search=` request, whole-screen <LoadingState> while it was in flight, no
 * Role/Assigned-since columns, no ID search, "Review active plan" offered on
 * every row) — see `barrier_fails_on_old_code_proof` in this unit's report
 * for the live before/after run.
 */
const apiBase = (process.env.NEXT_PUBLIC_API_BASE_URL ?? "https://api.uzcure.com/api").replace(/\/$/, "");
const basePath = process.env.NEXT_PUBLIC_BASE_PATH ?? "";
const ROUTE = "/dashboard/patients";

type Row = {
  patient_id: number;
  patient_name: string;
  diagnosis: string | null;
  doctor_name: string;
  plan_status: "active" | "completed" | "pending";
  plan_status_raw: string | null;
  progress_percent: number;
  last_activity_at: string | null;
  last_activity_label: string;
};

const NOW = new Date("2026-09-14T12:00:00Z");

const ROWS: Row[] = [
  { patient_id: 501, patient_name: "Zafar Rustamov", diagnosis: "ACL reconstruction", doctor_name: "Dr. Karimova", plan_status: "active", plan_status_raw: "delivered", progress_percent: 82, last_activity_at: "2026-09-13T12:00:00Z", last_activity_label: "1 day ago" },
  { patient_id: 214, patient_name: "Aziza Yusupova", diagnosis: "Chronic low back pain", doctor_name: "Dr. Karimova", plan_status: "pending", plan_status_raw: null, progress_percent: 0, last_activity_at: null, last_activity_label: "N/A" },
  { patient_id: 88, patient_name: "Bekzod Nazarov", diagnosis: null, doctor_name: "Dr. Karimova", plan_status: "completed", plan_status_raw: "completed", progress_percent: 100, last_activity_at: "2026-08-01T10:00:00Z", last_activity_label: "6 weeks ago" },
];

const ASSIGNMENTS = [
  { patient_id: 501, patient_user_id: 9501, name: "Zafar Rustamov", phone: null, diagnosis: "ACL reconstruction", assignment_role: "primary", assigned_at: "2026-06-01T09:00:00Z", primary_language: "uz" },
  { patient_id: 214, patient_user_id: 9214, name: "Aziza Yusupova", phone: null, diagnosis: "Chronic low back pain", assignment_role: "secondary", assigned_at: "2026-07-15T09:00:00Z", primary_language: "ru" },
  // 88 deliberately absent from the assignment roster: the join must degrade
  // to <Absent>, not crash or show stale data, when a patient exists in the
  // registry but not (yet, or any more) in the assignment endpoint.
];

function fixture(rows: Row[], total = rows.length, page = 1, pageSize = 100) {
  return {
    metrics: { total_patients: total, active_plans: rows.filter((r) => r.plan_status === "active").length, recovery_rate: 61.3, active_today: 1 },
    patients: rows,
    pagination: { page, page_size: pageSize, total },
  };
}

/** Mocks both endpoints the screen reads. `onRegistryRequest` captures every
 *  request URL to /doctor/patients so a test can assert on the plan_status
 *  actually sent. */
async function mockBackend(page: Page, rows: Row[], onRegistryRequest?: (url: URL) => void) {
  await page.route(`${apiBase}/doctor/patients**`, (route) => {
    const url = new URL(route.request().url());
    onRegistryRequest?.(url);
    route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify(fixture(rows)) });
  });
  await page.route(`${apiBase}/doctor-patient/my**`, (route) => {
    route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify(ASSIGNMENTS) });
  });
  await page.clock.install({ time: NOW });
}

async function openDirectory(page: Page) {
  await page.goto(`${basePath}${ROUTE}`, { waitUntil: "domcontentloaded" });
  await page.waitForFunction(() => !document.querySelector('main [aria-busy="true"]'), undefined, { timeout: 30_000 });
}

const HEADINGS = {
  en: { panel: "Assigned patients", patient: "Patient", diagnosis: "Diagnosis", role: "Role", status: "Rehab status", progress: "Progress", lastActivity: "Last activity", assigned: "Assigned since", statusAll: "All statuses", statusActive: "Active plan", statusCompleted: "Completed", statusPending: "No active plan", open360: "Open Patient 360", message: "Message", reviewPlan: "Review active plan", startGeneration: "Start new rehab generation", reviewMonitoring: "Review monitoring" },
  ru: { panel: "Назначенные пациенты", patient: "Пациент", diagnosis: "Диагноз", role: "Роль", status: "Статус реабилитации", progress: "Прогресс", lastActivity: "Последняя активность", assigned: "Назначен с", statusAll: "Все статусы", statusActive: "Активный план", statusCompleted: "Завершено", statusPending: "Нет активного плана", open360: "Открыть карту 360", message: "Сообщение", reviewPlan: "Просмотреть активный план", startGeneration: "Начать новую реабилитацию", reviewMonitoring: "Просмотреть наблюдение" },
  uz: { panel: "Tayinlangan bemorlar", patient: "Bemor", diagnosis: "Tashxis", role: "Rol", status: "Reabilitatsiya holati", progress: "Bajarilishi", lastActivity: "Oxirgi faollik", assigned: "Biriktirilgan sana", statusAll: "Barcha holatlar", statusActive: "Faol reja", statusCompleted: "Yakunlangan", statusPending: "Faol reja yoʻq", open360: "Bemor 360 ni ochish", message: "Xabar", reviewPlan: "Faol rejani koʻrib chiqish", startGeneration: "Yangi reabilitatsiya yaratish", reviewMonitoring: "Kuzatuvni koʻrib chiqish" },
  "uz-Cyrl": { panel: "Тайинланган беморлар", patient: "Бемор", diagnosis: "Ташхис", role: "Рол", status: "Реабилитация ҳолати", progress: "Бажарилиши", lastActivity: "Охирги фаоллик", assigned: "Бириктирилган сана", statusAll: "Барча ҳолатлар", statusActive: "Фаол режа", statusCompleted: "Якунланган", statusPending: "Фаол режа йўқ", open360: "Бемор 360 ни очиш", message: "Хабар", reviewPlan: "Фаол режани кўриб чиқиш", startGeneration: "Янги реабилитация яратиш", reviewMonitoring: "Кузатувни кўриб чиқиш" },
} as const;

for (const locale of Object.keys(HEADINGS) as (keyof typeof HEADINGS)[]) {
  test(`patients directory renders the DD-§7 columns, the assignment join and quick actions truthfully (${locale})`, async ({ browser }) => {
    const context = await workspaceContext(browser, "doctor", apiBase, basePath, locale);
    try {
      const page = await context.newPage();
      await mockBackend(page, ROWS);
      await openDirectory(page);
      const h = HEADINGS[locale];

      await expect(page.getByRole("heading", { name: h.panel })).toBeVisible();

      // Columns that exist on the two joined endpoints are shown; columns
      // DD-§7 recommends but neither endpoint returns (Age/Sex, Attention, GP,
      // Patronage Nurse, Next action) must NOT appear.
      const table = page.locator("[data-table]");
      for (const name of [h.patient, h.diagnosis, h.status, h.progress, h.lastActivity, h.assigned]) {
        await expect(table.getByRole("columnheader", { name })).toBeVisible();
      }
      for (const forbidden of ["Age", "Sex", "Attention", "GP", "Nurse", "Next action"]) {
        await expect(table.locator("[data-col-head]", { hasText: forbidden })).toHaveCount(0);
      }

      // A missing diagnosis (row 88) renders a designed empty marker, not a
      // blank cell and not an invented diagnosis; the same row also has no
      // assignment-roster entry, so Assigned since degrades the same
      // truthful way rather than crashing or showing stale data, and no
      // "· <role>" suffix is appended to its identity cell.
      const bekzodRow = page.locator("[data-row]", { has: page.getByText("Bekzod Nazarov") });
      const notRecordedPattern = /not recorded|qayd etilmagan|зарегистрировано|қайд этилмаган/i;
      await expect(bekzodRow).toContainText(notRecordedPattern);
      const bekzodMarkers = await bekzodRow.locator(`text=${notRecordedPattern}`).count();
      expect(bekzodMarkers).toBeGreaterThanOrEqual(2); // diagnosis, assigned-since
      await expect(bekzodRow.getByText("ID 88")).toHaveText("ID 88");

      // Role and Assigned since ARE populated for a patient the assignment
      // roster does cover (round-1 regression: these were deleted entirely).
      // Matched against the app's own p360Role_secondary corpus entries
      // (enum.ts's roleLabel), not a guessed translation.
      const azizaRow = page.locator("[data-row]", { has: page.getByText("Aziza Yusupova") });
      await expect(azizaRow).toContainText(/secondary|второй|qoʻshimcha|қўшимча/i);

      // last_activity is localized client-side from the ISO timestamp, never
      // the server's English `last_activity_label` — round-1 rendered "N/A"
      // and "1 day ago" verbatim in every locale.
      await expect(bekzodRow).not.toContainText("N/A");
      const zafarRow = page.locator("[data-row]", { has: page.getByText("Zafar Rustamov") });
      if (locale !== "en") await expect(zafarRow).not.toContainText("1 day ago");

      // Status filter options are the server's exact three-value enum plus an
      // "all" option, localized — matched by exact text, never a raw token.
      const statusSelect = page.locator("[data-status-filter]");
      await expect(statusSelect).toHaveAccessibleName(h.status);
      expect(await statusSelect.evaluate((el) => Array.from((el as HTMLSelectElement).options, (option) => option.text.trim()))).toEqual([h.statusAll, h.statusActive, h.statusCompleted, h.statusPending]);

      // Quick actions, per row, each with a real, distinct target. "Review
      // active plan" (round-1 regression) is offered ONLY on the row whose
      // plan_status is "active".
      await expect(zafarRow.getByRole("link", { name: new RegExp(h.open360) })).toHaveAttribute("href", /\/dashboard\/patient-chart\?patient_id=501$/);
      await expect(zafarRow.getByRole("link", { name: new RegExp(h.message) })).toHaveAttribute("href", "/dashboard/inbox");
      await expect(zafarRow.getByRole("link", { name: new RegExp(h.reviewPlan) })).toHaveAttribute("href", /\/dashboard\/patient-chart\?patient_id=501#p360-plans$/);
      await expect(zafarRow.getByRole("link", { name: new RegExp(h.startGeneration) })).toHaveAttribute("href", "/dashboard/composer?patient_id=501");
      await expect(zafarRow.getByRole("link", { name: new RegExp(h.reviewMonitoring) })).toHaveAttribute("href", /\/dashboard\/patient-chart\?patient_id=501#p360-executions$/);

      const azizaHasReviewPlan = await azizaRow.getByRole("link", { name: new RegExp(h.reviewPlan) }).count();
      expect(azizaHasReviewPlan).toBe(0); // pending: no active plan to review
    } finally {
      await context.close();
    }
  });
}

test("search matches name, ID and diagnosis client-side, and status is server-owned (never client re-sorted)", async ({ browser }) => {
  const context = await workspaceContext(browser, "doctor", apiBase, basePath, "en");
  try {
    const page = await context.newPage();
    const requests: URL[] = [];
    await mockBackend(page, ROWS, (url) => requests.push(url));
    await openDirectory(page);

    // Server order is patient_id 501, 214, 88 (fixture order) — a client-side
    // re-sort would show a different order. There is no sort control on this
    // screen precisely because the endpoint exposes none.
    const names = await page.locator("[data-row] [data-patient-link]").allTextContents();
    expect(names).toEqual(["Zafar Rustamov", "Aziza Yusupova", "Bekzod Nazarov"]);
    await expect(page.getByRole("combobox", { name: /sort/i })).toHaveCount(0);

    // Typing does NOT fire a fresh network request (client-side filtering) —
    // round 1's per-keystroke `search=` request, and the <LoadingState> that
    // unmounted the input while it was in flight, are both gone at the root.
    const requestsBeforeTyping = requests.length;
    await page.getByPlaceholder("Search by name, ID or diagnosis").pressSequentially("Aziza", { delay: 60 });
    await expect(page.locator("[data-row]:has([data-cell])")).toHaveCount(1);
    await expect(page.getByText("Aziza Yusupova")).toBeVisible();
    expect(requests.length).toBe(requestsBeforeTyping);
    // Focus survives every keystroke — the input was never unmounted.
    await expect(page.getByPlaceholder("Search by name, ID or diagnosis")).toBeFocused();

    // ID search (round-1 regression: dropped when the screen moved to the
    // registry endpoint, which has no ID parameter).
    await page.getByPlaceholder("Search by name, ID or diagnosis").fill("88");
    await expect(page.locator("[data-row]:has([data-cell])")).toHaveCount(1);
    await expect(page.getByText("Bekzod Nazarov")).toBeVisible();

    await page.getByPlaceholder("Search by name, ID or diagnosis").fill("");
    await expect(page.locator("[data-row]:has([data-cell])")).toHaveCount(3);

    // The status <select> DOES cause a real request (it changes what the
    // server computes), sent as plan_status; the input and previous rows stay
    // mounted throughout (aria-busy on the table region, not a full-screen
    // LoadingState swap) — asserted by the fact the search box below is never
    // detached mid-interaction.
    await page.locator("[data-status-filter]").selectOption("pending");
    await expect.poll(() => requests.at(-1)?.searchParams.get("plan_status")).toBe("pending");
    await expect(page.getByPlaceholder("Search by name, ID or diagnosis")).toBeAttached();
  } finally {
    await context.close();
  }
});

test("patients directory rows are keyboard-navigable", async ({ browser }) => {
  const context = await workspaceContext(browser, "doctor", apiBase, basePath, "en");
  try {
    const page = await context.newPage();
    await mockBackend(page, ROWS);
    await openDirectory(page);

    const rowLinks = page.locator("[data-row] [data-patient-link]");
    await rowLinks.first().focus();
    await expect(rowLinks.first()).toBeFocused();

    await page.keyboard.press("ArrowDown");
    await expect(rowLinks.nth(1)).toBeFocused();

    await page.keyboard.press("ArrowDown");
    await expect(rowLinks.nth(2)).toBeFocused();

    await page.keyboard.press("End");
    await expect(rowLinks.nth(2)).toBeFocused();

    await page.keyboard.press("Home");
    await expect(rowLinks.first()).toBeFocused();

    await page.keyboard.press("ArrowUp");
    await expect(rowLinks.first()).toBeFocused(); // clamped, does not wrap off the top
  } finally {
    await context.close();
  }
});

test("pagination is client-side, labelled distinctly from the status filter, and honours a deep-linked page", async ({ browser }) => {
  const context = await workspaceContext(browser, "doctor", apiBase, basePath, "en");
  try {
    const page = await context.newPage();
    await mockBackend(page, ROWS); // 3 rows, page size 20 -> 1 page
    await openDirectory(page);
    await expect(page.getByRole("button", { name: "Next" })).toHaveCount(0);

    // Build a 45-row fixture so client-side pagination (page size 20) yields
    // 3 pages, and open directly on page 2 via the URL.
    const manyRows: Row[] = Array.from({ length: 45 }, (_, i) => ({
      patient_id: 1000 + i,
      patient_name: `Patient ${i}`,
      diagnosis: "Test",
      doctor_name: "Dr. Karimova",
      plan_status: "active",
      plan_status_raw: "delivered",
      progress_percent: 50,
      last_activity_at: "2026-09-13T12:00:00Z",
      last_activity_label: "1 day ago",
    }));
    await page.route(`${apiBase}/doctor/patients**`, (route) =>
      route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify(fixture(manyRows, manyRows.length)) }),
    );
    await page.goto(`${basePath}${ROUTE}?page=2`, { waitUntil: "domcontentloaded" });
    await page.waitForFunction(() => !document.querySelector('main [aria-busy="true"]'), undefined, { timeout: 30_000 });

    const nextButton = page.getByRole("button", { name: "Next" });
    await expect(nextButton).toBeVisible();
    await expect(page.getByText("Page 2 of 3")).toBeVisible();
    await expect(page.getByText("Patient 20")).toBeVisible(); // first row of page 2 (0-indexed 20..39)

    const nav = page.getByRole("navigation", { name: "Pagination" });
    await expect(nav).toBeVisible();
  } finally {
    await context.close();
  }
});

const VIEWPORTS: Array<{ label: string; width: number; height: number }> = [
  { label: "1366x768", width: 1366, height: 768 },
  { label: "1920x1080", width: 1920, height: 1080 },
  { label: "125pct-1536x864", width: 1229, height: 691 },
  { label: "150pct-1920x1080", width: 1280, height: 720 },
];

for (const viewport of VIEWPORTS) {
  test(`patients directory has no horizontal overflow, a single scroller and a sticky header at ${viewport.label}`, async ({ browser }) => {
    const context = await workspaceContext(browser, "doctor", apiBase, basePath, "en");
    try {
      const page = await context.newPage();
      await page.setViewportSize({ width: viewport.width, height: viewport.height });
      await mockBackend(page, ROWS);
      await openDirectory(page);

      expect(await page.evaluate(() => document.documentElement.scrollWidth <= document.documentElement.clientWidth + 1)).toBe(true);

      const tableInfo = await page.evaluate(() => {
        const th = document.querySelector("[data-table] [data-col-head]");
        const wrapper = document.querySelector("[data-table]")?.parentElement ?? null;
        return {
          headerPosition: th ? getComputedStyle(th).position : null,
          wrapperOverflowY: wrapper ? getComputedStyle(wrapper).overflowY : null,
        };
      });
      // Below md the table becomes stacked cards (thead visually hidden by
      // clip-path), so sticky is asserted only at desktop widths.
      expect(tableInfo.headerPosition === "sticky" || viewport.width < 768).toBe(true);
      // Round-1 regression: an inner `overflow-y: auto` wrapper created a
      // second, nested scroller alongside the page's own scroll at 1366x768.
      expect(tableInfo.wrapperOverflowY === "visible" || tableInfo.wrapperOverflowY === null).toBe(true);
    } finally {
      await context.close();
    }
  });
}
