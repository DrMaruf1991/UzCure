/**
 * COMMUNITY CARE TRUTH — the reproduction barrier for the GP, patronage-nurse
 * and caregiver surfaces, measured in real Google Chrome.
 *
 * WHY THIS EXISTS, AND WHY IT IS NOT A SCREENSHOT
 *
 * Twenty routes belong to the three community roles. They are the surfaces a
 * family doctor, a patronage nurse and a relative read, and they carry the
 * product's least-supervised clinical text: a visit's vitals, a red flag, a
 * territorial handover state. Measured on 432dda3a they shared four defects,
 * and every one of them is a property of the running page rather than of how it
 * looks, so every one of them is asserted here rather than photographed:
 *
 *   unlabelled-absence      A cell says a value is absent by printing an em
 *                           dash and nothing else. To a reader that is the
 *                           table convention; to assistive technology it is
 *                           either silence or the word "dash". The product
 *                           already ships the primitive that says both at once
 *                           (`Absent`: the dash aria-hidden, the words in
 *                           sr-only). Eleven call sites across these three
 *                           roles printed the bare string instead.
 *
 *   untraceable-figure      A figure on screen that names no response field, or
 *                           names one that is in no response the page received.
 *                           Every metric value declares its provenance through
 *                           `data-uz-source`, and the fixtures below
 *                           deliberately OMIT the numeric fields the backend
 *                           schema marks optional — so a figure rendered for one
 *                           of them was manufactured by the browser.
 *                           `countFrom(value)` defaults to 0, which is how a
 *                           field the server never sent was printed as "0 days",
 *                           "0 points": the absent-vs-zero falsehood PR #94
 *                           removed from the outcomes summary, still live on the
 *                           caregiver's progress page.
 *
 *   raw-enum                A backend enum reaching the screen unmapped
 *                           ("red_flag", "follow_up") or an English-only
 *                           clinical abbreviation (BP, HR, SpO2, Temp) rendered
 *                           while the page is in Russian or Uzbek. Both are
 *                           translation defects that no locale file can fix,
 *                           because the string never went through the
 *                           dictionary.
 *
 *   pill-sentence           A status chip — `border-radius: 999px`, sized for
 *                           one or two words — carrying a sentence or a run of
 *                           five vital signs. A lozenge is a shape that means
 *                           "one short state"; wrapped to three lines in
 *                           uz-Cyrl it means nothing at all. Measured as the
 *                           chip's own text spanning more than one line box.
 *
 * Plus the geometry floor every workspace screen owes, measured the same way as
 * the metric-strip barrier: mid-word breaks, the licence that permits them,
 * anything painted under 12px, sideways document scroll, console errors.
 *
 * THE DATA IS A FIXTURE, DELIBERATELY. The local database holds one tidy
 * patient with every field present, which is the one state these screens do not
 * need help with. The fixtures hold what a community caseload actually holds:
 * absent schedules, omitted optional counts, unmapped enums, severe vitals the
 * screen may not judge, and four-language text at its longest.
 *
 * NOTHING HERE ASSERTS A CLINICAL VALUE. It asserts that the screen said only
 * what the fixture said, and laid it out legibly in four languages.
 *
 *   node scripts/check-community-care-truth.mjs <appOrigin> <apiOrigin> [lang] [--routes=a,b]
 */
import { chromium } from "playwright";
import { browserBarrierArgs, installNodeBarrier } from "./lib/production-barrier.mjs";

installNodeBarrier();

const argv = process.argv.slice(2);
const flags = argv.filter((a) => a.startsWith("--"));
const [app, api, only] = argv.filter((a) => !a.startsWith("--"));
if (!app || !api) {
  console.log("usage: node scripts/check-community-care-truth.mjs <app> <api> [lang] [--routes=a,b] [--viewports=1]");
  process.exit(2);
}
const routeFilter = (flags.find((f) => f.startsWith("--routes=")) || "").slice(9).split(",").filter(Boolean);
const oneViewport = flags.includes("--viewports=1");

