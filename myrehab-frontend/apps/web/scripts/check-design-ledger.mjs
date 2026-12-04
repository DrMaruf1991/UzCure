/**
 * DEFECT LEDGER — the two doctor screens, measured in real Chrome across every
 * viewport, zoom level and language the owner named.
 *
 * This is the reproduction step, not a fix. Each check is written to FAIL on the
 * current deployed build and to name the defect precisely enough that a root can
 * be traced to it. Categories map to the owner's ledger list: typography scale,
 * legible minimum, reading measure, clamped clinical text, sticky collision,
 * radii/elevation coherence, focus visibility, vertical stability, translation
 * correctness and pluralisation.
 *
 *   node scripts/check-design-ledger.mjs <appOrigin> <apiOrigin> <planJob> [lang]
 */
import { chromium } from "playwright";
import { browserBarrierArgs, installNodeBarrier } from "./lib/production-barrier.mjs";

// Production network barrier (scripts/lib/production-barrier.mjs): Node network
// calls and the Chrome launched below cannot reach uzcure.com outside UZCURE_LIVE_READ=1.
installNodeBarrier();

const [app, api, planJob, only] = process.argv.slice(2);
if (!app || !api || !planJob) {
  console.log("usage: node scripts/check-design-ledger.mjs <app> <api> <planJob> [lang]");
  process.exit(2);
}

/* Real panels, then the same panels under browser zoom. Chrome zoom does not
   scale the window; it shrinks the CSS viewport, so 125% of 1366x768 is
   1093x614 and 150% is 911x512. */
const VIEWPORTS = [
  { w: 1366, h: 768, name: "1366x768" },
  { w: 1440, h: 900, name: "1440x900" },
  { w: 1536, h: 864, name: "1536x864" },
  { w: 1600, h: 900, name: "1600x900" },
  { w: 1920, h: 1080, name: "1920x1080" },
  { w: 1093, h: 614, name: "1366@125%" },
  { w: 911, h: 512, name: "1366@150%" },
  { w: 1536, h: 864, name: "1920@125%" },
  { w: 1280, h: 720, name: "1920@150%" },
];
const LANGS = only ? [only] : ["en", "ru", "uz", "uz-Cyrl"];

