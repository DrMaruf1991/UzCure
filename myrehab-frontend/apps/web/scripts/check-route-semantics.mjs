import { existsSync, readFileSync } from "node:fs";
import { resolve } from "node:path";
import { renderDerivedGateEffects } from "./lib/render-derived-workspace-gate.mjs";

const appRoot = resolve(process.cwd(), "src", "app");
// The React app owns its route manifest (src/lib/route-manifest.ts). This gate
// used to read the legacy HTML app's copy, which would have taken CI down the
// moment that app was deleted. check-route-manifest-parity.mjs proves the two
// agree for as long as the legacy app exists.
const manifestFile = resolve(process.cwd(), "src", "lib", "route-manifest.ts");
const manifestText = readFileSync(manifestFile, "utf8");
const manifestMatch = manifestText.match(/export const routeManifest\s*=\s*(\{[\s\S]*?\})\s*as const/);
if (!manifestMatch) throw new Error("Unable to parse the React route manifest");
const workspaceManifest = Function(`return ${manifestMatch[1]}`)();
const manifestRoutes = Object.values(workspaceManifest).flat().map((route) => `/dashboard/${route}`);
const shellRoutes = ["/dashboard", "/dashboard/admin", "/dashboard/caregiver", "/dashboard/clinic", "/dashboard/nurse"];
const requiredRoutes = [...new Set([...shellRoutes, ...manifestRoutes])].sort();
const failures = [];
function routeFile(route) { return resolve(appRoot, ...route.split("/").filter(Boolean), "page.tsx"); }

/**
 * Return the page source concatenated with every local module it reaches,
 * transitively. A route that wraps its content in a shared shell, and whose
 * shell in turn pulls links or primitives from src/lib, still has to end up with
 * a main landmark, an h1, a labelled region and a correct chart link — this
 * gathers the markup and helpers that actually reach the page, at any depth.
 */