/* The eight P0 desktop profiles, plus Chrome zoom. Zoom does not resize the
   window: it shrinks the CSS viewport, so 125% of 1366x768 is 1093x614 and
   150% is 911x512. Those two rows ARE the zoom requirement. */
const VIEWPORTS = (oneViewport ? [{ w: 1366, h: 768, name: "1366x768" }] : [
  { w: 1920, h: 1080, name: "1920x1080" },
  { w: 1600, h: 900, name: "1600x900" },
  { w: 1536, h: 864, name: "1536x864" },
  { w: 1440, h: 900, name: "1440x900" },
  { w: 1366, h: 768, name: "1366x768" },
  { w: 1365, h: 768, name: "1365x768" },
  { w: 1280, h: 800, name: "1280x800" },
  { w: 1180, h: 720, name: "1180x720" },
  { w: 1093, h: 614, name: "1366@125%" },
  { w: 911, h: 512, name: "1366@150%" },
]);
const LANGS = only ? [only] : ["en", "ru", "uz", "uz-Cyrl"];

/* ------------------------------------------------------------- fixtures -- */

/* Longest-translation stress: the names and free text are the lengths real
   Uzbek records reach, so containers are measured against the copy they will
   actually hold rather than against "Test Patient". */
const PATIENT = { id: 4101, name: "Nurmuhammadjon Abdurahmonov-Toshkentboyev" };
const ADDRESS = "Toshkent shahri, Chilonzor tumani, 9-kvartal, 14-uy, 27-xonadon";

const territoryItem = (queue, state) => ({
  assignment_id: 8801,
  patient_id: PATIENT.id,
  patient_name: PATIENT.name,
  handover_state: state,
  queue,
  acknowledged_at: null,
  first_contact_at: null,
  territory: { id: 7, code: "chilonzor_9", name: "Chilonzor 9-kvartal hududiy uchastkasi" },
  organization: { id: 3, code: "fp_chilonzor", name: "Chilonzor oilaviy poliklinikasi" },
  access_basis: "named_holder",
});

/* Every `summary.total` below is the SERVER's own count, and it deliberately
   differs from `items.length` where a queue is paginated. A screen that prints
   its own array length instead of the served total is printing a number the
   server did not state. */
