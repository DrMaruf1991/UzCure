/**
 * The Rehab Case Input screen does not move while a doctor writes.
 *
 * Reproduced live on 2026-09-06 at the owner's 1280×673 viewport: the case
 * textarea grew with every line (field-sizing: content, no cap), the document
 * grew with it and Chrome scrolled the page to keep the caret in view. These
 * tests type forty lines and require: the page scroll position stays where it
 * was, the editor keeps its height (it scrolls inside itself), and no layout
 * shift beyond the loading of the record strip occurs. Three viewports: the
 * owner's PC at 150 % scaling, a laptop, an office display.
 */
import { expect, test, type Page } from "@playwright/test";
import { API_GLOB, apiPath } from "./support/local-api";
import { present } from "./support/present";
import en from "../src/locales/en.json";
import ru from "../src/locales/ru.json";
import uz from "../src/locales/uz.json";
import uzCyrl from "../src/locales/uz-Cyrl.json";

/* The case-history upload control, named in the language of the page under
   test: an English name looked up on a Russian page waited out its timeout. */
const UPLOAD_CASE: Record<string, string> = { en: en.uploadCaseHistory, ru: ru.uploadCaseHistory, uz: uz.uploadCaseHistory, "uz-Cyrl": uzCyrl.uploadCaseHistory };

const basePath = process.env.NEXT_PUBLIC_BASE_PATH ?? "";

// Forty lines typed character by character at three viewports; on a loaded
// machine that exceeds the 30 s default and fails as a timeout rather than as a
// layout defect.
test.setTimeout(120_000);

async function serve(page: Page) {
  await page.route(API_GLOB, async (route) => {
    const endpoint = apiPath(route.request().url());
    const json = (body: unknown, status = 200) =>
      route.fulfill({ status, contentType: "application/json", body: JSON.stringify(body) });
    if (endpoint === "/auth/session-context")
      return json({ role: "doctor", user_id: 1, display_name: "Dr Local", current_clinic_slug: "qa", workspace_read_only: false });
    if (endpoint === "/doctor-patient/my") return json([{ patient_id: 42, name: "Dilshod Karimov", diagnosis: null }]);
    if (endpoint === "/doctor-patient/patient/42/chart")
      return json({ patient_id: 42, medications: [{ drug_name: "Metformin", dose: "1000 mg", frequency: "twice daily", is_active: true }], active_medication_count: 1, recent_symptoms: [], last_symptom: null, alerts: [], alert_count: 0, mdt_owner: null, recent_task_executions: [], clinical_context: [], rehabilitation_context: [] });
    if (endpoint === "/plans/jobs") return json({ items: [] });
    return json({}, 404);
  });
  await page.addInitScript(() => {
    window.__shifts = [];
    try {
      new PerformanceObserver((list) => {
        for (const raw of list.getEntries()) { const e = raw as PerformanceEntry & { hadRecentInput: boolean; value: number }; if (!e.hadRecentInput) window.__shifts.push({ t: e.startTime, value: e.value }); }
      }).observe({ type: "layout-shift", buffered: true });
    } catch {}
  });
  await page.goto(`${basePath}/dashboard/composer?patient_id=42`, { waitUntil: "networkidle" });
  await page.locator('[data-screen="input"]').waitFor({ timeout: 30_000 });
  await page.locator("[data-composer-record]").first().waitFor({ timeout: 30_000 });
  await page.waitForTimeout(2000); // the record strip and the plan history have landed
}

declare global {
  interface Window { __shifts: { t: number; value: number }[] }
}

