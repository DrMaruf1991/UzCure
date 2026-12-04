/**
 * METRIC STRIP GEOMETRY — the reproduction barrier for ledger defects 1, 2, 3,
 * 5 and 6, measured in real Google Chrome.
 *
 * WHY THIS EXISTS, AND WHY IT IS NOT A SCREENSHOT
 *
 * The ledger records that doctor monitoring breaks its labels mid-word
 * ("Unresol/ved alerts", "adheren/ce") and stacks its values into four-line
 * towers ("No/7-/day/data"), and that a fix for it — `repeat(auto-fit,
 * minmax(9.5rem, 1fr))` — was already in the production build and not working.
 *
 * Measured on 432dda3a, the fix was not losing a cascade fight. It matched, it
 * won, and it resolved to 201.66px columns at 1920x1080. It only ever applied
 * to ONE of the three markup shapes that share this class name. The other two
 * were laid out by a rule whose column minimum had been deleted
 * (`grid-auto-columns: minmax(7.5rem, 1fr)` -> `minmax(0, 1fr)`, 0b747e8d) and
 * which carried `overflow-wrap: anywhere` on every label and every value — a
 * standing licence to break a word in half at any width.
 *
 * So the assertions below are about MEASURED PROPERTIES of the running page,
 * not about how it looks:
 *
 *   mid-word-break     a word's own client rects span more than one line box.
 *                      Generic over every label and value on the screen: no
 *                      hard-coded string list, so it protects copy nobody has
 *                      written yet, in languages nobody has added yet.
 *   break-licence      computed overflow-wrap / word-break / hyphens still
 *                      permit a mid-word break, whether or not one happened at
 *                      this particular width. This is the one that fails on
 *                      432dda3a at every cell of the matrix, because the
 *                      licence is unconditional.
 *   minimum-inline     a metric cell narrower than the minimum the tokens
 *                      promise (--metric-label-min / --metric-value-min).
 *   value-tower        a value wrapping past two lines.
 *   legible-minimum    anything in a strip painted below 12px.
 *   tabular-figures    a value without tabular-nums: figures that jitter
 *                      horizontally between polls are a clinical defect.
 *   row-height         cards in one grid row disagreeing about their height.
 *   overflow           the document scrolling sideways.
 *   console            any console error on the measured screen.
 *
 * THE DATA IS A FIXTURE, DELIBERATELY. Geometry must be reproducible, and the
 * local database happens to hold three tidy patients with every measurement
 * present. The fixture holds what the live screen holds: absent 7-day pain,
 * absent adherence, missing plans, and enough patients to make the card grid
 * wrap. Nothing here asserts a clinical value — only how the screen lays out
 * what the server said.
 *
 *   node scripts/check-metric-strip-geometry.mjs <appOrigin> <apiOrigin> [lang]
 */
import { chromium } from "playwright";
import { browserBarrierArgs, installNodeBarrier } from "./lib/production-barrier.mjs";

// Production network barrier: Node calls and the Chrome launched below cannot
// reach uzcure.com outside UZCURE_LIVE_READ=1.
installNodeBarrier();

const [app, api, only] = process.argv.slice(2);
if (!app || !api) {
  console.log("usage: node scripts/check-metric-strip-geometry.mjs <app> <api> [lang]");
  process.exit(2);
}

/* The eight P0 desktop profiles, plus Chrome zoom. Zoom does not resize the
   window: it shrinks the CSS viewport, so 125% of 1366x768 is 1093x614 and
   150% is 911x512. Those two rows ARE the zoom requirement. */
const VIEWPORTS = [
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
];
const LANGS = only ? [only] : ["en", "ru", "uz", "uz-Cyrl"];

/* Absent measurements and missing plans are the states the screen exists to
   show truthfully, so they are the states it is measured in. */
const WORKLOAD = {
  total_patients: 5,
  critical_count: 2,
  high_count: 1,
  moderate_count: 1,
  low_count: 1,
  patients: [1, 2, 3, 4, 5].map((i) => ({
    patient_id: i,
    patient_name: ["Aziz Karimov", "Alex Morgan", "Nilufar Rashidova", "Dilshod Yusupov", "Kamola Tashkentova"][i - 1],
    risk_score: 90 - i * 7,
    risk_level: i <= 2 ? "critical" : i === 3 ? "high" : "low",
    unresolved_alerts: [89, 12, 4, 0, 0][i - 1],
    avg_pain_7d: i % 2 ? null : 6,
    adherence_rate_7d: i % 2 ? null : 42,
    abnormal_labs: i === 1 ? 3 : 0,
    days_since_activity: null,
    active_plan: i % 2 === 0,
    top_concern: "unresolved_alerts",
    top_concern_code: i <= 3 ? "unresolved_alerts" : "missing_plan",
    top_concern_count: [89, 12, 4, 0, 0][i - 1],
    task_safety_flags: [],
    data_state: i % 2 ? null : "observed",
  })),
};