const FIXTURES = [
  ["**/api/territory/today*", { items: [territoryItem("handover", "preparing_discharge")], summary: { total: 1 } }],
  ["**/api/territory/patients*", { items: [territoryItem("handover", "preparing_discharge"), { ...territoryItem("follow_up", "home"), assignment_id: 8802, patient_id: 4102, patient_name: "Zulayho Rahmatullayeva" }], summary: { total: 2 } }],
  ["**/api/territory/queues/acknowledgement*", { items: [], summary: { total: 0 } }],
  ["**/api/territory/queues/handover*", { items: [territoryItem("handover", "local_team_assigned")], summary: { total: 1 } }],
  ["**/api/territory/queues/follow_up*", { items: [{ ...territoryItem("follow_up", "home"), assignment_id: 8802 }], summary: { total: 1 } }],
  /* version_number and current_phase_number are present; total_phases is NOT.
     "Phase 2 of ?" must not become "Phase 2 of 0". */
  ["**/api/territory/care-plans", { items: [{ plan_id: 91, patient_id: PATIENT.id, patient_name: PATIENT.name, status: "delivered", version_number: 2, current_phase_number: 2, total_phases: null, approved_at: "2026-09-11T08:00:00+05:00", delivered_at: "2026-09-11T09:00:00+05:00", access_basis: "named_holder" }], summary: { total: 1 } }],
  ["**/api/territory/care-plans/*", { plan_id: 91, patient_id: PATIENT.id, patient_name: PATIENT.name, status: "delivered", version_number: 2, current_phase_number: 2, total_phases: null, diagnosis: null, duration_weeks: null, phases: [{ phase_number: 2, phase_name: "Funksional tiklanish bosqichi", clinical_goals: "Mustaqil yurishni tiklash", entry_criteria: null, exit_criteria: null, regression_criteria: null, is_current: true, exercises: [{ name: "Yonboshga yotgan holda sonni uzoqlashtirish", instructions: null, sets: null, reps: null, hold_seconds: null, duration_minutes: null, frequency: null, days_per_week: null, stop_if_pain_exceeds: null, precautions: null, contraindications: null }] }] }],
  ["**/api/territory/alerts*", { items: [{ alert_id: 55, patient_id: PATIENT.id, patient_name: PATIENT.name, alert_type: "red_flag", severity: "critical", message: "", acknowledged_at: null, created_at: null }], summary: { total: 1 } }],

  ["**/api/nurse/patients*", [{ patient_id: PATIENT.id, patient_name: PATIENT.name, full_name: PATIENT.name }]],
  /* One completed visit carrying severe vitals, and one scheduled visit with
     no time and no address. The screen may not judge the first, and may not
     print a time for the second. */
  ["**/api/nurse-visits/**", [
    { id: 71, patient_id: PATIENT.id, patient_name: PATIENT.name, patient_address: ADDRESS, visit_type: "patronage", scheduled_date: "2026-09-18", scheduled_time: "16:30", status: "completed", priority: "high", outcome: "Bemor uy sharoitida kuzatuvda qoldirildi", vitals: { blood_pressure: "182/112", heart_rate: 118, temperature: 38.4, oxygen_saturation: 89, pain_level: 7 } },
    { id: 72, patient_id: 4102, patient_name: "Zulayho Rahmatullayeva", patient_address: null, visit_type: "medication_check", scheduled_date: "2026-09-18", scheduled_time: null, status: "scheduled", priority: "medium", outcome: null, vitals: null },
  ]],
  ["**/api/notifications/**", { total: 1, limit: 50, offset: 0, unread_count: 1, items: [{ id: 9, title: "Patronaj tashrifi rejalashtirildi", body: "", priority: "high", read: false, created_at: null }] }],

  ["**/api/caregivers/dashboard*", { patients: [{ patient_id: PATIENT.id, patient_name: PATIENT.name, relationship: "family", permissions: { can_view_progress: true, can_view_exercises: true, can_view_pain_reports: false, can_message_doctor: false } }], alerts: null }],
  /* current_streak, total_points and level are ABSENT, and the compliance
     denominator is absent too. Four figures the screen has no basis for. */
  ["**/api/caregivers/patient/*/progress*", { patient_id: PATIENT.id, recent_compliance: { completed: null, total: null, rate: null } }],
  ["**/api/caregivers/my/alerts*", { alerts: [{ id: 12, patient_id: PATIENT.id, alert_type: "red_flag", severity: "critical", title: "Nafas qisilishi kuchaygan", message: "", created_at: "2026-09-18T06:00:00+05:00", read_at: null }], total: null }],
  /* A task with no prescribed dosage and no safety ceiling: the caregiver
     screen must not fill either gap with a zero. */
  ["**/api/caregivers/tasks/today*", { tasks: [{ id: 31, patient_id: PATIENT.id, exercise_name: "Yonboshga yotgan holda sonni uzoqlashtirish", exercise_description: null, prescribed_sets: null, prescribed_reps: null, prescribed_duration_minutes: null, prescribed_hold_seconds: null, stop_if_pain_exceeds: null, precautions: null, contraindications: null, status: "pending", is_completed: false, scheduled_date: "2026-09-18" }] }],
];

/**
 * Which response fields a page actually received, and whether each carried a
 * value. This is what makes "every number traces to the API response" an
 * assertion rather than a promise: a figure names its field through
 * `data-uz-source`, and the name is checked against the bytes that arrived.
 *
 *   `summary.total`         the key `total`, non-null, somewhere in a body
 *   `vitals.blood_pressure` the key `blood_pressure`, non-null, in any row
 *   `nurse-visits.length`   any array in any body — counting the rows that
 *                           arrived IS reading the response
 *   `patients[].permissions.can_view_progress`
 *                           the leaf key, non-null, in any row
 *
 * A field the fixture deliberately omits therefore fails, which is exactly the
 * absent-vs-zero defect: the screen printed "0" where the server said nothing.
 */