for (const vp of [
  { name: "owner PC 1280×673 @1.5", width: 1280, height: 673, dpr: 1.5 },
  { name: "laptop 1366×768", width: 1366, height: 768, dpr: 1 },
  { name: "office 1920×1080", width: 1920, height: 1080, dpr: 1 },
]) {
  test(`typing forty lines does not scroll or reflow the page — ${vp.name}`, async ({ browser }) => {
    const context = await browser.newContext({ viewport: { width: vp.width, height: vp.height }, deviceScaleFactor: vp.dpr });
    const page = await context.newPage();
    await serve(page);
    const textarea = page.locator("#composer-history");
    // The page scrolls in the workflow box inside the desktop shell, so its
    // scroll counts as the page's. Reaching the editor (the click, the first
    // line) may bring it into view once; forty lines of typing may not move it.
    await textarea.click();
    await textarea.type("Line 0: reached the editor.\n", { delay: 0 });
    const before = await textarea.evaluate((el) => { const y = window.scrollY + (document.querySelector("[data-rehab-workflow]")?.scrollTop ?? 0); return { h: el.getBoundingClientRect().height, top: el.getBoundingClientRect().top + y, y, shifts: window.__shifts.length }; });
    for (let i = 0; i < 40; i += 1) {
      await textarea.type(`Line ${i + 1}: knee flexion improving, pain controlled, walking with crutches, stairs with help.\n`, { delay: 0 });
    }
    const after = await textarea.evaluate((el) => { const y = window.scrollY + (document.querySelector("[data-rehab-workflow]")?.scrollTop ?? 0); return { h: el.getBoundingClientRect().height, top: el.getBoundingClientRect().top + y, y, inner: el.scrollHeight, shifts: window.__shifts.length, cls: window.__shifts.reduce((a, s) => a + s.value, 0) }; });
    expect(after.h, "the editor keeps its height; the text scrolls inside it").toBeCloseTo(before.h, 0);
    expect(after.inner, "the text really is longer than the editor").toBeGreaterThan(after.h);
    expect(after.top, "the editor stays where it was").toBe(before.top);
    expect(Math.abs(after.y - before.y), "the page did not scroll while typing").toBeLessThanOrEqual(1);
    expect(after.shifts - before.shifts, "typing causes no layout shift").toBe(0);
    await context.close();
  });
}

test("the editor is not taller than the viewport at the owner's size", async ({ browser }) => {
  const context = await browser.newContext({ viewport: { width: 1280, height: 673 }, deviceScaleFactor: 1.5 });
  const page = await context.newPage();
  await serve(page);
  const h = await page.locator("#composer-history").evaluate((el) => el.getBoundingClientRect().height);
  expect(h).toBeLessThanOrEqual(673 * 0.6);
  /* The rebuilt intake's xl floor is 6rem (xl:min-h-24); at the owner's
     1280px width the patient card and the rail leave the editor at it. */
  expect(h).toBeGreaterThanOrEqual(96);
  await context.close();
});

/* The shared workspace must fit its real content, independently of whether
 * layout is implemented with grid, flex, or measured geometry. These long-case
 * regressions preserve the original typing-at-the-end failure and cover the
 * six supported desktop sizes, additional historical sizes, and zoom reflow.
 */