const PROBE = () => {
  const out = {};
  const add = (cat, msg) => { (out[cat] = out[cat] || []).push(msg); };
  const px = (v) => parseFloat(v) || 0;
  /* The furthest a value may sit from its own label's last glyph. The rule
     that caused this measured 572px at its worst across settings / monitoring
     / inbox in en and ru at 1920 and 1366; the replacement measures 108px at
     its worst on the same matrix. 160px leaves the column gap and a long
     translation room to breathe while still failing the whole defect class. */
  const PAIR_GAP_MAX = 160;
  const strips = [...document.querySelectorAll(".dashboard-session-summary, .generation-live-metrics")];
  if (!strips.length) { add("no-strip", "no metric strip rendered on this screen"); return out; }

  /* A word that occupies more than one line box has been broken inside itself.
     Ranges are measured per word so this needs no list of known labels: it
     holds for any copy, in any language, including copy added later. */
  const brokenWords = (el) => {
    const found = [];
    const walker = document.createTreeWalker(el, NodeFilter.SHOW_TEXT);
    let node;
    while ((node = walker.nextNode())) {
      const parent = node.parentElement;
      if (!parent || parent.closest("[aria-hidden='true']")) continue;
      const cs = getComputedStyle(parent);
      if (cs.display === "none" || cs.visibility === "hidden") continue;
      const text = node.nodeValue || "";
      const re = /[^\s ‑-]{4,}/gu;
      let m;
      while ((m = re.exec(text))) {
        const range = document.createRange();
        range.setStart(node, m.index);
        range.setEnd(node, m.index + m[0].length);
        const rects = [...range.getClientRects()].filter((r) => r.width > 0.5 && r.height > 0.5);
        const lines = new Set(rects.map((r) => Math.round(r.top)));
        if (lines.size > 1) found.push(m[0]);
      }
    }
    return found;
  };

  for (const strip of strips) {
    const sc = getComputedStyle(strip);
    const labelMin = px(sc.getPropertyValue("--metric-label-min")) ||
      px(getComputedStyle(document.documentElement).getPropertyValue("--metric-label-min")) ||
      /* Pre-token builds promise nothing; hold them to the same measured floor
         so the barrier states one requirement, not two. */
      7.5 * px(getComputedStyle(document.documentElement).fontSize || "16px");
    const valueMin = px(sc.getPropertyValue("--metric-value-min")) ||
      px(getComputedStyle(document.documentElement).getPropertyValue("--metric-value-min")) ||
      4.5 * px(getComputedStyle(document.documentElement).fontSize || "16px");

    for (const word of brokenWords(strip)) {
      add("mid-word-break", `"${word}" is broken across two lines`);
    }

    const cells = [...strip.querySelectorAll("span, strong, dt, dd")]
      .filter((e) => !e.querySelector("span, strong, dt, dd"))
      .filter((e) => (e.textContent || "").trim().length > 0)
      .filter((e) => !e.closest(".sr-only") && !e.matches(".sr-only"));

    for (const cell of cells) {
      const cs = getComputedStyle(cell);
      const rect = cell.getBoundingClientRect();
      const isValue = cell.matches("strong, dd") || !!cell.closest("strong, dd");
      const text = (cell.textContent || "").replace(/\s+/g, " ").trim().slice(0, 30);

      /* The licence, independent of whether it was exercised at this width. */
      if (/anywhere|break-word/.test(cs.overflowWrap) || cs.wordBreak === "break-all" ||
          (cs.hyphens && cs.hyphens !== "none" && cs.hyphens !== "manual")) {
        add("break-licence",
          `"${text}" may break mid-word (overflow-wrap:${cs.overflowWrap} word-break:${cs.wordBreak} hyphens:${cs.hyphens})`);
      }

      const size = px(cs.fontSize);
      if (size < 11.5) add("legible-minimum", `"${text}" painted at ${size.toFixed(1)}px`);

      if (rect.width > 0.5) {
        const floor = isValue ? valueMin : labelMin;
        /* A cell may be narrower than its track's minimum only when the whole
           strip is narrower than one pair, which is a container problem, not a
           track problem. */
        if (rect.width + 1 < floor && strip.getBoundingClientRect().width > floor * 2) {
          add("minimum-inline",
            `${isValue ? "value" : "label"} "${text}" is ${Math.round(rect.width)}px, under the ${Math.round(floor)}px the tokens promise`);
        }
      }

      const lineHeight = px(cs.lineHeight) || size * 1.35;
      const lines = Math.max(1, Math.round(rect.height / lineHeight));
      if (isValue && lines > 2) add("value-tower", `"${text}" wraps to ${lines} lines in ${Math.round(rect.width)}px`);
      if (!isValue && lines > 3) add("label-tower", `"${text}" wraps to ${lines} lines in ${Math.round(rect.width)}px`);

      if (isValue && !/tabular-nums/.test(cs.fontVariantNumeric)) {
        add("tabular-figures", `value "${text}" is not tabular (${cs.fontVariantNumeric})`);
      }
    }

    /* A PAIR MUST READ AS A PAIR. Every assertion above is a floor -- no cell
       too narrow, no word broken, no text too small -- and a strip can satisfy
       all of them while a track grows so far past its content that the value
       lands at the other side of the screen. That is what `1.6fr`/`1fr` did:
       at 1920 the settings label's text ended at x=499 and its value began at
       x=1071, and with two pairs on one row the WRONG value sat nearer. The
       gap is measured between a label's last glyph and its value's first, not
       between their boxes, because the boxes were adjacent the whole time. */
    const textEdges = (el) => {
      const rg = document.createRange();
      rg.selectNodeContents(el);
      const rects = [...rg.getClientRects()].filter((r) => r.width > 0.5);
      const box = el.getBoundingClientRect();
      return rects.length
        ? { left: Math.min(...rects.map((r) => r.left)), right: Math.max(...rects.map((r) => r.right)) }
        : { left: box.left, right: box.right };
    };
    for (let i = 0; i < cells.length - 1; i += 1) {
      const label = cells[i];
      const value = cells[i + 1];
      const labelIsValue = label.matches("strong, dd") || !!label.closest("strong, dd");
      const valueIsValue = value.matches("strong, dd") || !!value.closest("strong, dd");
      if (labelIsValue || !valueIsValue) continue;
      const lr = label.getBoundingClientRect();
      const vr = value.getBoundingClientRect();
      if (Math.abs(vr.top - lr.top) > 24) continue;  // the pair wrapped to another row
      const gap = Math.round(textEdges(value).left - textEdges(label).right);
      if (gap > PAIR_GAP_MAX) {
        add("pair-separation",
          `"${(label.textContent || "").trim().slice(0, 24)}" and its value are ${gap}px apart (max ${PAIR_GAP_MAX}px)`);
      }
    }
  }

  /* Cards in one grid must share a height. Grid already equalises cards WITHIN
     a row, so measuring a single row can never fail; the ragged edge the ledger
     recorded as defect 5 is BETWEEN rows, and it is what makes a last row of
     one card read as a card that fell off the grid rather than as a row of it
     (defect 6). So the comparison is across the whole grid. */
  for (const grid of document.querySelectorAll(".workflow-grid")) {
    const heights = [...grid.querySelectorAll(":scope > .workflow-card, :scope > article")]
      .map((card) => card.getBoundingClientRect().height)
      .filter((h) => h > 2)
      .map((h) => Math.round(h));
    if (heights.length < 2) continue;
    const spread = Math.max(...heights) - Math.min(...heights);
    if (spread > 1) add("card-height", `${heights.length} cards in one grid: ${Math.min(...heights)}px..${Math.max(...heights)}px, ${spread}px apart`);
  }

  const de = document.documentElement;
  if (de.scrollWidth > de.clientWidth + 1) {
    add("overflow", `document scrolls sideways ${de.scrollWidth} > ${de.clientWidth}`);
  }
  return out;
};