function fieldsIn(value, out = new Set()) {
  if (value === null || value === undefined) return out;
  if (Array.isArray(value)) {
    out.add("<any-array>");
    for (const v of value) fieldsIn(v, out);
    return out;
  }
  if (typeof value === "object") {
    for (const [k, v] of Object.entries(value)) {
      if (v !== null && v !== undefined) out.add(k);
      fieldsIn(v, out);
    }
    return out;
  }
  return out;
}

/* -------------------------------------------------------------- the probe -- */

const PROBE = ({ served, lang }) => {
  const out = {};
  const add = (cat, msg) => { (out[cat] = out[cat] || []).push(msg); };
  const px = (v) => parseFloat(v) || 0;
  const main = document.getElementById("uz-main");
  if (!main) { add("no-main", "the workspace shell did not render"); return out; }

  const visible = (el) => {
    const cs = getComputedStyle(el);
    if (cs.display === "none" || cs.visibility === "hidden") return false;
    const r = el.getBoundingClientRect();
    return r.width > 0.5 && r.height > 0.5;
  };
  const shorten = (s) => (s || "").replace(/\s+/g, " ").trim().slice(0, 44);

  /* ---- 1. absence must be readable by a machine as well as by an eye ---- */
  /* The em dash, the en dash and the hyphen-as-placeholder all say "nothing
     here" to a sighted reader and nothing at all to a screen reader. A dash is
     compliant when it is aria-hidden AND the element that owns it also carries
     words for assistive technology — which is exactly what `Absent` emits. */
  const DASH_ONLY = /^[—–-]$/;
  const walker = document.createTreeWalker(main, NodeFilter.SHOW_TEXT);
  for (let node = walker.nextNode(); node; node = walker.nextNode()) {
    const text = (node.nodeValue || "").trim();
    if (!DASH_ONLY.test(text)) continue;
    const parent = node.parentElement;
    if (!parent || !visible(parent)) continue;
    const hidden = parent.closest("[aria-hidden='true']");
    if (!hidden) { add("unlabelled-absence", `bare "${text}" in <${parent.tagName.toLowerCase()}> with no assistive text`); continue; }
    // The words must live outside the aria-hidden subtree, next to the dash.
    const owner = hidden.parentElement;
    const spoken = owner ? (owner.querySelector(".sr-only")?.textContent || owner.getAttribute("aria-label") || "") : "";
    if (!spoken.trim()) add("unlabelled-absence", `hidden "${text}" with no spoken equivalent beside it`);
  }

  /* ---- 2. every figure names the response field it came from ---- */
  /* A figure is a value cell in a metric strip, or the value of a metric tile.
     Both are read as measurements, and a measurement that cannot be traced to a
     response is the one thing this product is not allowed to print. */
  const figures = [
    ...main.querySelectorAll(".dashboard-session-summary strong, .dashboard-session-summary dd"),
    /* A tile marks its value explicitly. It is found from the tile, never by
       sibling position: the Align UI tile reads label-then-value, and the old
       previousElementSibling lookup landed on the icon disc and checked
       nothing at all. */
    ...main.querySelectorAll(".uz-kpi [data-uz-metric-value]"),
  ];
  const servedFields = new Set(served);
  for (const figure of figures) {
    if (!visible(figure)) continue;
    /* An absence is always allowed: `Absent` states that the server said
       nothing, which is the honest answer and needs no field behind it. */
    if (figure.querySelector(".sr-only") && figure.querySelector("[aria-hidden='true']")) continue;
    const text = shorten(figure.textContent);
    if (!text) continue;
    const source = figure.getAttribute("data-uz-source");
    if (!source) { add("untraceable-figure", `"${text}" names no response field`); continue; }
    const leaf = source.split(".").pop();
    /* `alerts.length` and `alerts[].read_at` are both counts OVER the rows that
       arrived, and counting rows is reading the response. The second form is
       satisfied by the array alone, deliberately: "unread" counts the rows
       whose read_at is absent, so demanding that read_at be present would
       refuse the very state being counted. A plain dotted field is not a count
       and must name a value the response actually carried. */
    const counted = leaf === "length" || source.includes("[]");
    const known = counted ? servedFields.has("<any-array>") : servedFields.has(leaf);
    if (!known) add("untraceable-figure", `"${text}" claims ${source}, which is in no response`);
  }

  /* ---- 3. no backend enum and no English-only clinical token ---- */
  const RAW_ENUM = /(^|\s)[a-z]{2,}_[a-z_]{2,}(\s|$)/;
  const ENGLISH_CLINICAL = /(^|[\s(])(BP|HR|SpO2|Temp|Pain)([\s:)]|$)/;
  for (const el of main.querySelectorAll("*")) {
    if (el.children.length || !visible(el)) continue;
    const text = (el.textContent || "").trim();
    if (!text) continue;
    if (RAW_ENUM.test(text)) add("raw-enum", `"${shorten(text)}" is an unmapped backend value`);
    if (lang !== "en" && ENGLISH_CLINICAL.test(text)) {
      add("raw-enum", `"${shorten(text)}" keeps an English clinical abbreviation in ${lang}`);
    }
  }

  /* ---- 4. a lozenge holds a state, not a sentence ---- */
  for (const chip of main.querySelectorAll(".status, .status-pill, .uz-chip")) {
    if (!visible(chip)) continue;
    const cs = getComputedStyle(chip);
    if (px(cs.borderTopLeftRadius) < 100) continue; // not a lozenge
    const rect = chip.getBoundingClientRect();
    const lineHeight = px(cs.lineHeight) || px(cs.fontSize) * 1.35;
    const lines = Math.max(1, Math.round((rect.height - px(cs.paddingTop) - px(cs.paddingBottom)) / lineHeight));
    if (lines > 1) add("pill-sentence", `chip "${shorten(chip.textContent)}" wraps to ${lines} lines`);
  }

  /* ---- 5. the geometry floor every workspace screen owes ---- */
  const brokenWords = (root) => {
    const found = [];
    const w = document.createTreeWalker(root, NodeFilter.SHOW_TEXT);
    for (let node = w.nextNode(); node; node = w.nextNode()) {
      const parent = node.parentElement;
      if (!parent || parent.closest("[aria-hidden='true']") || !visible(parent)) continue;
      for (const m of (node.nodeValue || "").matchAll(/[^\s‑-]{4,}/gu)) {
        const range = document.createRange();
        range.setStart(node, m.index);
        range.setEnd(node, m.index + m[0].length);
        const rects = [...range.getClientRects()].filter((r) => r.width > 0.5 && r.height > 0.5);
        if (new Set(rects.map((r) => Math.round(r.top))).size > 1) found.push(m[0]);
      }
    }
    return found;
  };
  for (const word of new Set(brokenWords(main))) add("mid-word-break", `"${word}" is broken across two lines`);

  for (const el of main.querySelectorAll("*")) {
    if (el.children.length || !visible(el)) continue;
    const text = (el.textContent || "").trim();
    if (!text || el.closest(".sr-only") || el.matches(".sr-only")) continue;
    const cs = getComputedStyle(el);
    const size = px(cs.fontSize);
    if (size < 11.5) add("legible-minimum", `"${shorten(text)}" painted at ${size.toFixed(1)}px`);
    if (/anywhere|break-word/.test(cs.overflowWrap) || cs.wordBreak === "break-all" ||
        (cs.hyphens && cs.hyphens !== "none" && cs.hyphens !== "manual")) {
      add("break-licence", `"${shorten(text)}" may break mid-word (overflow-wrap:${cs.overflowWrap} word-break:${cs.wordBreak})`);
    }
  }

  const de = document.documentElement;
  if (de.scrollWidth > de.clientWidth + 1) add("overflow", `document scrolls sideways ${de.scrollWidth} > ${de.clientWidth}`);
  if (main.scrollWidth > main.clientWidth + 1) add("overflow", `main scrolls sideways ${main.scrollWidth} > ${main.clientWidth}`);
  return out;
};

