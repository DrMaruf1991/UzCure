/**
 * Recurrence barrier: role -> workspace -> landing contract (FINAL ledger
 * NAV-106, SEC-002, TEST-005; findings F05, F06, F07).
 *
 * Executes the REAL resolvers (lib/role-route.ts, components/uz/nav.ts) under
 * Node's native TypeScript stripping — no bundler, no copy of the logic — and
 * asserts what a caller actually receives:
 *   F05  an inherited Object.prototype name must not resolve to a function or
 *        object ("constructor" used to return `function Object()` as a route);
 *   F06  the landing resolver must accept exactly the roles the workspace
 *        resolver accepts ("physician" was a doctor to the shell and nobody to
 *        sign-in);
 *   F07  every workspace label must resolve through a key present in all four
 *        audited locales and the bundled chrome dictionary ("Care circle" had no
 *        key and rendered English in Russian and Uzbek).
 *
 * Usage: node --experimental-strip-types scripts/check-role-route-contract.mjs
 */
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { register } from "node:module";
import { dirname, resolve } from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";

const root = resolve(dirname(fileURLToPath(import.meta.url)), "..");

/* Resolve the app's "@/…" alias and extensionless TS imports the way the
   bundler does, so the modules run unmodified. */
const hooks = `
import { existsSync } from "node:fs";
import { pathToFileURL, fileURLToPath } from "node:url";
import { resolve as join, dirname } from "node:path";
const SRC = ${JSON.stringify(resolve(root, "src"))};
function tryTs(base) {
  for (const ext of [".ts", ".tsx", "/index.ts"]) if (existsSync(base + ext)) return pathToFileURL(base + ext).href;
  return null;
}
export async function resolve(specifier, context, next) {
  if (specifier.startsWith("@/")) {
    const hit = tryTs(join(SRC, specifier.slice(2)));
    if (hit) return { url: hit, shortCircuit: true };
  }
  if ((specifier.startsWith("./") || specifier.startsWith("../")) && context.parentURL?.startsWith("file:") && !/\\.[cm]?[jt]sx?$/.test(specifier)) {
    const hit = tryTs(join(dirname(fileURLToPath(context.parentURL)), specifier));
    if (hit) return { url: hit, shortCircuit: true };
  }
  return next(specifier, context);
}`;
register(`data:text/javascript,${encodeURIComponent(hooks)}`, pathToFileURL(root + "/"));

const roleRoute = await import(pathToFileURL(resolve(root, "src/lib/role-route.ts")).href);
const nav = await import(pathToFileURL(resolve(root, "src/components/uz/nav.ts")).href);
const { routeForRole } = roleRoute;
/* The shell's resolver, imported from where the shell imports it. */
const { workspaceForSessionRole } = nav;
/* Oracle: the sign-in destinations recorded in FINAL ledger Section 06. */
const WORKSPACE_LANDING = {
  doctor: "/dashboard/today",
  patient: "/dashboard/patient-today",
  nurse: "/dashboard/nurse",
  caregiver: "/dashboard/caregiver",
  clinic_admin: "/dashboard/clinic",
  admin: "/dashboard/admin",
  gp: "/dashboard/gp-today",
};
const { routeManifest } = await import(pathToFileURL(resolve(root, "src/lib/route-manifest.ts")).href);
const { chromeMessages } = await import(pathToFileURL(resolve(root, "src/lib/i18n/chrome.ts")).href);

const failures = [];
function check(label, fn) {
  try {
    fn();
    console.log(`  ✓ ${label}`);
  } catch (error) {
    failures.push(label);
    console.log(`  ✗ ${label}\n      ${String(error.message).split("\n").join("\n      ")}`);
  }
}