function shellAwareMarkup(file, seen = new Set()) {
  const resolved = resolve(file);
  if (seen.has(resolved) || !existsSync(resolved)) return "";
  seen.add(resolved);
  const text = readFileSync(resolved, "utf8");
  let combined = text;
  for (const [, , specifier] of text.matchAll(/from\s+(["'])@\/((?:components|lib)\/[\w/-]+)\1/g)) {
    for (const ext of [".tsx", ".ts"]) {
      const dep = resolve(process.cwd(), "src", `${specifier}${ext}`);
      if (existsSync(dep)) {
        combined += "\n" + shellAwareMarkup(dep, seen);
        break;
      }
    }
  }
  return combined;
}
for (const route of requiredRoutes) {
  const file = routeFile(route);
  if (!existsSync(file)) { failures.push(route + ": missing page.tsx"); continue; }
  // A route may render its landmarks directly, or delegate them to a shell
  // component. Follow the delegation so the requirement is still enforced on the
  // markup that actually reaches the page, rather than passing a route that
  // merely repeats the literals in its own file.
  const text = shellAwareMarkup(file);
  if (!/<main\b/.test(text)) failures.push(route + ": page shell lacks a main landmark");
  if (!/<h1\b/.test(text)) failures.push(route + ": page shell lacks a durable h1");
  if (!/aria-labelledby="[^"]+"/.test(text)) failures.push(route + ": page section lacks aria-labelledby");
}
const css = readFileSync(resolve(appRoot, "globals.css"), "utf8");
for (const selector of [".route-heading", ".dashboard-layout :where", ".notification-item"]) if (!css.includes(selector)) failures.push("globals.css: missing mobile reflow guard " + selector);
for (const token of ["--clinical-blue", "--clinical-teal", "--clinical-navy"]) if (!css.includes(token)) failures.push("globals.css: missing medical design token " + token);
// Checked against the markup the /dashboard/patients route actually renders, so
// the rule follows the route rather than a component filename.
const doctorPatientsRoute = shellAwareMarkup(routeFile("/dashboard/patients"));
if (!doctorPatientsRoute.includes("/dashboard/patient-chart?patient_id=")) failures.push("/dashboard/patients: assigned-patient rows must link to the React patient chart with a patient_id");
if (/screen-patient-chart|patient-chart\.html|#patient-chart/.test(doctorPatientsRoute)) failures.push("/dashboard/patients: assigned-patient rows must not point back to legacy patient-chart HTML");
/**
 * Exactly one h1 per workspace route.
 *
 * This rule used to be the inverse: each gate owned its route, so each gate had
 * to carry an h1 in every state and was forbidden a h2. Now WorkspaceShell
 * renders the route heading, so a gate that still emits its own h1 produces two
 * h1 elements on one page — a real accessibility defect for anyone navigating by
 * heading level. Line 53 above already proves each route HAS an h1 (from the
 * shell); this proves it has only one, and it follows the routes rather than a
 * hand-maintained component list, so a newly added gate is covered automatically.
 *
 * /dashboard is the signed-out redirect boundary: no role is resolved yet, so it
 * has no workspace shell and owns its h1 directly in page.tsx. The one-h1 rule
 * still applies to it — only the shell requirement does not.
 */
const routesWithoutShell = new Set(["/dashboard"]);
for (const route of requiredRoutes) {
  const file = routeFile(route);
  if (!existsSync(file)) continue;
  const pageText = readFileSync(file, "utf8");
  const shellLess = routesWithoutShell.has(route);
  if (!shellLess && !pageText.includes("WorkspaceShell")) {
    failures.push(route + ": workspace route must render inside WorkspaceShell");
    continue;
  }

  // Where the h1 may live differs by route kind, so the rule is counted rather
  // than assumed.
  //
  // A shell route gets its h1 from WorkspaceShell, so ANY imported component
  // carrying one produces a second: that stays a failure.
  //
  // A shell-less route has no shell to provide one, so its single h1 may sit in
  // page.tsx or in exactly one imported component. /dashboard is a server
  // component and its heading was three hardcoded English strings; localizing
  // them requires useLanguage(), which requires a client component. Moving the
  // h1 into one is not a defect -- the route still has exactly one h1. Counting
  // the sources catches a genuine duplicate either way, and no longer reports a
  // move as a duplication.
  const h1Sources = [];
  if (/<h1\b/.test(pageText)) h1Sources.push("page.tsx");
  for (const [, , specifier] of pageText.matchAll(/from\s+(["'])@\/(components\/[\w/-]+)\1/g)) {
    if (specifier.includes("uz/app-shell")) continue;
    for (const ext of [".tsx", ".ts"]) {
      const dep = resolve(process.cwd(), "src", `${specifier}${ext}`);
      if (!existsSync(dep)) continue;
      if (/<h1\b/.test(readFileSync(dep, "utf8"))) h1Sources.push(specifier);
      break;
    }
  }

  if (shellLess) {
    if (h1Sources.length !== 1) {
      failures.push(
        `${route}: a shell-less route needs exactly one h1 source, found ${h1Sources.length}` +
          (h1Sources.length ? ` (${h1Sources.join(", ")})` : ""),
      );
    }
  } else {
    for (const source of h1Sources.filter((s) => s !== "page.tsx")) {
      failures.push(`${route}: ${source} emits its own h1, giving the route two h1 elements`);
    }
  }
}
/**
 * The pain/mood sliders must clear the 40px target-size floor.
 *
 * e2e/route-sweep.spec.ts enforces that floor on every visible control, but it
 * runs without a backend session, so the daily check-in form never renders and
 * its range inputs are never measured. The sliders sat at 24px for exactly that
 * reason. This asserts the declared height directly, so the gap CI cannot see
 * is still covered.
 */
const themeCss = readFileSync(resolve(appRoot, "uzcure-theme.css"), "utf8");
const rangeRule = themeCss.match(/\.uz-app input\[type=(?:"range"|'range')\]\s*\{([^}]*)\}/);
const rangeHeight = rangeRule && rangeRule[1].match(/height:\s*([\d.]+)rem/);
if (!rangeHeight || Number(rangeHeight[1]) < 2.5) {
  failures.push(`uzcure-theme.css: .uz-app input[type="range"] must declare height >= 2.5rem (UzCure 40px target policy; WCAG 2.5.8 AA is 24px, 2.5.5 AAA is 44px); found ${rangeHeight ? rangeHeight[1] + "rem" : "no rem height"}`);
}
const patientNotificationsGate = readFileSync(resolve(process.cwd(), "src", "components", "patient-notifications-gate.tsx"), "utf8");
if (/<main\b/.test(patientNotificationsGate)) failures.push("patient-notifications-gate.tsx: nested gate must not emit a second main landmark");
/**
 * WORKSPACE SESSION VALIDATION, before any protected fan-out.
 *
 * This rule used to be spelled as one literal in one file: doctor-settings-gate
 * had to contain the characters `session.role !== "doctor"` before its first
 * `apiFetch("/auth/me")`. That spelling went stale the moment the single role
 * resolver landed (86855b1f) and the gate stopped comparing raw strings, and a
 * stale spelling hid the requirement it stood for, which NO doctor gate met:
 *
 *   `useSession()` publishes four states and sets `role` to null in three of
 *   them, so `role !== "doctor"` answers "forbidden" for a session that is
 *   still loading, that is signed out, and — worst — one whose lookup FAILED.
 *   The screen then states a fact about the reader's role that the server
 *   never asserted (mandate §2), and it does so on every cold load.
 *
 * So the assertion is now about the requirement rather than the spelling, and
 * it holds for every gated panel below rather than for one file:
 *
 *   1. the panel consumes the SHARED session (`useSession()`);
 *   2. it resolves it through the shared gate (`workspaceGateState`), which is
 *      the only function that reads `session.status` and the merged role
 *      resolver together;
 *   3. that resolution appears BEFORE the panel's first protected `apiFetch`;
 *   4. the effect re-runs on `session.status`, not on `session.role` alone —
 *      an effect keyed only to the role never re-runs when a session moves
 *      from `loading` to `error`, so the false denial would stay on screen;
 *   5. the panel does NOT re-implement role resolution with a literal next to
 *      the shared resolver, which is how the shell and a panel come to
 *      disagree about the same session.
 *
 * DEFERRED, NOT EXEMPT. The doctor panels below are being changed in other
 * open branches this wave; converting them here would fork those files. They
 * are listed so the ledger is explicit, and the list is asserted to be exactly
 * what is still unconverted: a panel that leaves the list can never return to
 * it, and a NEW gate is never on it.
 */
const GATED_PANELS = [
  { file: "doctor-settings-gate.tsx", workspace: "doctor" },
  { file: "doctor-mdt-gate.tsx", workspace: "doctor" },
  { file: "doctor-audit-shared.tsx", workspace: "doctor" },
  { file: "patient-chart-gate.tsx", workspace: "doctor" },
];
const DEFERRED_PANELS = [
  "doctor-monitoring-gate.tsx",
  "doctor-inbox-gate.tsx",
  "doctor-plans-gate.tsx",
  "doctor-plan-review-gate.tsx",
];
for (const { file, workspace } of GATED_PANELS) {
  const source = readFileSync(resolve(process.cwd(), "src", "components", file), "utf8");
  const sessionIndex = source.indexOf("useSession()");
  const doubleQuoted = source.indexOf(`workspaceGateState(session, "${workspace}")`);
  const gateIndex = doubleQuoted === -1 ? source.indexOf(`workspaceGateState(session, '${workspace}')`) : doubleQuoted;
  if (sessionIndex === -1) failures.push(`${file}: must consume the shared workspace session (useSession)`);
  if (gateIndex === -1) failures.push(`${file}: must resolve the shared workspace session through workspaceGateState before protected fan-out requests`);
  /* Ordering is asserted INSIDE the mount effect that carries the gate, not
     across the whole file: a save handler declared above the effect also calls
     apiFetch, and it is not a mount fan-out. The effect body is taken by brace
     matching from the `useEffect(` that encloses the gate resolution. */
  /* A panel built on lib/use-read.ts resolves the gate IN RENDER and hands
     it to each read as `enabled`: a render re-runs on every session change
     (loading → ready → error), which is the guarantee the effect's
     session.status dependency gives below, and no read can fire before the
     gate says "ready". Held to that: the gate is a named const, and every
     useRead( in the file is enabled by it (directly, or through an `enabled`
     prop the gated parent passes down). */
  const gateConst = gateIndex === -1 ? null : source.slice(0, gateIndex).match(/const\s+(\w+)\s*=\s*$/);
  const reads = [...source.matchAll(/useRead\(([\s\S]*?)\);/g)].map((match) => match[1]);
  if (gateConst && reads.length) {
    const gated = new RegExp(`\\b${gateConst[1]}\\s*===\\s*["']ready["']|\\benabled\\b`);
    for (const read of reads) if (!gated.test(read)) failures.push(`${file}: a useRead is not enabled by the workspace gate (${gateConst[1]} === "ready")`);
  } else if (gateConst && renderDerivedGateEffects(source, gateConst[1]).matched) {
    for (const error of renderDerivedGateEffects(source, gateConst[1]).errors) failures.push(`${file}: ${error}`);
  } else if (gateIndex !== -1) {
    /* Ordering and dependencies are asserted INSIDE the mount effect that
       carries the gate, not across the whole file: a save handler declared
       above the effect also calls apiFetch, and it is not a mount fan-out.
       The effect runs from its `useEffect(` to the `}, [deps]);` that closes
       it — found by pattern rather than by brace counting, because these files
       carry prose comments full of unbalanced parentheses. */
    const effectStart = source.lastIndexOf("useEffect(", gateIndex);
    const close = /\}\s*,\s*\[([^\]]*)\]\s*\)\s*;/g;
    close.lastIndex = gateIndex;
    const closed = close.exec(source);
    if (effectStart === -1 || !closed) failures.push(`${file}: resolves the workspace session outside the effect that loads its data`);
    else {
      const body = source.slice(effectStart, closed.index);
      const gateInBody = body.indexOf("workspaceGateState(session,");
      const fanoutInBody = body.search(/apiFetch\(\s*['"`/]|(?:^|[^.\w])load[A-Z]\w*\(/);
      if (fanoutInBody !== -1 && gateInBody > fanoutInBody) failures.push(`${file}: resolves the workspace session after it has already requested protected data`);
      /* Read the dependency array itself. A bare `/session\.status/` over the
         whole file passes on a component that merely has a LOCAL variable named
         `session` carrying a status field — doctor-mdt-gate has exactly that
         (`MdtSession.status`), so a file-wide test silently exempted the very
         panel it was written to hold. */
      if (!/(?:^|[^.\w])session\.status(?![\w])/.test(closed[1])) failures.push(`${file}: the load effect must re-run on session.status; an effect keyed to session.role alone never sees a session that failed to load`);
    }
  }
  /* A panel that re-implements role resolution next to the shared resolver is
     how the shell and a panel come to disagree about the same session: the
     shell admits the aliases lib/role-route.ts resolves, a literal refuses
     them, and the rail then offers a screen whose own panel calls it
     forbidden. */
  if (/session\.role\s*[!=]==\s*['"](doctor|patient|nurse|caregiver|clinic_admin|admin|gp|physician|system_admin|family_doctor)['"]/.test(source)) failures.push(`${file}: re-implements role resolution with a literal next to the shared resolver`);
}
const stillUnconverted = DEFERRED_PANELS.filter((file) => {
  const path = resolve(process.cwd(), "src", "components", file);
  return existsSync(path) && !readFileSync(path, "utf8").includes("workspaceGateState");
});
if (stillUnconverted.length !== DEFERRED_PANELS.length) failures.push(`route-semantics: ${DEFERRED_PANELS.filter((f) => !stillUnconverted.includes(f)).join(", ")} now resolve the shared workspace session — move them out of DEFERRED_PANELS and into GATED_PANELS`);
if (failures.length) { console.error("Route semantics check failed:"); for (const failure of failures) console.error("- " + failure); process.exit(1); }
console.log(`Route semantics check passed for ${requiredRoutes.length} React routes derived from the workspace route manifest.`);