/* ------------------------------------------------------------- the routes -- */

const SCREENS = [
  { role: "gp", path: "/dashboard/gp-today" },
  { role: "gp", path: "/dashboard/gp-population" },
  { role: "gp", path: "/dashboard/gp-patients" },
  { role: "gp", path: "/dashboard/gp-alerts" },
  /* Four GP routes no sidebar links to. They are reached from the queue
     navigation on Today and Territorial patients, and they are measured here
     precisely because a menu-driven sweep cannot see them. */
  { role: "gp", path: "/dashboard/gp-care-plans" },
  { role: "gp", path: "/dashboard/gp-follow-ups" },
  { role: "gp", path: "/dashboard/gp-newly-enrolled" },
  { role: "gp", path: "/dashboard/gp-returning-home" },
  { role: "nurse", path: "/dashboard/nurse" },
  { role: "nurse", path: "/dashboard/nurse-today" },
  { role: "nurse", path: "/dashboard/nurse-patients" },
  { role: "nurse", path: "/dashboard/nurse-home-visits" },
  { role: "nurse", path: "/dashboard/nurse-alerts" },
  { role: "nurse", path: "/dashboard/nurse-documentation" },
  { role: "caregiver", path: "/dashboard/caregiver" },
  { role: "caregiver", path: "/dashboard/caregiver-today" },
  { role: "caregiver", path: "/dashboard/caregiver-plan" },
  { role: "caregiver", path: "/dashboard/caregiver-reminders" },
  { role: "caregiver", path: "/dashboard/caregiver-progress" },
  { role: "caregiver", path: "/dashboard/caregiver-red-flags" },
].filter((s) => !routeFilter.length || routeFilter.some((r) => s.path.includes(r)));