const FURNITURE_ROSTER = [
  { patient_id: 42, name: "O2 Abdurakhmonova-Karimova Dilnoza Shavkatovna", diagnosis: "Ischaemic stroke, left MCA territory, right hemiparesis with expressive dysphasia and post-stroke shoulder pain", primary_language: "uz" },
  // A second patient has distinct identity and chart content; switching must clear the first draft.
  { patient_id: 43, name: "O2 Toshmuhammadova-Abdurahmonova Gulchehra Shuhratovna", diagnosis: "Traumatic brain injury with right hemiparesis, post-traumatic epilepsy on levetiracetam, cognitive-communication disorder and shoulder subluxation after a road traffic collision", primary_language: "uz" },
];
const FURNITURE_CHART = {
  patient_id: 42,
  medications: [
    { drug_name: "Amlodipine", dose: "5 mg", frequency: "once daily", is_active: true },
    { drug_name: "Clopidogrel", dose: "75 mg", frequency: "once daily", is_active: true },
    { drug_name: "Atorvastatin", dose: "40 mg", frequency: "at night", is_active: true },
    { drug_name: "Metformin", dose: "1000 mg", frequency: "twice daily", is_active: true },
  ],
  active_medication_count: 4,
  recent_symptoms: [{ log_date: "2026-09-15", pain_score: 4, pain_location: "right shoulder", fatigue_level: "moderate", has_swelling: false }],
  last_symptom: null, alerts: [], alert_count: 0, mdt_owner: null, recent_task_executions: [], clinical_context: [], rehabilitation_context: [],
};
const FURNITURE_JOBS = [
  { job_id: "o2furn0000000001", patient_id: 42, status: "succeeded", created_at: "2026-09-10T08:12:00Z", progress_step: "completed" },
  { job_id: "o2furn0000000002", patient_id: 42, status: "needs_clinician_input", created_at: "2026-09-08T10:40:00Z", progress_step: "assess_patient_context", error_code: "CLINICAL_CONTEXT_REQUIRES_RECONCILIATION" },
  { job_id: "o2furn0000000003", patient_id: 42, status: "failed", created_at: "2026-09-05T15:02:00Z", progress_step: "author_grounded_rehabilitation_plan", error_code: "LLM_UPSTREAM_ERROR" },
];
const CASE_PARAGRAPH: Record<string, string> = {
  en: "O2 synthetic case. 64-year-old woman, left MCA ischaemic stroke 24 days ago, thrombolysed. Right shoulder abduction 2/5, elbow flexion 3/5, hip flexion 3/5, ankle dorsiflexion 2/5. Walks 15 m with a quad cane and standby assistance; Berg Balance 29/56; one near-fall on day 11. Hypertension on amlodipine 5 mg, type 2 diabetes on metformin, HbA1c 8.1 %. Right shoulder pain 4/10 at rest, 7/10 on passive abduction beyond 80 degrees. Lives on the third floor without a lift; daughter supervises daily. Goal: walk to the neighbourhood clinic, 350 m, within three months.",
  ru: "O2 синтетический случай. Женщина 64 лет, ишемический инсульт в бассейне левой СМА 24 дня назад, проведён тромболизис. Отведение правого плеча 2/5, сгибание локтя 3/5, сгибание бедра 3/5, тыльное сгибание стопы 2/5. Ходит 15 м с четырёхопорной тростью под присмотром; шкала Берг 29/56; эпизод почти падения на 11-й день. Артериальная гипертензия, амлодипин 5 мг; сахарный диабет 2 типа, метформин, HbA1c 8,1 %. Боль в правом плече 4/10 в покое, 7/10 при пассивном отведении более 80 градусов. Живёт на третьем этаже без лифта, дочь ежедневно присматривает. Цель: дойти до поликлиники, 350 м, за три месяца.",
  uz: "O2 sintetik holat. 64 yoshli ayol, 24 kun oldin chap oʻrta miya arteriyasi havzasida ishemik insult, tromboliz oʻtkazilgan. Oʻng yelka abduksiyasi 2/5, tirsak bukilishi 3/5, son bukilishi 3/5, oyoq panjasi dorsifleksiyasi 2/5. Toʻrt tayanchli hassa bilan nazorat ostida 15 m yuradi; Berg shkalasi 29/56; 11-kuni yiqilib tushishiga oz qolgan. Arterial gipertenziya, amlodipin 5 mg; 2-tur qandli diabet, metformin, HbA1c 8,1 %. Oʻng yelkada ogʻriq tinch holatda 4/10, 80 darajadan ortiq passiv abduksiyada 7/10. Liftsiz uchinchi qavatda yashaydi, qizi har kuni qaraydi. Maqsad: uch oy ichida 350 m masofadagi poliklinikagacha yurish.",
  "uz-Cyrl": "O2 синтетик ҳолат. 64 ёшли аёл, 24 кун олдин чап ўрта мия артерияси ҳавзасида ишемик инсульт, тромболиз ўтказилган. Ўнг елка абдукцияси 2/5, тирсак букилиши 3/5, сон букилиши 3/5, оёқ панжаси дорсифлексияси 2/5. Тўрт таянчли ҳасса билан назорат остида 15 м юради; Берг шкаласи 29/56; 11-куни йиқилиб тушишига оз қолган. Артериал гипертензия, амлодипин 5 мг; 2-тур қандли диабет, метформин, HbA1c 8,1 %. Ўнг елкада оғриқ тинч ҳолатда 4/10, 80 даражадан ортиқ пассив абдукцияда 7/10. Лифтсиз учинчи қаватда яшайди, қизи ҳар куни қарайди. Мақсад: уч ой ичида 350 м масофадаги поликлиникагача юриш.",
};
function longCase(lang: string): string {
  const paragraph = CASE_PARAGRAPH[lang];
  const words = paragraph.split(/\s+/).length;
  return Array.from({ length: Math.ceil(5200 / words) }, () => paragraph).join("\n\n");
}

