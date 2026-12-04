/**
 * THE THREE DOCTOR SCREENS, AUDITED AGAINST THE OWNER'S STATED REQUIREMENTS,
 * IN REAL CHROME, IN FOUR LANGUAGES, AT THREE VIEWPORTS.
 *
 * One command that answers "is it done?" for INPUT, PROGRESSION and GENERATED
 * PLAN, instead of a pile of one-off probes. Every requirement below is quoted
 * from a brief; each is either machine-checked here or marked as checked
 * elsewhere with the name of the gate that does it.
 *
 * ── TRANSLATION, AND WHY THE STATIC GATE CANNOT DO THIS ──────────────────────
 *
 * `check-translation-keys-exist` proves every LITERAL key has an entry in all
 * four corpora. It is blind to three things by construction: a dynamic key
 * (`t(`planFittSource_${v}`)`) whose runtime value has no entry; text that never
 * goes through `t()`; and a key that resolves to empty. Only reading the
 * rendered page finds those.
 *
 * The plan screen is deliberately BILINGUAL — interface in the reader's
 * language, clinical document in the patient's — so a Russian doctor reading an
 * English plan SHOULD see English prose. Flagging that would bury the real
 * defects. `<Clin>` marks every clinical fragment with the document language,
 * so this walks text nodes and ignores anything inside a foreign-language
 * island. What remains must be in the reader's language. That distinction is
 * what let it find fourteen clinical values carrying no `lang` at all.
 *
 * ── THE PROGRESSION SCREEN, WITHOUT PAYING FOR SIXTEEN GENERATIONS ──────────
 *
 * It needs a RUNNING job. Rather than spend five minutes and ~$0.50 per
 * language per viewport, the real record of a finished job is served back with
 * `progress_step` rewritten in flight — byte-for-byte the shape the server
 * produces mid-run. Twelve progression audits, no generations.
 *
 *   node scripts/check-three-screens-live.mjs <appOrigin> <apiOrigin> <planJob>
 */
import { chromium } from "playwright";
import { browserBarrierArgs, installNodeBarrier } from "./lib/production-barrier.mjs";

// Production network barrier (scripts/lib/production-barrier.mjs): Node network
// calls and the Chrome launched below cannot reach uzcure.com outside UZCURE_LIVE_READ=1.
installNodeBarrier();

const [app, api, planJob] = process.argv.slice(2);
if (!app || !api || !planJob) {
  console.log("usage: node scripts/check-three-screens-live.mjs <appOrigin> <apiOrigin> <planJobPrefix>");
  process.exit(2);
}

const LANGS = ["en", "ru", "uz", "uz-Cyrl"];
const CYRILLIC_UI = new Set(["ru", "uz-Cyrl"]);

/* A normal laptop, the commonest Chromebook panel, and that same Chromebook at
   150% browser zoom — 911x512 CSS pixels, the size at which both screens used
   to overflow. Chrome zoom does not scale the window; it shrinks the viewport. */
const VIEWPORTS = [
  { w: 1600, h: 900, name: "1600x900" },
  { w: 1366, h: 768, name: "1366x768" },
  { w: 911, h: 512, name: "1366x768@150%" },
];

/** Correct in every language: brands, product names, units, acronyms. */
const ALLOWED = new Set([
  "uzcure", "pubmed", "pmid", "id", "ai", "sms", "url", "pdf", "en", "ru", "uz",
  "cyrl", "ml", "mg", "kg", "cm", "mm", "bmi", "hba1c", "spo2", "icd", "who",
  "doi", "js", "css", "ok", "sr", "tka", "acl", "jospt", "apta", "eular",
  "video", "e", "g", "no",
  /* PRODUCT NAMES THE OWNER HAS RULED ARE NEVER TRANSLATED, for any user.
     Both are identical in all four corpora while the text around them IS
     translated ("Разделы MyHub", "MyHub boʻlimlari"), which is the correct
     shape: the name is a name, the sentence is a sentence. */
  "myhub", "mdt", "cpd", "gp",
]);

/** A raw i18n key or machine token that leaked into the page. */
const RAW_KEY = /^(?:[a-z]+[A-Z][A-Za-z0-9]*(?:\.[A-Za-z0-9_]+)+|[a-z0-9]+(?:_[a-z0-9]+){1,})$/;

const browser = await chromium.launch({ args: browserBarrierArgs(), channel: "chrome" });
const context = await browser.newContext({ viewport: { width: 1600, height: 900 } });
const page = await context.newPage();

await page.goto(`${app}/dashboard/composer`, { waitUntil: "domcontentloaded" });
const jobId = await page.evaluate(async ({ api, planJob }) => {
  await fetch(`${api}/api/auth/workspace-access`, {
    method: "POST", credentials: "include",
    headers: { "Content-Type": "application/json" }, body: JSON.stringify({ role: "doctor" }),
  });
  const l = await (await fetch(`${api}/api/plans/jobs?limit=40`, { credentials: "include" })).json();
  return ((l.items || []).find((i) => i.job_id.startsWith(planJob)) || {}).job_id || null;
}, { api, planJob });
if (!jobId) { console.log("plan job not found"); await browser.close(); process.exit(2); }

