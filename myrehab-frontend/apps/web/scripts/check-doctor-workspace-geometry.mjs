/**
 * DOCTOR WORKSPACE GEOMETRY — the reproduction barrier for the defects this
 * wave was sent to fix, measured in real Google Chrome across the eight P0
 * desktop profiles, two Chrome zoom levels and four languages.
 *
 * WHY THESE ASSERTIONS AND NOT A SCREENSHOT
 *
 * Three of the four findings this barrier holds are about things a screenshot
 * cannot state: an ordering, an accessible name, and a stacking relationship.
 * The fourth — a value cut off at the edge of its own box — a screenshot shows
 * but cannot distinguish from a value that happens to be short.
 *
 *   command-order     Doctor Today is a COMMAND CENTRE, not a report card
 *                     (mandate §11). The assertion is geometric and language-
 *                     independent: the actionable work queue's top edge must be
 *                     above the summary metric band's top edge, in document
 *                     coordinates, at every viewport and in every language.
 *                     On 432dda3a the four counting tiles held the top of the
 *                     page and the queue began below them, so this fails there
 *                     at every cell of the matrix.
 *
 *   value-clipped     A cell whose own content is wider than its own content
 *                     box (scrollWidth > clientWidth) is a value the reader
 *                     cannot finish reading. Measured per cell, so it holds for
 *                     copy nobody has written yet, in languages nobody has
 *                     added yet.
 *
 *   sticky-overlap    No fixed or sticky element may be PAINTED OVER text it
 *                     does not contain, at rest. This is the z-index and
 *                     safe-area assertion, and it is a hit test rather than a
 *                     rectangle test — measuring rectangles alone reports this
 *                     shell's own deliberate design as a defect, because the
 *                     route title is lifted into the header's empty left half
 *                     (--uz-z-header-title 31 over --uz-z-header 30) and their
 *                     rects intersect while the title stays perfectly readable.
 *                     elementFromPoint answers the question that actually
 *                     matters — what does the reader find at this point — and
 *                     answers it for stacking order, opacity, transforms and
 *                     backdrop filters at once.
 *
 *   collapsed-state   Mandate §13: a collapsed section exposes chevron, count
 *                     and state in its accessible name. Each of the three is
 *                     checked separately, because on 432dda3a all three were
 *                     missing at once and a single combined assertion would not
 *                     have said which.
 *
 * Plus the invariants the whole product is held to and which these screens must
 * not break: mid-word breaks, the standing licence to break mid-word, anything
 * painted below the legible minimum, sideways document scroll, console errors.
 *
 * NOTHING HERE ASSERTS A CLINICAL VALUE. It asserts how the screen lays out
 * whatever the server said.
 *
 *   node scripts/check-doctor-workspace-geometry.mjs <appOrigin> <apiOrigin> [lang]
 */
import { chromium } from "playwright";
import { browserBarrierArgs, installNodeBarrier } from "./lib/production-barrier.mjs";

installNodeBarrier();