async function serveFurniture(page: Page, lang: string, secondChartReady: Promise<void> = Promise.resolve()) {
  await page.route(API_GLOB, async (route) => {
    const endpoint = apiPath(route.request().url());
    const json = (body: unknown, status = 200) =>
      route.fulfill({ status, contentType: "application/json", body: JSON.stringify(body) });
    if (endpoint === "/auth/session-context")
      return json({ role: "doctor", user_id: 1, display_name: "Dr O2 Local", current_clinic_slug: "qa", workspace_read_only: false });
    if (endpoint === "/doctor-patient/my") return json(FURNITURE_ROSTER);
    if (endpoint === "/doctor-patient/patient/42/chart") return json(FURNITURE_CHART);
    if (endpoint === "/doctor-patient/patient/43/chart") {
      await secondChartReady;
      return json({ ...FURNITURE_CHART, patient_id: 43,
        medications: [{ drug_name: "Levetiracetam", dose: "500 mg", frequency: "twice daily", is_active: true }],
        active_medication_count: 1, recent_symptoms: [] });
    }
    if (endpoint === "/plans/jobs") return json({ items: FURNITURE_JOBS });
    if (endpoint === "/plans/upload-document")
      return json({ document_id: 4242, extracted_text: "", extraction_method: "test-fixture" });
    return json({}, 404);
  });
  await page.addInitScript((value) => { try { localStorage.setItem("myrehab_lang", value); } catch { /* default language */ } }, lang);
  await page.goto(`${basePath}/dashboard/composer?patient_id=42`, { waitUntil: "networkidle" });
  await page.locator('[data-screen="input"] #composer-history').waitFor({ timeout: 30_000 });
  await page.locator("[data-rail-history] [data-rail-job]").first().waitFor({ timeout: 30_000 });
  await page.waitForTimeout(1500); // the record strip has landed
}

type WorkspaceGeometry = Awaited<ReturnType<typeof workspaceGeometry>>;