const PROBE = () => {
  /* Declared inside the page: this function is serialised into the browser,
     where Node-scope constants do not exist. */
  const INN = /rivaroxaban|paracetamol|metformin|lisinopril|atorvastatin|amlodipine|gliclazide|warfarin|apixaban/i;
  const out = { cat: {} };
  const de = document.documentElement;
  const add = (c, msg) => { (out.cat[c] = out.cat[c] || []).push(msg); };

  // clamped clinical text
  for (const e of document.querySelectorAll(".plan-ex-howto, .plan-ex-name, .rg-ov-clamp, [class*='clamp']")) {
    const cs = getComputedStyle(e);
    if (cs.webkitLineClamp && cs.webkitLineClamp !== "none" && e.scrollHeight > e.clientHeight + 2) {
      add("clamped-clinical-text", `${Math.round(e.clientHeight)}px of ${Math.round(e.scrollHeight)}px: "${(e.innerText||"").replace(/\s+/g," ").trim().slice(0,54)}"`);
    }
  }
  // reading measure
  for (const e of document.querySelectorAll(".rg-ov p, .rg-ov li, .plan-acc p")) {
    const t = (e.innerText || "").trim();
    if (t.length < 90) continue;
    const w = e.getBoundingClientRect().width;
    const fs = parseFloat(getComputedStyle(e).fontSize) || 15;
    const ch = w / (fs * 0.5);
    if (ch > 110) add("reading-measure", `${Math.round(ch)}ch (${Math.round(w)}px)`);
  }
  // type scale + legible minimum
  const sizes = new Map();
  for (const e of document.querySelectorAll(".rg-plan-grid *, [data-screen='progress'] *")) {
    if (!e.children.length && (e.innerText || "").trim().length > 2) {
      const fs = Math.round(parseFloat(getComputedStyle(e).fontSize));
      sizes.set(fs, (sizes.get(fs) || 0) + 1);
    }
  }
  const scale = [...sizes.entries()].sort((a, b) => a[0] - b[0]);
  if (scale.length > 8) add("type-scale", `${scale.length} distinct sizes: ${scale.map(([p,n])=>p+"px x"+n).join(" ")}`);
  for (const [px, n] of scale.filter(([px]) => px < 12)) add("legible-minimum", `${px}px on ${n} elements`);
  // radii / elevation
  /* SIZE STEPS ONLY. A pill (999px) and a circle (50%) are shape roles, not
     steps on a radius scale, and counting them as drift makes a correct system
     fail. Likewise a shadow: only depth counts — an inset severity stripe and a
     focus ring (0 0 0 Npx) are roles the design deliberately encodes. */
  const isRole = (r) => r.includes("%") || parseFloat(r) >= 100;
  const isDepth = (s) => !s.includes("inset") && !/^rgba?\([^)]*\) 0px 0px 0px/.test(s);
  const radii = new Map(), shadows = new Map();
  for (const e of document.querySelectorAll(".rg-plan-grid *, [data-screen='progress'] *")) {
    const cs = getComputedStyle(e);
    const r = cs.borderTopLeftRadius;
    if (r && r !== "0px" && !isRole(r)) radii.set(r, 1);
    if (cs.boxShadow && cs.boxShadow !== "none" && isDepth(cs.boxShadow)) shadows.set(cs.boxShadow, 1);
  }
  if (radii.size > 4) add("radii-coherence", `${radii.size} distinct size radii: ${[...radii.keys()].slice(0,7).join(" ")}`);
  if (shadows.size > 3) add("elevation-coherence", `${shadows.size} distinct depth shadows`);
  /* Focus rings are measured by pressing Tab, outside this page function. */
  // pluralisation + translation
  const w = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
  let n2, plural = new Set(), mixed = new Set();
  while ((n2 = w.nextNode())) {
    const t = (n2.nodeValue || "").trim();
    if (!t) continue;
    if (/\b\w+\(s\)/.test(t)) plural.add(t.slice(0, 48));
    if (INN.test(t)) {
      const head = n2.parentElement?.closest("div,section,li");
      if (head && /left in another language|на другом языке|бошқа тилда|boshqa tilda/i.test(head.innerText || "")) mixed.add(t.slice(0, 40));
    }
  }
  if (plural.size) add("pluralisation", `${plural.size}: ${[...plural].slice(0,3).join(" | ")}`);
  if (mixed.size) add("misleading-translation-warning", `drug INNs flagged as untranslated: ${[...mixed].slice(0,4).join(", ")}`);
  /* AN ELEMENT SCROLLED OUT OF A SCROLL CONTAINER IS NOT PAINTED THERE.
     getBoundingClientRect() still reports coordinates for content clipped by an
     ancestor's overflow, so two elements can "overlap" in geometry while no
     pixel of either is drawn at that place. Measured at 911x512: the timing row
     sat 100px below the stage's own box, scrolled out and clipped, and was
     reported as colliding with the button underneath. A gate may only assert
     what is on the glass. */
  const painted = (el) => {
    const r = el.getBoundingClientRect();
    for (let n = el.parentElement; n && n !== document.body; n = n.parentElement) {
      const cs = getComputedStyle(n);
      if (cs.overflowY === "visible" && cs.overflowX === "visible") continue;
      const nr = n.getBoundingClientRect();
      if (r.bottom <= nr.top + 1 || r.top >= nr.bottom - 1) return false;
      if (r.right <= nr.left + 1 || r.left >= nr.right - 1) return false;
    }
    return true;
  };
  const overlay = (el) => {
    for (let n = el; n && n !== document.body; n = n.parentElement) {
      const pos = getComputedStyle(n).position;
      if (pos === "sticky" || pos === "fixed") return true;
    }
    return false;
  };
  /* TEXT PAINTED OVER TEXT. Page height cannot see this: on 2026-09-08 an
     activity band whose grid row had collapsed to 17px painted five lines
     straight over the patient's name and the screen headline, and every fit
     measurement passed because overflow does not change scrollHeight. Two LEAF
     text elements that are not related and overlap in both axes is a collision,
     not a layout. */
  const leaves = [...document.querySelectorAll("p,h1,h2,h3,h4,li,span,td,th,dt,dd,button,a,b,strong")]
    .filter((e) => !e.children.length && (e.textContent || "").trim().length > 2)
    .map((e) => ({ e, r: e.getBoundingClientRect() }))
    .filter((x) => x.r.width > 4 && x.r.height > 4 && x.r.bottom > 0 && x.r.top < window.innerHeight)
    .filter((x) => painted(x.e));
  const collided = new Set();
  for (let i = 0; i < leaves.length; i += 1) {
    for (let j = i + 1; j < leaves.length; j += 1) {
      const a = leaves[i], b = leaves[j];
      if (a.e.contains(b.e) || b.e.contains(a.e)) continue;
      /* A sticky or fixed bar sits OVER the page on purpose; the reader scrolls
         the text out from under it. Only two elements in normal flow colliding
         is a layout defect. Whether anything stays trapped under the bar at the
         end of the scroll is a different question, asked separately. */
      if (overlay(a.e) || overlay(b.e)) continue;
      const ix = Math.min(a.r.right, b.r.right) - Math.max(a.r.left, b.r.left);
      const iy = Math.min(a.r.bottom, b.r.bottom) - Math.max(a.r.top, b.r.top);
      if (ix > 6 && iy > 6) {
        collided.add(`"${(a.e.textContent || "").trim().slice(0, 26)}" over "${(b.e.textContent || "").trim().slice(0, 26)}"`);
      }
    }
  }
  for (const c of [...collided].slice(0, 4)) add("text-collision", c);

  // overflow / sticky
  if (de.scrollWidth > de.clientWidth + 1) add("overflow", `document scrolls sideways ${de.scrollWidth}>${de.clientWidth}`);
  const nav = document.querySelector(".rg-outline");
  if (nav) {
    const nb = nav.getBoundingClientRect().bottom;
    for (const s of document.querySelectorAll(".plan-acc")) {
      const r = s.getBoundingClientRect();
      if (r.top > 0 && r.top < nb - 2) add("sticky-collision", `a section header sits under the sticky nav (${Math.round(r.top)} < ${Math.round(nb)})`);
    }
  }
  out.pageH = de.scrollHeight; out.viewH = de.clientHeight;
  return out;
};