const WORKSPACES = ["doctor", "patient", "nurse", "caregiver", "clinic_admin", "admin", "gp"];
const CANONICAL = { doctor: "doctor", patient: "patient", nurse: "nurse", caregiver: "caregiver", clinic_admin: "clinic_admin", admin: "admin", gp: "gp" };
const ALIASES = { physician: "doctor", system_admin: "admin", family_doctor: "gp" };

console.log("NAV-106 / F05 — unknown and inherited names resolve to null");
for (const name of ["constructor", "toString", "__proto__", "hasOwnProperty", "valueOf", "isPrototypeOf", "", " ", "unknown", "doctor ", "0"]) {
  check(`routeForRole(${JSON.stringify(name)}) === null`, () => assert.equal(routeForRole(name), null));
  check(`workspaceForSessionRole(${JSON.stringify(name)}) === null`, () => assert.equal(workspaceForSessionRole(name), null));
}
for (const value of [null, undefined, 1, {}, ["doctor"]]) {
  check(`routeForRole(${JSON.stringify(value) ?? "undefined"}) === null`, () => assert.equal(routeForRole(value), null));
}

console.log("F06 — canonical roles and aliases: landing and workspace agree");
for (const [role, workspace] of Object.entries({ ...CANONICAL, ...ALIASES })) {
  for (const spelling of [role, role.toUpperCase(), role[0].toUpperCase() + role.slice(1)]) {
    check(`${JSON.stringify(spelling)} -> workspace ${workspace} -> ${WORKSPACE_LANDING[workspace]}`, () => {
      assert.equal(workspaceForSessionRole(spelling), workspace);
      assert.equal(routeForRole(spelling), WORKSPACE_LANDING[workspace]);
      assert.equal(typeof routeForRole(spelling), "string");
    });
  }
}
check("one implementation: nav.ts re-exports lib/role-route.ts's resolver", () => assert.equal(nav.workspaceForSessionRole, roleRoute.workspaceForSessionRole));

console.log("Landing routes are declared and navigable");
for (const workspace of WORKSPACES) {
  const landing = WORKSPACE_LANDING[workspace];
  const page = landing.replace("/dashboard/", "");
  check(`${workspace}: ${landing} is in routeManifest and is the first sidebar item`, () => {
    assert.ok(routeManifest[workspace].includes(page), `${page} missing from routeManifest.${workspace}`);
    assert.equal(nav.workspaceNav[workspace][0].href, landing);
  });
}

console.log("F07 — every workspace label is localized in all four languages");
const corpus = Object.fromEntries(["en", "ru", "uz", "uz-Cyrl"].map((lang) => [lang, JSON.parse(readFileSync(resolve(root, `src/locales/${lang}.json`), "utf8"))]));
for (const workspace of WORKSPACES) {
  const { label, i18nKey } = nav.workspaceLabel[workspace] ?? {};
  check(`${workspace}: label has an i18n key`, () => assert.ok(typeof i18nKey === "string" && i18nKey.length > 0, `no i18nKey for ${workspace} (${label})`));
  if (!i18nKey) continue;
  check(`${workspace}: English fallback equals the audited English value`, () => assert.equal(label, corpus.en[i18nKey]));
  for (const lang of ["ru", "uz", "uz-Cyrl"]) {
    check(`${workspace}: ${i18nKey} translated in ${lang} corpus and bundled chrome`, () => {
      assert.ok(corpus[lang][i18nKey]?.trim(), `${lang} corpus lacks ${i18nKey}`);
      assert.notEqual(corpus[lang][i18nKey], corpus.en[i18nKey], `${lang} value is the English text`);
      assert.equal(chromeMessages[lang]?.[i18nKey], corpus[lang][i18nKey], `chrome.ts ${lang} lacks ${i18nKey} (run scripts/generate-chrome-locale.mjs)`);
    });
  }
}

if (failures.length) {
  console.error(`\n${failures.length} role/route contract check(s) failed.`);
  process.exit(1);
}
console.log("\n✓ Role -> workspace -> landing contract holds for every canonical role, alias and inherited name");