const [app, api, only] = process.argv.slice(2);
if (!app || !api) {
  console.log("usage: node scripts/check-doctor-workspace-geometry.mjs <app> <api> [lang]");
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

const SCREENS = [
  { path: "/dashboard/today", wait: "[data-testid='doctor-work-queue']", order: true },
  /* Waits on the landmark, never on a class this branch introduces: a
     barrier that waits for its own fix reports the build it was written
     to measure as "did not render" instead of measuring it. */
  { path: "/dashboard/mdt", wait: "main" },
  { path: "/dashboard/patients", wait: "main" },
  { path: "/dashboard/patient-chart", wait: "main" },
];

const PROBE = (options) => {
  const out = {};
  const add = (cat, msg) => { (out[cat] = out[cat] || []).push(msg); };
  const px = (v) => parseFloat(v) || 0;
  const visible = (el) => {
    const cs = getComputedStyle(el);
    if (cs.display === "none" || cs.visibility === "hidden" || cs.opacity === "0") return false;
    const r = el.getBoundingClientRect();
    return r.width > 0.5 && r.height > 0.5;
  };

  /* ---------------------------------------------------- 1. command order -- */
  if (options.order) {
    const queue = document.querySelector("[data-testid='doctor-work-queue']");
    const summary = document.querySelector("[data-testid='doctor-today-summary'], section[aria-label] .uz-surface");
    const band = document.querySelector("[data-testid='doctor-today-summary']");
    const target = band || summary;
    if (!queue) add("command-order", "the actionable work queue is not on Doctor Today at all");
    else if (target) {
      const q = queue.getBoundingClientRect().top + window.scrollY;
      const m = target.getBoundingClientRect().top + window.scrollY;
      if (q > m) {
        add("command-order", `the counting tiles are ${Math.round(q - m)}px ABOVE the work queue: Today leads with a report card, not the work`);
      }
    }
  }

  /* --------------------------------------------- 2. clipped cells & type -- */
  const textCells = [...document.querySelectorAll("main span, main strong, main dt, main dd, main p, main h1, main h2, main h3, main h4, main td, main th, main li, main summary, main label, main time")]
    .filter((el) => !el.closest("[hidden]"))
    .filter((el) => (el.textContent || "").trim().length > 0)
    .filter((el) => !el.matches(".sr-only") && !el.closest(".sr-only"))
    .filter(visible);

  for (const cell of textCells) {
    const cs = getComputedStyle(cell);
    const text = (cell.textContent || "").replace(/\s+/g, " ").trim().slice(0, 34);
    const ownText = [...cell.childNodes].some((n) => n.nodeType === 3 && (n.nodeValue || "").trim());

    /* A box whose own content overflows it horizontally, and which is not a
       declared scroll container, is a value the reader cannot finish. */
    if (ownText && cs.overflowX !== "auto" && cs.overflowX !== "scroll" && cell.scrollWidth > cell.clientWidth + 1 && cell.clientWidth > 0) {
      add("value-clipped", `"${text}" is cut off by its own box (${cell.scrollWidth}px of content in ${cell.clientWidth}px)`);
    }
    if (ownText && px(cs.fontSize) < 11.5) {
      add("legible-minimum", `"${text}" painted at ${px(cs.fontSize).toFixed(1)}px`);
    }
  }

  /* Labels and values inside the governed metric strips carry the stricter
     rule: no standing licence to break a word in half. */
  for (const strip of document.querySelectorAll(".dashboard-session-summary, .generation-live-metrics")) {
    for (const cell of strip.querySelectorAll("span, strong, dt, dd")) {
      if (!visible(cell) || cell.matches(".sr-only") || cell.closest(".sr-only")) continue;
      const cs = getComputedStyle(cell);
      const text = (cell.textContent || "").replace(/\s+/g, " ").trim().slice(0, 34);
      if (/anywhere|break-word/.test(cs.overflowWrap) || cs.wordBreak === "break-all" || (cs.hyphens && cs.hyphens !== "none" && cs.hyphens !== "manual")) {
        add("break-licence", `"${text}" may break mid-word (overflow-wrap:${cs.overflowWrap} word-break:${cs.wordBreak} hyphens:${cs.hyphens})`);
      }
      if ((cell.matches("strong, dd")) && !/tabular-nums/.test(cs.fontVariantNumeric)) {
        add("tabular-figures", `value "${text}" is not tabular (${cs.fontVariantNumeric})`);
      }
    }
  }

  /* A word whose own client rects span more than one line box has been broken
     inside itself. Generic over every word on the screen. */
  const walker = document.createTreeWalker(document.querySelector("main") || document.body, NodeFilter.SHOW_TEXT);
  let node;
  while ((node = walker.nextNode())) {
    const parent = node.parentElement;
    if (!parent || parent.closest("[aria-hidden='true']") || parent.closest(".sr-only")) continue;
    const cs = getComputedStyle(parent);
    if (cs.display === "none" || cs.visibility === "hidden") continue;
    const text = node.nodeValue || "";
    const re = /[^\s‐-―-]{5,}/gu;
    let m;
    while ((m = re.exec(text))) {
      const range = document.createRange();
      range.setStart(node, m.index);
      range.setEnd(node, m.index + m[0].length);
      const rects = [...range.getClientRects()].filter((r) => r.width > 0.5 && r.height > 0.5);
      if (new Set(rects.map((r) => Math.round(r.top))).size > 1) add("mid-word-break", `"${m[0]}" is broken across two lines`);
    }
  }

  /* -------------------------------------------------- 3. sticky overlap ---
     Measured by PAINT ORDER, not by rectangles.

     A rect test alone is wrong here, and provably so: this shell deliberately
     lifts the route title into the header's empty left half
     (`--uz-z-header-title` 31 over `--uz-z-header` 30, uzcure-theme.css). Their
     rects intersect by design and the title is perfectly readable. What matters
     is whether the float is what the reader's eye — and a hit test — actually
     finds at that point. `elementFromPoint` answers exactly that question, and
     it answers it for every cause of covering at once: stacking order, opacity,
     transforms and backdrop filters included. */
  const covered = (cell) => {
    const rects = [...cell.getClientRects()].filter((r) => r.width > 1 && r.height > 1);
    for (const r of rects) {
      const points = [
        [r.left + Math.min(6, r.width / 2), r.top + r.height / 2],
        [r.left + r.width / 2, r.top + r.height / 2],
        [r.right - Math.min(6, r.width / 2), r.top + r.height / 2],
      ];
      for (const [x, y] of points) {
        if (x < 0 || y < 0 || x > window.innerWidth - 1 || y > window.innerHeight - 1) continue;
        const hit = document.elementFromPoint(x, y);
        if (!hit || hit === cell || cell.contains(hit) || hit.contains(cell)) continue;
        let node = hit;
        while (node && node !== document.body) {
          const cs = getComputedStyle(node);
          if ((cs.position === "fixed" || cs.position === "sticky") && !node.contains(cell)) return node;
          node = node.parentElement;
        }
      }
    }
    return null;
  };
  for (const cell of textCells) {
    const r = cell.getBoundingClientRect();
    if (r.bottom < 0 || r.top > window.innerHeight) continue;
    const float = covered(cell);
    if (!float) continue;
    const cs = getComputedStyle(float);
    const text = (cell.textContent || "").replace(/\s+/g, " ").trim().slice(0, 34);
    add("sticky-overlap", `${float.tagName.toLowerCase()}.${String(float.className).split(/\s+/)[0] || "?"} (${cs.position}, z-index ${cs.zIndex}) is painted over "${text}"`);
  }

  /* ------------------------------------------------- 4. collapsed state --- */
  for (const details of document.querySelectorAll("details")) {
    const summary = details.querySelector("summary");
    if (!summary || !visible(summary)) continue;
    const name = (summary.getAttribute("aria-label") || summary.textContent || "").trim();
    const label = (summary.textContent || "").replace(/\s+/g, " ").trim().slice(0, 34);
    const marker = summary.querySelector("svg, [data-uz-chevron]");
    const listStyle = getComputedStyle(summary).listStyleType;
    if (!marker && (listStyle === "none" || listStyle === "")) {
      add("collapsed-state", `"${label}" shows no chevron: no marker element and list-style-type is ${listStyle || "empty"}`);
    }
    if (!/\d/.test(name)) add("collapsed-state", `"${label}" does not expose a count in its accessible name ("${name.slice(0, 60)}")`);
    const states = options.stateWords.filter((word) => word && name.toLowerCase().includes(word.toLowerCase()));
    if (!states.length) add("collapsed-state", `"${label}" does not expose open/closed state in its accessible name ("${name.slice(0, 60)}")`);
  }

  const de = document.documentElement;
  if (de.scrollWidth > de.clientWidth + 1) add("overflow", `document scrolls sideways ${de.scrollWidth} > ${de.clientWidth}`);
  return out;
};

/* The state words the product renders, per language, read from the corpus so
   the barrier cannot drift from the copy it is asserting about. */
const { readFileSync } = await import("node:fs");
const { resolve } = await import("node:path");
const STATE_WORDS = Object.fromEntries(
  ["en", "ru", "uz", "uz-Cyrl"].map((locale) => {
    const corpus = JSON.parse(readFileSync(resolve(process.cwd(), "src", "locales", `${locale}.json`), "utf8"));
    return [locale, [corpus.sectionCollapsed, corpus.sectionExpanded]];
  }),
);

const browser = await chromium.launch({ args: browserBarrierArgs(), channel: "chrome" });
const context = await browser.newContext({ viewport: { width: 1440, height: 900 } });
const page = await context.newPage();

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
const access = await page.evaluate(async ({ api }) => {
  const r = await fetch(`${api}/api/auth/workspace-access`, {
    method: "POST", credentials: "include",
    headers: { "Content-Type": "application/json" }, body: JSON.stringify({ role: "doctor" }),
  });
  return r.status;
}, { api });
if (access !== 200) { console.log(`workspace-access doctor: ${access}`); await browser.close(); process.exit(2); }

const ledger = new Map();
let cells = 0;
let rendered = 0;
console.log(`app ${app}\n`);
console.log(`${"viewport".padEnd(12)}${"lang".padEnd(9)}${"screen".padEnd(26)}  defects`);
console.log("-".repeat(100));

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
        console.log(`${vp.name.padEnd(12)}${lang.padEnd(9)}${screen.path.padEnd(26)}  DID NOT RENDER`);
        continue;
      }
      rendered += 1;
      await page.waitForTimeout(1200);
      const found = await page.evaluate(PROBE, { order: Boolean(screen.order), stateWords: STATE_WORDS[lang] });
      if (consoleErrors.length) found.console = [...new Set(consoleErrors)];
      let n = 0;
      for (const [cat, msgs] of Object.entries(found)) {
        n += msgs.length;
        const L = ledger.get(cat) || { n: 0, where: new Set(), sample: msgs[0] };
        L.n += msgs.length; L.where.add(`${vp.name}/${lang}${screen.path}`);
        ledger.set(cat, L);
      }
      console.log(`${vp.name.padEnd(12)}${lang.padEnd(9)}${screen.path.padEnd(26)}  ${n ? `${n}  ${Object.keys(found).join(", ")}` : "clean"}`);
    }
  }
}

console.log(`\nDOCTOR WORKSPACE GEOMETRY — ${cells} cells measured, ${rendered} rendered\n`);
console.log(`${"category".padEnd(20)}${"occurrences".padStart(12)}${"cells".padStart(8)}  example`);
console.log("-".repeat(112));
let total = 0;
for (const [cat, L] of [...ledger.entries()].sort((a, b) => b[1].n - a[1].n)) {
  total += L.n;
  console.log(`${cat.padEnd(20)}${String(L.n).padStart(12)}${String(L.where.size).padStart(8)}  ${String(L.sample).slice(0, 68)}`);
}
if (!total) console.log(`${"(none)".padEnd(20)}${"0".padStart(12)}${"0".padStart(8)}`);
console.log("-".repeat(112));
console.log(`${"TOTAL".padEnd(20)}${String(total).padStart(12)}${String(cells).padStart(8)}  across ${ledger.size} categories`);
await browser.close();
process.exit(total ? 1 : 0);