/* Monitoring is the ledger screen. Inbox and MyHub are here because the
   assertions must hold for the OTHER markup shapes too: inbox emits a flat
   three-pair run of <span>/<strong> siblings, MyHub emits two strips on one
   screen. `/dashboard` is deliberately absent — for a doctor it redirects to
   /dashboard/today and never paints a strip. */
const SCREENS = [
  { role: "doctor", path: "/dashboard/monitoring", wait: ".dashboard-session-summary" },
  { role: "doctor", path: "/dashboard/inbox", wait: ".dashboard-session-summary" },
  { role: "doctor", path: "/dashboard/news", wait: ".dashboard-session-summary" },
];

const browser = await chromium.launch({ args: browserBarrierArgs(), channel: "chrome" });
const context = await browser.newContext({ viewport: { width: 1440, height: 900 } });
const page = await context.newPage();
await page.route("**/doctor-workload/**", async (route) => {
  if (route.request().method() !== "GET") return route.continue();
  await route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify(WORKLOAD) });
});

let consoleErrors = [];
page.on("console", (m) => {
  if (m.type() !== "error") return;
  const t = m.text();
  /* The unauthenticated session probe the shell fires before sign-in is a
     designed 401, not a defect on the screen being measured. */
  if (/session-context/.test(t) || /status of 401/.test(t)) return;
  consoleErrors.push(t.slice(0, 140));
});