/* FOCUS IS MEASURED BY PRESSING TAB.
   The first version of this check called `element.focus()` in the page and read
   the computed style. That is a false positive generator: `element.focus()`
   does not set `:focus-visible`, so every ring defined on `:focus-visible` —
   which is every correct one — reads as absent. It reported 72 missing rings
   across 72 cells while a real Tab traversal found 0 of 25 controls without
   one. A gate may only assert what a keyboard user would actually see. */
async function tabAudit(page, max = 30) {
  await page.evaluate(() => { document.body.setAttribute("tabindex", "-1"); document.body.focus(); });
  const missing = [], seen = new Set();
  for (let i = 0; i < max; i += 1) {
    await page.keyboard.press("Tab");
    const r = await page.evaluate(() => {
      const e = document.activeElement;
      if (!e || e === document.body || e === document.documentElement) return null;
      const cs = getComputedStyle(e);
      const ring =
        (cs.outlineStyle !== "none" && parseFloat(cs.outlineWidth) > 0) ||
        (cs.boxShadow && cs.boxShadow !== "none");
      return {
        ring,
        key: `${e.tagName}.${String(e.getAttribute("class") || "").slice(0, 20)}:${(e.innerText || e.getAttribute("aria-label") || "").trim().slice(0, 20)}`,
      };
    });
    if (!r || seen.has(r.key)) break;
    seen.add(r.key);
    if (!r.ring) missing.push(r.key.slice(0, 44));
  }
  return { missing, reached: seen.size };
}

const browser = await chromium.launch({ args: browserBarrierArgs(), channel: "chrome" });
const context = await browser.newContext({ viewport: { width: 1440, height: 900 } });
const page = await context.newPage();
await page.goto(`${app}/dashboard/composer`, { waitUntil: "domcontentloaded" });
const jobId = await page.evaluate(async ({ api, planJob }) => {
  await fetch(`${api}/api/auth/workspace-access`, { method: "POST", credentials: "include",
    headers: { "Content-Type": "application/json" }, body: JSON.stringify({ role: "doctor" }) });
  const l = await (await fetch(`${api}/api/plans/jobs?limit=40`, { credentials: "include" })).json();
  return ((l.items || []).find((i) => i.job_id.startsWith(planJob)) || {}).job_id;
}, { api, planJob });
if (!jobId) { console.log("plan job not found"); await browser.close(); process.exit(2); }