const workspaceGeometry = (page: Page) =>
  page.evaluate(() => {
    // Inside the desktop shell the workflow box, not the window, scrolls; from
    // xl the rebuilt intake's panel body ([data-composer-body]) scrolls inside
    // the panel as well (2026-09-28), so its offset is part of the document's.
    const workflow = document.querySelector<HTMLElement>("[data-rehab-workflow]");
    const body = document.querySelector<HTMLElement>("[data-composer-body]");
    const scrollY = window.scrollY + (workflow?.scrollTop ?? 0) + (body?.scrollTop ?? 0);
    const box = (selector: string) => {
      const el = document.querySelector(selector);
      if (!el) throw new Error(`Missing geometry target: ${selector}`);
      const r = el.getBoundingClientRect();
      /* What is PAINTED of an element inside the panel's scrolling body: the
         part within the body's own box. A section scrolled out of the body is
         clipped by it, not painted under whatever stands below the body. */
      const clip = el.closest("[data-composer-body]")?.getBoundingClientRect() ?? null;
      /* An element scrolled wholly out of the body paints nothing: its painted
         rect collapses to an empty line at the body's edge, top == bottom. */
      const paintTop = clip ? Math.min(Math.max(r.top, clip.top), clip.bottom) : r.top;
      const paintBottom = clip ? Math.max(Math.min(r.bottom, clip.bottom), paintTop) : r.bottom;
      return { top: r.top + scrollY, bottom: r.bottom + scrollY, height: r.height, left: r.left, right: r.right, viewTop: r.top, viewBottom: r.bottom, paintTop, paintBottom };
    };
    const textarea = document.querySelector<HTMLTextAreaElement>("#composer-history")!;
    return {
      attachments: document.querySelectorAll("[data-composer-uploads] [data-upload-item]").length,
      innerHeight: window.innerHeight,
      scrollY,
      workflowOverflow: Math.max(workflow ? workflow.scrollHeight - workflow.clientHeight : 0, body ? body.scrollHeight - body.clientHeight : 0),
      scrollHeight: document.documentElement.scrollHeight,
      scrollWidth: document.documentElement.scrollWidth,
      clientWidth: document.documentElement.clientWidth,
      editorScrollHeight: textarea.scrollHeight,
      band: box("[data-composer-patient]"),
      /* The case section's label and the counter inside the field's frame:
         the two pieces of furniture the count is read beside (the rebuilt
         intake, 2026-09-28). The section's title column is a grid cell that
         stretches with the row, so it is the label itself that is measured;
         the limit sentence that appears past 900 words (a2d0b065) is its own
         line under the field, and the editor's own box is asserted below. */
      head: box("#composer-history-title"),
      counter: box('[data-testid="composer-word-counter"]'),
      textarea: box("#composer-history"),
      attachmentsRow: box("[data-composer-documents]"),
      generate: box('[data-testid="composer-generate"]'),
      target: box("#composer-generate-target"),
      action: box("[data-composer-action]"),
    };
  });

// Wait for the requested user-visible state and two identical geometry reads;
// no dependence on a ResizeObserver publication or private CSS variable.
async function convergedGeometry(page: Page, changed: (g: WorkspaceGeometry) => boolean, what: string): Promise<WorkspaceGeometry> {
  let previous: string | null = null;
  let settled: WorkspaceGeometry | null = null;
  await expect.poll(async () => {
    const sample = await workspaceGeometry(page);
    const current = JSON.stringify(sample);
    const stable = previous === current;
    previous = current;
    if (stable && changed(sample)) { settled = sample; return true; }
    return false;
  }, { timeout: 15_000, intervals: [100, 150, 250, 500], message: `the screen never settled after ${what}` }).toBe(true);
  return settled!;
}

/* The rebuilt intake (2026-09-28, 8c863cd1): from xl (1280px) the panel (the
   patient, the case and the documents sections in a body that scrolls inside
   the panel) and the rail (readiness, previous plans) stand side by side in a
   screen sized to the window, Generate in the footer pinned to the panel's
   foot; below xl it is one scrolling column and the footer is pinned to the
   viewport's bottom. The contract at both: no sideways scroll, a usable
   editor, Generate and whom it is for always in view, and nothing the doctor
   writes in or attaches to the case painted under Generate. On xl the
   document does not overflow at all. */
const XL = 1280;
/* Painted rectangles, in viewport coordinates; nothing painted overlaps nothing. */
const overlaps = (a: { paintTop: number; paintBottom: number; left: number; right: number }, b: { viewTop: number; viewBottom: number; left: number; right: number }) =>
  a.paintBottom > a.paintTop + 0.5 && a.left < b.right - 0.5 && a.right > b.left + 0.5 && a.paintTop < b.viewBottom - 0.5 && a.paintBottom > b.viewTop + 0.5;