const browser = await chromium.launch({ args: browserBarrierArgs(), channel: "chrome" });
const context = await browser.newContext({ viewport: { width: 1440, height: 900 } });
const page = await context.newPage();

/* The fixture is served to the page and recorded, so the numeral assertion
   compares the screen against the very bytes the screen received. */
let servedFields = new Set();
for (const [pattern, body] of FIXTURES) {
  await page.route(pattern, async (route) => {
    if (route.request().method() !== "GET") return route.continue();
    fieldsIn(body, servedFields);
    /* no-store, because a fixture served from Chrome's memory cache never
       reaches this handler again — and a run that did not observe the response
       cannot honestly assert what the response contained. */
    await route.fulfill({
      status: 200,
      contentType: "application/json",
      headers: { "cache-control": "no-store, max-age=0" },
      body: JSON.stringify(body),
    });
  });
}

let consoleErrors = [];
page.on("console", (m) => {
  if (m.type() !== "error") return;
  const t = m.text();
  /* A designed 401 (the shell's pre-sign-in session probe) and a designed 403
     (the GP handover inbox asking an organisation this account is not a member
     of, which the screen renders as a stated "not a member" panel) are logged
     by Chrome's network stack, not thrown by the app. They are answers, not
     defects. Anything else on a measured screen is. */
  if (/session-context/.test(t) || /status of 40[13]/.test(t)) return;
  consoleErrors.push(t.slice(0, 140));
});

await page.goto(`${app}/dashboard`, { waitUntil: "domcontentloaded" });
const sessions = new Map();
for (const role of [...new Set(SCREENS.map((s) => s.role))]) {
  const status = await page.evaluate(async ({ api, role }) => {
    const r = await fetch(`${api}/api/auth/workspace-access`, {
      method: "POST", credentials: "include",
      headers: { "Content-Type": "application/json" }, body: JSON.stringify({ role }),
    });
    return r.status;
  }, { api, role });
  sessions.set(role, status);
  if (status !== 200) { console.log(`workspace-access ${role}: ${status}`); await browser.close(); process.exit(2); }
}

const ledger = new Map();
let cells = 0;
let rendered = 0;
console.log(`app ${app}\n`);
console.log(`${"screen".padEnd(34)}${"lang".padEnd(9)}${"viewport".padEnd(12)}  defects`);
console.log("-".repeat(108));

