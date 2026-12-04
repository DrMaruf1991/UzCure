// The post-deploy regression, run against the DEPLOYED system in real Chrome.
// For every viewport in the owner's matrix and every delivered language it
// opens each of the three screens on real production jobs and asserts the
// layout contract, then prints one table and exits non-zero if anything fails.
//
//   node .probe/prod-regression.mjs <appOrigin> <apiOrigin> <patientId> [langs] [planJob] [heldJob]
//
// It creates NO generation jobs: the plan and progression screens are opened on
// jobs that already exist, so the regression costs nothing but time.
import { chromium } from "@playwright/test";
import { mkdirSync, writeFileSync } from "node:fs";
import { browserBarrierArgs, installNodeBarrier } from "./lib/production-barrier.mjs";

// Production network barrier (scripts/lib/production-barrier.mjs): Node network
// calls and the Chrome launched below cannot reach uzcure.com outside UZCURE_LIVE_READ=1.
installNodeBarrier();

const [origin, apiOrigin, patientId, langsArg = "en,ru,uz,uz-Cyrl", forcedPlan = "", forcedHeld = ""] = process.argv.slice(2);
const OUT = ".probe/audit/prod-regression";
mkdirSync(OUT, { recursive: true });

// label, css width, css height (browser chrome removed), devicePixelRatio
const VIEWPORTS = [
  ["1366x768", 1366, 657, 1],
  ["1440x900", 1440, 789, 1],
  ["1536x864", 1536, 753, 1],
  ["1600x900", 1600, 789, 1],
  ["1920x1080", 1920, 969, 1],
  ["1366x768@125", 1093, 526, 1.25],
  ["1920x1080@150", 1280, 646, 1.5],
  ["chromebook-1280x800", 1280, 689, 1],
];

const api = new URL(apiOrigin);
const door = await fetch(`${apiOrigin}/api/auth/workspace-access`, {
  method: "POST",
  headers: { Origin: "https://uzcure.com", "Content-Type": "application/json" },
  body: JSON.stringify({ role: "doctor" }),
});
const rawCookies = (door.headers.get("set-cookie") || "").split(/,(?=\s*mr_)/).map((c) => c.split(";")[0].trim()).filter(Boolean);
const cookieHeader = rawCookies.join("; ");
const build = await fetch(`${origin}/build.json`).then((r) => r.json()).catch(() => ({}));
const health = await fetch(`${apiOrigin}/health`).then((r) => r.json()).catch(() => ({}));
const jobs = await fetch(`${apiOrigin}/api/plans/jobs?limit=60`, { headers: { Cookie: cookieHeader, Origin: "https://uzcure.com" } })
  .then((r) => r.json())
  .catch(() => ({ items: [] }));
const items = jobs.items || [];
const planJob = forcedPlan || (items.find((j) => ["succeeded", "approved", "delivered"].includes(j.status)) || {}).job_id || "";
const heldJob = forcedHeld || (items.find((j) => ["needs_clinician_input", "failed", "cancelled"].includes(j.status)) || {}).job_id || "";

console.log(`FRONTEND ${build.commit || "?"}\nBACKEND  ${health.build || "?"}\nplan job ${planJob || "(none available)"}\nheld job ${heldJob || "(none available)"}`);

const SCREENS = [
  { screen: "input", path: `/dashboard/composer?patient_id=${patientId}`, wait: '[data-screen="input"]' },
  planJob ? { screen: "plan", path: `/dashboard/composer?job_id=${planJob}`, wait: '[data-screen="plan"], [data-screen="progress"]' } : null,
  heldJob ? { screen: "progress", path: `/dashboard/composer?job_id=${heldJob}`, wait: '[data-screen="progress"], [data-screen="plan"]' } : null,
].filter(Boolean);