function expectDesktopFit(g: WorkspaceGeometry, width: number) {
  const detail = JSON.stringify(g);
  expect(g.scrollWidth, `no horizontal document overflow: ${detail}`).toBeLessThanOrEqual(g.clientWidth);
  // The desktop shell owns the window: the document itself never scrolls; a
  // screen taller than the window scrolls inside the workflow box.
  expect(g.scrollHeight, `the document does not overflow the window: ${detail}`).toBeLessThanOrEqual(g.innerHeight + 1);
  expect(g.textarea.height, `editor remains usable: ${detail}`).toBeGreaterThanOrEqual(width >= XL ? 96 : 160);
  expect(g.generate.viewTop, `Generate is on screen: ${detail}`).toBeGreaterThanOrEqual(0);
  expect(g.generate.viewBottom, `Generate is on screen: ${detail}`).toBeLessThanOrEqual(g.innerHeight + 1);
  expect(g.target.viewTop, `whom Generate is for is on screen: ${detail}`).toBeGreaterThanOrEqual(0);
  expect(g.target.viewBottom, `whom Generate is for is on screen: ${detail}`).toBeLessThanOrEqual(g.innerHeight + 1);
  if (width >= XL) {
    expect(overlaps(g.textarea, g.action), `editor never runs under the action card: ${detail}`).toBe(false);
    expect(overlaps(g.attachmentsRow, g.action), `attachments never run under the action card: ${detail}`).toBe(false);
    // Where the xl screen fits the window, all of it is on the first screen.
    if (g.workflowOverflow <= 1) expect(g.attachmentsRow.viewBottom, `attachments are on the first screen: ${detail}`).toBeLessThanOrEqual(g.innerHeight + 1);
  }
}

const FURNITURE_PROFILES = [
  // P0 CSS viewports (FINAL section 13, protocol section 7), browser zoom 100 %.
  { name: "P0 1366x768", width: 1366, height: 768, zoom: 1 },
  { name: "P0 1440x900", width: 1440, height: 900, zoom: 1 },
  { name: "P0 1280x800", width: 1280, height: 800, zoom: 1 },
  { name: "P0 1180x720", width: 1180, height: 720, zoom: 1 },
  { name: "P0 1536x864", width: 1536, height: 864, zoom: 1 },
  { name: "P0 1600x900", width: 1600, height: 900, zoom: 1 },
  { name: "P0 1920x1080", width: 1920, height: 1080, zoom: 1 },
  { name: "P0 1365x768", width: 1365, height: 768, zoom: 1 },
  // The reported laptop profile (playwright small-laptop).
  { name: "1024x820", width: 1024, height: 820, zoom: 1 },
  // Reflow emulation: smaller CSS viewports plus device scale. These are
  // not proof of browser-menu zoom or physical hardware performance.
  { name: "125% reflow emulation (CSS 1093x614)", width: 1093, height: 614, zoom: 1.25 },
  { name: "150% reflow emulation (CSS 1280x720)", width: 1280, height: 720, zoom: 1.5 },
] as const;