let asRunning = false;
await page.route(`${api}/api/plans/jobs/${jobId}*`, async (route) => {
  const response = await route.fetch();
  const body = await response.json();
  if (asRunning) {
    body.status = "running";
    body.progress_step = "author_grounded_rehabilitation_plan";
    body.liveness = "live";
    body.completed_at = null;
    body.result = null;
    body.verdict = null;
    body.phases = null;
  }
  await route.fulfill({ response, body: JSON.stringify(body) });
});

const INTERFACE_TEXT = () => {
  const out = [];
  const walker = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
  let n;
  while ((n = walker.nextNode())) {
    const s = (n.nodeValue || "").trim();
    if (!s) continue;
    let el = n.parentElement;
    let skip = false;
    while (el && el !== document.body) {
      /* ANY `lang` MARKER MEANS "THIS IS NOT INTERFACE TEXT".
         This used to skip only when the marker DIFFERED from the interface
         language, so when a plan happened to be written in the language the
         doctor is reading, every clinically fixed Latin term inside it —
         apixaban, bisoprolol, Barthel Index, NMES, RPE — was reported as an
         untranslated interface string. They are drug INNs, scale names and
         clinical abbreviations: correct in Latin in all four languages, and
         translating any of them would be a clinical error. The marker itself
         is the statement that the text belongs to the document, so the gate
         honours it either way. Interface chrome carries no marker and is
         still checked, which is what this gate is for. */
      const lang = el.getAttribute && el.getAttribute("lang");
      if (lang) { skip = true; break; }
      /* `translate="no"` is the other way a page states "this is content, not
         interface": a person's name, a record id, a brand. WCAG 3.1.2 exempts
         proper names from a lang change, so a patient name cannot be marked
         with `lang` — it is marked with this, and the gate reads it. */
      if (el.getAttribute && el.getAttribute("translate") === "no") { skip = true; break; }
      const cs = getComputedStyle(el);
      if (cs.display === "none" || cs.visibility === "hidden" || el.classList.contains("sr-only")) { skip = true; break; }
      el = el.parentElement;
    }
    if (!skip) out.push(s);
  }
  return out;
};

/** Every requirement that can be read off the rendered page. */
const PROBE = () => {
  const de = document.documentElement;
  const nav = document.querySelector(".rg-outline");
  const progress = document.querySelector('[data-screen="progress"]');
  const navKids = nav ? [...nav.children].filter((c) => c.getBoundingClientRect().height > 0) : [];
  const acc = [...document.querySelectorAll(".plan-acc")].map((e) =>
    (e.innerText || "").split("\n")[0].trim().slice(0, 40));
  return {
    pageH: de.scrollHeight,
    viewH: de.clientHeight,
    hScroll: de.scrollWidth > de.clientWidth + 1,
    // ── plan screen ──
    navExists: !!nav,
    navSticky: nav ? getComputedStyle(nav).position === "sticky" : null,
    navHorizontal: navKids.length >= 2
      ? new Set(navKids.map((c) => Math.round(c.getBoundingClientRect().top / 12))).size <= 2
      : null,
    navItems: navKids.map((c) => (c.innerText || "").trim()).filter(Boolean),
    // "DELETE that band" — the generation-mechanism strip, its 10/10 dial and
    // its "Sample record" caption.
    bannedBand: /how this plan was generated|sample record|10\s*\/\s*10/i.test(document.body.innerText || ""),
    // No embedded reference runtime, ever.
    iframes: document.querySelectorAll("iframe, embed, object").length,
    medSchedule: !!document.querySelector(".rg-medtbl"),
    ddiRows: !!document.querySelector(".rg-ddi"),
    tiles: document.querySelectorAll(".rg-tile").length,
    inspector: !!document.querySelector(".rg-inspector"),
    pmids: document.querySelectorAll(".rg-pmid").length,
    evidenceBadges: [...document.querySelectorAll(".plan-ex-side")]
      .filter((e) => /evidence|доказ|dalil|далил|proposed|предлож|taklif|таклиф/i.test(e.innerText || "")).length,
    exerciseRows: document.querySelectorAll(".plan-ex").length,
    sections: acc,
    // ── progression ──
    instrument: !!document.querySelector(".rg-inst"),
    instrumentAriaHidden: (document.querySelector(".rg-inst") || {}).getAttribute
      ? document.querySelector(".rg-inst").getAttribute("aria-hidden") : null,
    fakePercent: /\b\d{1,3}\s*%/.test((progress || {}).innerText || ""),
    phaseCards: document.querySelectorAll(".rg-phase").length,
    timings: document.querySelectorAll(".rg-time").length,
    liveRegions: document.querySelectorAll('[aria-live], [role="status"]').length,
    // ── input ──
    textarea: !!document.querySelector("textarea.rg-textarea"),
    submit: !!document.querySelector('button[type="submit"], .rg-btn-primary'),
  };
};