const READ = () => {
  const vh = document.documentElement.clientHeight;
  const all = [...document.body.querySelectorAll("*")];
  const visible = (el) => { const r = el.getBoundingClientRect(); return r.width > 0 && r.height > 0; };
  const sel = (el) => el.tagName.toLowerCase() + (el.id ? "#" + el.id : "") + (typeof el.className === "string" && el.className.trim() ? "." + el.className.trim().split(/\s+/).slice(0, 3).join(".") : "");
  const scrolls = (el) => { const oy = getComputedStyle(el).overflowY; return (oy === "auto" || oy === "scroll") && el.scrollHeight > el.clientHeight + 1 && visible(el); };
  const shellAside = (el) => el.tagName === "ASIDE" && el.classList.contains("sticky");
  const scrollers = all.filter((el) => scrolls(el) && !shellAside(el)).map(sel);
  const hscrollers = all.filter((el) => { const ox = getComputedStyle(el).overflowX; return (ox === "auto" || ox === "scroll") && el.scrollWidth > el.clientWidth + 1 && visible(el) && !el.closest(".uz-nav-strip") && !el.closest(".rg-outline") && !el.closest(".plan-lifecycle"); }).map(sel);
  const padded = all
    .filter((el) => /(^|\s)(rg-panel|rg-stage|rg-band|rg-editor|rg-readiness|rg-ov|rg-outcome|plan-acc-body|rg-decision)(\s|$)/.test(el.className) && visible(el))
    .map((el) => { const st = getComputedStyle(el); const p = [st.paddingTop, st.paddingRight, st.paddingBottom, st.paddingLeft].map((v) => Math.round(parseFloat(v))); return { sel: sel(el), max: Math.max(...p) }; })
    .filter((p) => p.max > 24)
    .map((p) => `${p.sel}:${p.max}`);
  const main = document.querySelector("main#uz-main");
  const first = main ? [...main.querySelectorAll("*")].find((el) => { const r = el.getBoundingClientRect(); const st = getComputedStyle(el); return r.height > 8 && r.width > 8 && st.position !== "absolute" && st.visibility !== "hidden"; }) : null;
  const box = (s) => { const el = document.querySelector(s); if (!el) return null; const r = el.getBoundingClientRect(); return { w: Math.round(r.width), h: Math.round(r.height), y: Math.round(r.top + window.scrollY) }; };
  const grid = box(".rg-input-grid");
  const editor = box(".rg-editor");
  const rail = box(".rg-rail");
  return {
    vh,
    docH: document.documentElement.scrollHeight,
    overflowBy: Math.max(0, document.documentElement.scrollHeight - vh),
    mainOverflow: main ? Math.max(0, main.scrollHeight - main.clientHeight) : 0,
    scrollers,
    hscrollers,
    padded,
    topGap: first && main ? Math.round(first.getBoundingClientRect().top - main.getBoundingClientRect().top) : null,
    composerPct: editor && grid ? Math.round((editor.w / grid.w) * 100) : null,
    railPct: rail && grid ? Math.round((rail.w / grid.w) * 100) : null,
    instrument: box(".rg-inst-box"),
    screen: (document.querySelector("[data-screen]") || {}).dataset?.screen ?? null,
    lang: document.documentElement.lang,
    signedOut: document.body.innerText.includes("Sign in to continue"),
  };
};

const browser = await chromium.launch({ args: browserBarrierArgs(), channel: "chrome", headless: true });
const rows = [];
for (const [label, width, height, dpr] of VIEWPORTS) {
  for (const lang of langsArg.split(",")) {
    for (const s of SCREENS) {
      const ctx = await browser.newContext({ viewport: { width, height }, deviceScaleFactor: dpr });
      await ctx.addCookies(rawCookies.map((c) => { const [name, ...rest] = c.split("="); return { name, value: rest.join("="), domain: api.hostname, path: "/", secure: true, httpOnly: name !== "mr_csrf", sameSite: "None" }; }));
      await ctx.addInitScript((l) => { try { localStorage.setItem("myrehab_lang", l); localStorage.setItem("uz.lang", l); } catch {} }, lang);
      const page = await ctx.newPage();
      const consoleErrors = [];
      page.on("console", (m) => { if (m.type() === "error") consoleErrors.push(m.text().slice(0, 120)); });
      let read = null;
      try {
        await page.goto(origin + s.path, { waitUntil: "domcontentloaded", timeout: 120000 });
        await page.locator(s.wait).first().waitFor({ timeout: 90000 });
        await page.evaluate(() => document.fonts.ready);
        await page.waitForTimeout(2500);
        read = await page.evaluate(READ);
      } catch (error) {
        read = { error: String(error).slice(0, 140) };
      }
      const fails = [];
      if (read.error) fails.push("open:" + read.error);
      else if (read.signedOut) fails.push("signed-out");
      else {
        if (s.screen !== "plan" && read.overflowBy > 1) fails.push(`page grows by ${read.overflowBy}`);
        if (s.screen !== "plan" && read.mainOverflow > 0) fails.push(`content area overflows by ${read.mainOverflow}`);
        const allowed = read.scrollers.filter((x) => !x.startsWith("textarea") && !x.includes("rail-history") && !x.includes("rg-rail-more") && !x.includes("rg-readiness-body") && !x.includes("rg-outcome-detail"));
        if (allowed.length) fails.push("scrollers " + allowed.join("|"));
        if (read.hscrollers.length) fails.push("sideways " + read.hscrollers.join("|"));
        if (read.padded.length) fails.push("padding " + read.padded.join("|"));
        if ((read.topGap ?? 0) > 8) fails.push(`top gap ${read.topGap}`);
        if (s.screen === "input" && read.composerPct !== null && (read.composerPct < 63 || read.composerPct > 74)) fails.push(`composer ${read.composerPct}%`);
        if (consoleErrors.length) fails.push("console " + consoleErrors.length);
      }
      rows.push({ label, lang, screen: s.screen, ...read, fails });
      console.log(`${label.padEnd(20)} ${lang.padEnd(8)} ${String(s.screen).padEnd(9)} ${fails.length ? "FAIL " + fails.join("; ") : "pass"}`);
      if (fails.length) await page.screenshot({ path: `${OUT}/${s.screen}-${label}-${lang}.png` }).catch(() => {});
      await ctx.close();
    }
  }
}
await browser.close();
writeFileSync(`${OUT}/result.json`, JSON.stringify({ frontend: build.commit, backend: health.build, at: new Date().toISOString(), rows }, null, 1));
const failed = rows.filter((r) => r.fails.length);
console.log(`\nCHECKED ${rows.length}  FAILED ${failed.length}`);
for (const r of failed) console.log(`  ${r.screen} ${r.label} ${r.lang}: ${r.fails.join("; ")}`);
process.exit(failed.length ? 1 : 0);