for (const profile of FURNITURE_PROFILES) {
  for (const lang of ["en", "ru", "uz", "uz-Cyrl"] as const) {
    test(`a 5,000-word case keeps editor geometry and reachable actions — ${profile.name}, ${lang}`, async ({ browser }) => {
      const context = await browser.newContext({ viewport: { width: profile.width, height: profile.height }, deviceScaleFactor: profile.zoom });
      try {
        const page = await context.newPage();
        await serveFurniture(page, lang);
        const empty = await convergedGeometry(page, () => true, "initial chart loading");
        const textarea = page.locator("#composer-history");
        const content = longCase(lang);
        expect(content.split(/\s+/).length).toBeGreaterThan(5000);
        await textarea.fill(content);
        await textarea.focus();
        await textarea.press("Control+End");
        const writing = await convergedGeometry(page, (g) => g.editorScrollHeight > g.textarea.height, "the long paste and caret reaching its end");
        for (let i = 0; i < 12; i += 1) {
          await page.keyboard.type(`\nO2 day ${i + 1}: 6-minute walk 180 m, SpO2 97 %, BP 136/82.`, { delay: 0 });
        }
        const typed = await workspaceGeometry(page);
        const detail = JSON.stringify({ empty, writing, typed });
        expect(typed.scrollWidth, `no sideways scroll ${detail}`).toBeLessThanOrEqual(typed.clientWidth);
        expect(Math.abs(typed.head.height - empty.head.height), `counter must not resize the header ${detail}`).toBeLessThanOrEqual(1);
        expect(Math.abs(typed.counter.height - empty.counter.height), `counter must not resize its own row ${detail}`).toBeLessThanOrEqual(1);
        expect(Math.abs(typed.textarea.top - empty.textarea.top), `editor moved ${detail}`).toBeLessThanOrEqual(1);
        expect(Math.abs(typed.textarea.height - empty.textarea.height), `editor grew with case text ${detail}`).toBeLessThanOrEqual(1);
        expect(typed.editorScrollHeight).toBeGreaterThan(typed.textarea.height);
        expect(Math.abs(typed.scrollY - writing.scrollY), `continued typing scrolls the document ${detail}`).toBeLessThanOrEqual(1);
        if (profile.zoom === 1) {
          expectDesktopFit(typed, profile.width);
          // A screen that fits never scrolls; one that does not may bring the
          // caret into view once (asserted above: continued typing does not).
          if (profile.width >= XL && typed.workflowOverflow <= 1) expect(typed.scrollY, `typing scrolled the normal desktop ${detail}`).toBeLessThanOrEqual(1);
        }
        // At zoom a document may reflow; controls must still be fully reachable.
        // Assert this for every profile rather than silently skipping non-fitting ones.
        // Generate is pinned below xl, so it is in view wherever the page is.
        await expect(page.locator('[data-testid="composer-generate"]')).toBeInViewport({ ratio: 1 });
        await expect(page.locator("#composer-generate-target")).toBeInViewport({ ratio: 1 });
        const attachments = page.locator("[data-composer-documents]");
        await attachments.scrollIntoViewIfNeeded();
        /* Whole on screen, in pixels: inside the window and inside the panel
           body that scrolls it, and never under the action card. Explicit
           edges rather than a viewport ratio: a scroller's edge lands on a
           fraction of a pixel (measured 1920x1080: ratio 0.99906 of a ~200px
           section, 0.19px), and half a device pixel is the tolerance. */
        const fit = await page.evaluate(() => {
          const section = document.querySelector("[data-composer-documents]")!.getBoundingClientRect();
          const body = document.querySelector("[data-composer-body]")!.getBoundingClientRect();
          const bar = document.querySelector("[data-composer-action]")!.getBoundingClientRect();
          return { top: section.top, bottom: section.bottom, bodyTop: body.top, bodyBottom: body.bottom, barTop: bar.top, barBottom: bar.bottom, innerHeight: window.innerHeight };
        });
        const fitDetail = JSON.stringify(fit);
        expect(fit.top, `the documents section starts on screen ${fitDetail}`).toBeGreaterThanOrEqual(Math.max(0, fit.bodyTop) - 0.5);
        expect(fit.bottom, `the documents section ends on screen ${fitDetail}`).toBeLessThanOrEqual(Math.min(fit.innerHeight, fit.bodyBottom) + 0.5);
        expect(fit.bottom <= fit.barTop + 0.5 || fit.top >= fit.barBottom - 0.5, `the action card never covers the documents section ${fitDetail}`).toBe(true);
        // Reachable means hittable, not only inside the viewport: the pinned
        // action card must not sit over the attachment controls.
        const uploadCase = attachments.locator('[data-upload-kind="case"]');
        await expect(uploadCase).toHaveAccessibleName(UPLOAD_CASE[lang]);
        await uploadCase.click({ trial: true, timeout: 5_000 });
      } finally { await context.close(); }
    });
  }
}