let asRunning = false;
await page.route(`${api}/api/plans/jobs/${jobId}*`, async (route) => {
  const r = await route.fetch(); const body = await r.json();
  if (asRunning) {
    body.status = "running"; body.progress_step = "author_grounded_rehabilitation_plan";
    body.liveness = "live"; body.completed_at = null; body.result = null; body.verdict = null; body.phases = null;
  }
  await route.fulfill({ response: r, body: JSON.stringify(body) });
});

const ledger = new Map();
let cells = 0;
console.log(`app ${app} · plan job ${jobId.slice(0, 8)}\n`);
console.log(`${"viewport".padEnd(12)}${"lang".padEnd(9)}${"screen".padEnd(10)}${"page/view".padStart(12)}  defects`);
console.log("-".repeat(78));

for (const vp of VIEWPORTS) {
  await page.setViewportSize({ width: vp.w, height: vp.h });
  for (const lang of LANGS) {
    for (const screen of ["plan", "progress"]) {
      asRunning = screen === "progress";
      await page.goto(`${app}/dashboard/composer?job_id=${jobId}`, { waitUntil: "domcontentloaded" });
      await page.evaluate((l) => { try { localStorage.setItem("uzcure.lang", l); localStorage.setItem("myrehab_lang", l); } catch {} }, lang);
      await page.reload({ waitUntil: "domcontentloaded" });
      const sel = screen === "plan" ? ".rg-plan-grid" : ".rg-inst";
      const drew = await page.waitForSelector(sel, { timeout: 45000 }).then(() => true).catch(() => false);
      if (!drew) { console.log(`${vp.name.padEnd(12)}${lang.padEnd(9)}${screen.padEnd(10)}${"DID NOT RENDER".padStart(12)}`); continue; }
      await page.waitForTimeout(1800);
      const r = await page.evaluate(PROBE);
      const focus = await tabAudit(page);
      if (!focus.reached) {
        (r.cat["keyboard-focus"] = r.cat["keyboard-focus"] || []).push("Tab reached no control at all");
      } else if (focus.missing.length) {
        (r.cat["keyboard-focus"] = r.cat["keyboard-focus"] || []).push(
          `${focus.missing.length} of ${focus.reached} tabbed controls draw no ring: ${focus.missing.slice(0, 3).join(" | ")}`);
      }
      cells++;
      let count = 0;
      for (const [cat, msgs] of Object.entries(r.cat)) {
        count += msgs.length;
        if (!ledger.has(cat)) ledger.set(cat, { n: 0, where: new Set(), sample: msgs[0] });
        const L = ledger.get(cat); L.n += msgs.length; L.where.add(`${vp.name}/${lang}/${screen}`);
      }
      console.log(`${vp.name.padEnd(12)}${lang.padEnd(9)}${screen.padEnd(10)}${(r.pageH+"/"+r.viewH).padStart(12)}  ${count}` +
        (count ? `  ${Object.keys(r.cat).join(", ")}` : "  clean"));
    }
  }
}

console.log(`\n${"="?"":""}DEFECT LEDGER — ${cells} cells measured\n`);
console.log(`${"category".padEnd(34)}${"occurrences".padStart(12)}${"cells".padStart(8)}  example`);
console.log("-".repeat(110));
let total = 0;
for (const [cat, L] of [...ledger.entries()].sort((a, b) => b[1].n - a[1].n)) {
  total += L.n;
  console.log(`${cat.padEnd(34)}${String(L.n).padStart(12)}${String(L.where.size).padStart(8)}  ${String(L.sample).slice(0, 58)}`);
}
console.log("-".repeat(110));
console.log(`${"TOTAL".padEnd(34)}${String(total).padStart(12)}${String(cells).padStart(8)}  across ${ledger.size} categories`);
await browser.close();
process.exit(total ? 1 : 0);