let currentRole = null;
for (const screen of SCREENS) {
  for (const lang of LANGS) {
    /* One navigation per (screen, language); the ten profiles are then measured
       by resizing, which is what a reader's window actually does and what the
       CSS is supposed to answer. */
    if (currentRole !== screen.role) {
      await page.evaluate(async ({ api, role }) => {
        await fetch(`${api}/api/auth/workspace-access`, {
          method: "POST", credentials: "include",
          headers: { "Content-Type": "application/json" }, body: JSON.stringify({ role }),
        });
      }, { api, role: screen.role });
      currentRole = screen.role;
    }
    servedFields = new Set();
    await page.goto(`${app}${screen.path}`, { waitUntil: "domcontentloaded" });
    await page.evaluate((l) => {
      try { localStorage.setItem("uzcure.lang", l); localStorage.setItem("myrehab_lang", l); } catch { /* private mode */ }
    }, lang);
    consoleErrors = [];
    await page.reload({ waitUntil: "domcontentloaded" });
    const drew = await page.waitForSelector("#uz-main", { timeout: 45000 }).then(() => true).catch(() => false);
    if (!drew) {
      cells += VIEWPORTS.length;
      const L = ledger.get("did-not-render") || { n: 0, where: new Set(), sample: screen.path };
      L.n += 1; L.where.add(`${screen.path}/${lang}`); ledger.set("did-not-render", L);
      console.log(`${screen.path.padEnd(34)}${lang.padEnd(9)}${"(all)".padEnd(12)}  DID NOT RENDER`);
      continue;
    }
    await page.waitForTimeout(700);
    const served = [...servedFields];
    if (flags.includes("--debug")) console.log(`  served fields for ${screen.path}: ${served.join(" ") || "(none — the fixture never matched)"}`);
    for (const vp of VIEWPORTS) {
      await page.setViewportSize({ width: vp.w, height: vp.h });
      await page.waitForTimeout(90);
      cells += 1;
      rendered += 1;
      const found = await page.evaluate(PROBE, { served, lang });
      if (consoleErrors.length) found.console = [...new Set(consoleErrors)];
      let n = 0;
      for (const [cat, msgs] of Object.entries(found)) {
        n += msgs.length;
        const L = ledger.get(cat) || { n: 0, where: new Set(), sample: msgs[0], each: new Map() };
        L.n += msgs.length; L.where.add(`${screen.path}/${lang}/${vp.name}`);
        for (const msg of msgs) if (!L.each.has(msg)) L.each.set(msg, `${screen.path} ${lang} ${vp.name}`);
        ledger.set(cat, L);
      }
      if (n) console.log(`${screen.path.padEnd(34)}${lang.padEnd(9)}${vp.name.padEnd(12)}  ${n}  ${Object.keys(found).join(", ")}`);
    }
  }
}

console.log(`\nCOMMUNITY CARE TRUTH — ${cells} cells measured, ${rendered} rendered\n`);
console.log(`${"category".padEnd(22)}${"occurrences".padStart(12)}${"cells".padStart(8)}  example`);
console.log("-".repeat(116));
let total = 0;
for (const [cat, L] of [...ledger.entries()].sort((a, b) => b[1].n - a[1].n)) {
  total += L.n;
  console.log(`${cat.padEnd(22)}${String(L.n).padStart(12)}${String(L.where.size).padStart(8)}  ${String(L.sample).slice(0, 68)}`);
}
if (!total) console.log(`${"(none)".padEnd(22)}${"0".padStart(12)}${"0".padStart(8)}`);
console.log("-".repeat(116));
console.log(`${"TOTAL".padEnd(22)}${String(total).padStart(12)}${String(cells).padStart(8)}  across ${ledger.size} categories`);
if (flags.includes("--verbose")) {
  for (const [cat, L] of ledger) {
    console.log(`\n${cat}`);
    for (const [msg, where] of L.each) console.log(`  ${where.padEnd(48)} ${msg}`);
  }
}
await browser.close();
process.exit(total ? 1 : 0);