const findings = [];
const add = (vp, lang, screen, kind, detail) => findings.push({ vp, lang, screen, kind, detail });
console.log(`app ${app}\nplan job ${jobId.slice(0, 8)}\n`);
console.log(`${"viewport".padEnd(15)}${"lang".padEnd(9)}${"screen".padEnd(10)}${"page/view".padStart(13)}  leaks  reqfails`);
console.log("-".repeat(72));

for (const vp of VIEWPORTS) {
  await page.setViewportSize({ width: vp.w, height: vp.h });
  for (const lang of LANGS) {
    for (const screen of ["input", "progress", "plan"]) {
      asRunning = screen === "progress";
      const url = screen === "input"
        ? `${app}/dashboard/composer`
        : `${app}/dashboard/composer?job_id=${jobId}`;
      await page.goto(url, { waitUntil: "domcontentloaded" });
      await page.evaluate((l) => {
        try { localStorage.setItem("uzcure.lang", l); localStorage.setItem("myrehab_lang", l); } catch {}
      }, lang);
      await page.reload({ waitUntil: "domcontentloaded" });
      const ready = screen === "plan" ? ".rg-plan-grid" : screen === "progress" ? ".rg-inst" : ".rg-page";
      const drew = await page.waitForSelector(ready, { timeout: 45000 }).then(() => true).catch(() => false);
      await page.waitForTimeout(2200);
      if (!drew) {
        add(vp.name, lang, screen, "render", `${ready} never appeared`);
        console.log(`${vp.name.padEnd(15)}${lang.padEnd(9)}${screen.padEnd(10)}${"DID NOT RENDER".padStart(13)}`);
        continue;
      }

      const texts = await page.evaluate(INTERFACE_TEXT);
      const r = await page.evaluate(PROBE);

      const leaks = new Set();
      for (const s of texts) {
        for (const word of s.split(/[^\p{L}\p{N}_.]+/u)) {
          if (word.length < 3 || /^\d/.test(word)) continue;
          if (ALLOWED.has(word.toLowerCase())) continue;
          if (RAW_KEY.test(word)) { leaks.add(`RAW TOKEN "${word}"`); continue; }
          if (CYRILLIC_UI.has(lang) && /^[A-Za-z]{3,}$/.test(word)) leaks.add(`LATIN "${word}"`);
        }
      }
      for (const l of leaks) add(vp.name, lang, screen, "translation", l);

      const fails = [];
      if (r.hScroll) fails.push("horizontal scroll");
      if (r.iframes) fails.push(`${r.iframes} iframe/embed on the page`);
      if (screen === "plan") {
        if (!r.navExists) fails.push("no section nav");
        if (r.navHorizontal === false) fails.push("section nav is a column, not a row");
        if (r.navSticky === false) fails.push("section nav is not sticky");
        if (r.bannedBand) fails.push('the "how this plan was generated" / 10-of-10 band is present');
        if (!r.medSchedule) fails.push("medications are not a schedule");
        if (!r.tiles) fails.push("no plan-in-numbers tiles");
        if (!r.exerciseRows) fails.push("no prescription rows");
        if (!r.evidenceBadges) fails.push("no evidence disclosure on any exercise");
      }
      if (screen === "progress") {
        if (!r.instrument) fails.push("no instrument");
        if (r.instrumentAriaHidden !== "true") fails.push("the instrument is not aria-hidden");
        if (r.fakePercent) fails.push("a percentage is shown");
        if (r.pageH > r.viewH + 1) fails.push(`progression scrolls ${r.pageH}/${r.viewH}`);
        if (r.phaseCards !== 3) fails.push(`${r.phaseCards} phase cards, expected 3`);
        if (!r.liveRegions) fails.push("no live region for assistive technology");
      }
      if (screen === "input") {
        if (!r.textarea) fails.push("no case editor");
        if (!r.submit) fails.push("no submit control");
      }
      for (const f of fails) add(vp.name, lang, screen, "requirement", f);

      console.log(
        `${vp.name.padEnd(15)}${lang.padEnd(9)}${screen.padEnd(10)}` +
        `${(r.pageH + "/" + r.viewH).padStart(13)}  ${String(leaks.size).padStart(5)}  ${String(fails.length).padStart(8)}` +
        ([...leaks].length ? `\n      leaks: ${[...leaks].slice(0, 6).join(" | ")}` : "") +
        (fails.length ? `\n      FAIL:  ${fails.join(" | ")}` : ""),
      );
    }
  }
}

console.log(`\n${findings.length} finding(s)`);
const byKind = new Map();
for (const f of findings) {
  const k = `${f.kind}: ${f.detail}`;
  if (!byKind.has(k)) byKind.set(k, []);
  byKind.get(k).push(`${f.vp} ${f.lang}/${f.screen}`);
}
for (const [k, where] of [...byKind.entries()].sort((a, b) => b[1].length - a[1].length)) {
  console.log(`  ${k}\n      ${where.slice(0, 12).join(", ")}${where.length > 12 ? ` … ${where.length} total` : ""}`);
}
await browser.close();
process.exit(findings.length ? 1 : 0);