for (const lang of ["en", "ru", "uz", "uz-Cyrl"] as const) {
  test(`patient changes clear stale case/context and attachments consume editor space without moving Generate — ${lang}`, async ({ browser }) => {
    const context = await browser.newContext({ viewport: { width: 1440, height: 900 } });
    let releaseChart!: () => void;
    const chartReady = new Promise<void>((resolve) => { releaseChart = resolve; });
    try {
      const page = await context.newPage();
      await serveFurniture(page, lang, chartReady);
      await expect(page.locator("[data-composer-record]")).toContainText("Amlodipine");
      await page.locator("#composer-history").fill(longCase(lang));
      const before = await convergedGeometry(page, () => true, "first patient draft");
      expectDesktopFit(before, 1440);

      await page.locator('input[type="file"]').first().setInputFiles({
        name: "first-patient.txt", mimeType: "text/plain", buffer: Buffer.from("First patient synthetic discharge note."),
      });
      await expect(page.locator("[data-composer-uploads] [data-upload-item]")).toHaveCount(1);
      await page.locator("#composer-patient").fill("43");
      await expect(page.locator('main a[href*="patient-chart?patient_id=43"]')).toBeVisible();
      await expect(page.locator("#composer-history")).toHaveValue("");
      await expect(page.locator("[data-composer-uploads] [data-upload-item]")).toHaveCount(0);
      await expect(page.locator("[data-composer-record]")).not.toContainText("Amlodipine");
      await expect(page.locator('[data-testid="composer-generate"]')).toBeDisabled();
      const pending = await convergedGeometry(page, (g) => g.attachments === 0, "patient switch while chart is pending");
      releaseChart();
      await expect(page.locator("[data-composer-record]")).toContainText("Levetiracetam");
      await expect(page.locator("[data-composer-record]")).not.toContainText("Amlodipine");
      const loaded = await convergedGeometry(page, () => true, "second patient chart arrival");
      expectDesktopFit(loaded, 1440);
      expect(Math.abs(loaded.textarea.top - pending.textarea.top), "asynchronous chart arrival moves editor").toBeLessThanOrEqual(1);
      expect(Math.abs(loaded.textarea.height - pending.textarea.height), "asynchronous chart arrival resizes editor").toBeLessThanOrEqual(1);
      expect(Math.abs(loaded.generate.top - pending.generate.top), "asynchronous chart arrival moves Generate").toBeLessThanOrEqual(1);

      await page.locator('input[type="file"]').first().setInputFiles({
        name: "second-patient.txt", mimeType: "text/plain", buffer: Buffer.from("Second patient synthetic discharge note."),
      });
      await present(page.locator("[data-composer-uploads] [data-upload-item]"), 1);
      const attached = await convergedGeometry(page, (g) => g.attachments === 1 && g.attachmentsRow.height > loaded.attachmentsRow.height + 2, "second patient attachment");
      // The documents section is its own section under the case (8c863cd1):
      // a listed file grows that section, inside the panel's scrolling body,
      // and takes nothing from the editor, which keeps its box; the pinned
      // footer and Generate stay where they were.
      expect(Math.abs(attached.textarea.height - loaded.textarea.height), `attachment resizes the editor ${JSON.stringify({ loaded, attached })}`).toBeLessThanOrEqual(1);
      expect(attached.textarea.height, "the editor keeps its floor").toBeGreaterThanOrEqual(95);
      expect(attached.attachmentsRow.top, "the list is under the case, never over it").toBeGreaterThanOrEqual(attached.textarea.bottom - 0.5);
      expect(Math.abs(attached.generate.top - loaded.generate.top), "attachment pushes Generate").toBeLessThanOrEqual(1);
      expect(Math.abs(attached.textarea.top - loaded.textarea.top), "attachment shifts editor start").toBeLessThanOrEqual(1);
      expectDesktopFit(attached, 1440);
    } finally { releaseChart(); await context.close(); }
  });
}