await page.goto(`${app}/dashboard`, { waitUntil: "domcontentloaded" });
for (const role of [...new Set(SCREENS.map((s) => s.role))]) {
  const status = await page.evaluate(async ({ api, role }) => {
    const r = await fetch(`${api}/api/auth/workspace-access`, {
      method: "POST", credentials: "include",
      headers: { "Content-Type": "application/json" }, body: JSON.stringify({ role }),
    });
    return r.status;
  }, { api, role });
  if (status !== 200) { console.log(`workspace-access ${role}: ${status}`); await browser.close(); process.exit(2); }
}

const ledger = new Map();
let cells = 0;
let rendered = 0;
console.log(`app ${app}\n`);
console.log(`${"viewport".padEnd(12)}${"lang".padEnd(9)}${"screen".padEnd(24)}  defects`);
console.log("-".repeat(96));

for (const vp of VIEWPORTS) {
  await page.setViewportSize({ width: vp.w, height: vp.h });
  for (const lang of LANGS) {
    for (const screen of SCREENS) {
      await page.goto(`${app}${screen.path}`, { waitUntil: "domcontentloaded" });
      await page.evaluate((l) => {
        try { localStorage.setItem("uzcure.lang", l); localStorage.setItem("myrehab_lang", l); } catch { /* private mode */ }
      }, lang);
      consoleErrors = [];
      await page.reload({ waitUntil: "domcontentloaded" });
      const drew = await page.waitForSelector(screen.wait, { timeout: 45000 }).then(() => true).catch(() => false);
      cells += 1;
      if (!drew) {
        const L = ledger.get("did-not-render") || { n: 0, where: new Set(), sample: screen.path };
        L.n += 1; L.where.add(`${vp.name}/${lang}`); ledger.set("did-not-render", L);
        console.log(`${vp.name.padEnd(12)}${lang.padEnd(9)}${screen.path.padEnd(24)}  DID NOT RENDER`);
        continue;
      }
      rendered += 1;
      await page.waitForTimeout(350);
      const found = await page.evaluate(PROBE);
      if (consoleErrors.length) found.console = [...new Set(consoleErrors)];
      let n = 0;
      for (const [cat, msgs] of Object.entries(found)) {
        n += msgs.length;
        const L = ledger.get(cat) || { n: 0, where: new Set(), sample: msgs[0] };
        L.n += msgs.length; L.where.add(`${vp.name}/${lang}/${screen.path}`);
        ledger.set(cat, L);
      }
      console.log(`${vp.name.padEnd(12)}${lang.padEnd(9)}${screen.path.padEnd(24)}  ${n ? `${n}  ${Object.keys(found).join(", ")}` : "clean"}`);
    }
  }
}

console.log(`\nMETRIC STRIP GEOMETRY — ${cells} cells measured, ${rendered} rendered\n`);
console.log(`${"category".padEnd(20)}${"occurrences".padStart(12)}${"cells".padStart(8)}  example`);
console.log("-".repeat(110));
let total = 0;
for (const [cat, L] of [...ledger.entries()].sort((a, b) => b[1].n - a[1].n)) {
  total += L.n;
  console.log(`${cat.padEnd(20)}${String(L.n).padStart(12)}${String(L.where.size).padStart(8)}  ${String(L.sample).slice(0, 66)}`);
}
if (!total) console.log(`${"(none)".padEnd(20)}${"0".padStart(12)}${"0".padStart(8)}`);
console.log("-".repeat(110));
console.log(`${"TOTAL".padEnd(20)}${String(total).padStart(12)}${String(cells).padStart(8)}  across ${ledger.size} categories`);
await browser.close();
process.exit(total ? 1 : 0);
