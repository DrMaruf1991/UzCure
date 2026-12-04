/**
 * A component no route can reach must not sit in the tree pretending to be code.
 *
 * WHY THIS EXISTS
 *
 * Five components survived the migration to `components/uz/*` and were never
 * deleted. Nothing imports them, no route renders them, and the bundler does not
 * ship them, but they still looked like production code:
 *
 *   doctor-worklist-gate.tsx    superseded by components/uz/doctor-today
 *   doctor-patients-gate.tsx    superseded by components/uz/doctor-patients
 *   patient-plan-gate.tsx       superseded by components/uz/patient-plan
 *   patient-progress-gate.tsx   superseded by components/uz/patient-progress
 *   patient-profile-gate.tsx    route has no page.tsx at all
 *
 * They cost real work before this guard existed: three of them were translated
 * into four languages by someone who had no way to tell they were dead. One of
 * them, doctor-worklist-gate.tsx, still rendered migration scaffolding a
 * clinician must never see -- "Live source required", "no fake counts shown",
 * "Evidence boundary: ... is fabricated" -- copy that the doctor Today page has
 * an explicit assertion against (workspace-auth.spec.ts:297). Dead code cannot
 * be reviewed against the product's own standards, because nobody reviews a page
 * they cannot open.
 *
 * HOW REACHABILITY IS DECIDED
 *
 * Not by grepping for the export name. A module can be reached through a
 * re-export or a barrel file that never mentions it. This walks the real import
 * graph: every Next.js entrypoint under src/app is a root, and every import
 * specifier that resolves inside src is followed transitively. Anything under
 * src/components the walk never reaches cannot be rendered by any route.
 *
 * The walk was validated in both directions before this guard was committed:
 * eleven known-live components came back reachable, and the five dead ones came
 * back unreachable. A production build agreed independently -- a unique string
 * from each live component appears in .next, and a unique string from each dead
 * component does not.
 *
 * THE BASELINE
 *
 * The known orphans are frozen. A NEW unreachable component fails the build; the
 * existing ones are recorded so the debt is visible and can only shrink. Delete
 * one and this guard tells you to update the baseline, exactly like
 * check-hardcoded-copy.mjs.
 */
import { readFileSync, readdirSync, statSync, writeFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { dirname, join, relative, resolve as resolvePath } from "node:path";

const here = dirname(fileURLToPath(import.meta.url));
const srcDir = resolvePath(join(here, "..", "src"));
const appDir = join(srcDir, "app");
const componentsDir = join(srcDir, "components");

/** File stems Next.js treats as entrypoints in the app router. */
const ENTRY_STEMS = new Set([
  "page", "layout", "template", "error", "loading", "not-found", "route",
  "default", "global-error",
]);

const EXTS = [".tsx", ".ts", ".jsx", ".js", ".json"];

/** `import ... from "x"`, `export ... from "x"`, and `import("x")`. */
const IMPORT_RE =
  /(?:import|export)\s+(?:[\w*{}\s,]+\s+from\s+)?["']([^"']+)["']|import\s*\(\s*["']([^"']+)["']\s*\)/g;

function walkFiles(dir, predicate, out = []) {
  for (const entry of readdirSync(dir, { withFileTypes: true })) {
    if (entry.name === "node_modules" || entry.name.startsWith(".")) continue;
    const full = join(dir, entry.name);
    if (entry.isDirectory()) walkFiles(full, predicate, out);
    else if (predicate(entry.name)) out.push(full);
  }
  return out;
}

function isFile(path) {
  try {
    return statSync(path).isFile();
  } catch {
    return false;
  }
}

/** Resolve an import specifier to a file inside src, or null if it leaves src. */
function resolveSpecifier(spec, importer) {
  let base;
  if (spec.startsWith("@/")) base = join(srcDir, spec.slice(2));
  else if (spec.startsWith(".")) base = resolvePath(dirname(importer), spec);
  else return null; // bare package specifier

  const candidates = [
    base,
    ...EXTS.map((e) => base + e),
    ...EXTS.map((e) => join(base, `index${e}`)),
  ];
  return candidates.find(isFile) ?? null;
}

const roots = walkFiles(appDir, (name) => {
  const dot = name.lastIndexOf(".");
  if (dot < 0) return false;
  return (
    [".tsx", ".ts"].includes(name.slice(dot)) &&
    ENTRY_STEMS.has(name.slice(0, dot))
  );
});
for (const extra of ["middleware.ts", "instrumentation.ts"]) {
  const path = join(srcDir, extra);
  if (isFile(path)) roots.push(path);
}

const reached = new Set();
const stack = [...roots];
while (stack.length) {
  const current = stack.pop();
  if (reached.has(current)) continue;
  reached.add(current);
  if (current.endsWith(".json")) continue;
  let source;
  try {
    source = readFileSync(current, "utf8");
  } catch {
    continue;
  }
  for (const match of source.matchAll(IMPORT_RE)) {
    const spec = match[1] ?? match[2];
    if (!spec) continue;
    const target = resolveSpecifier(spec, current);
    if (target && !reached.has(target)) stack.push(target);
  }
}

const orphans = walkFiles(componentsDir, (name) => name.endsWith(".tsx"))
  .filter((path) => !reached.has(path))
  .map((path) => relative(join(here, ".."), path).replace(/\\/g, "/"))
  .sort();

// A walk that reaches nothing would report every component as an orphan and
// look like a catastrophic finding. Refuse to report rather than cry wolf.
if (roots.length === 0 || reached.size <= roots.length) {
  console.error(
    `Reachability walk is not working: ${roots.length} entrypoints reached ${reached.size} modules.`,
  );
  process.exit(1);
}

const baselinePath = join(here, "unreachable-components-baseline.json");
let baseline = [];
let baselineExists = true;
try {
  // A BOM makes JSON.parse throw, and Windows editors and PowerShell's
  // `Out-File -Encoding utf8` both write one. Silently falling back to an empty
  // baseline would then report every known orphan as newly added and fail the
  // build for the wrong reason, so the BOM is stripped and a genuinely
  // unparseable baseline is reported as itself rather than swallowed.
  const raw = readFileSync(baselinePath, "utf8").replace(/^﻿/, "");
  baseline = JSON.parse(raw);
  if (!Array.isArray(baseline)) throw new TypeError("baseline is not an array");
} catch (error) {
  if (error?.code === "ENOENT") {
    baselineExists = false;
    baseline = [];
  } else {
    console.error(`Cannot read ${relative(join(here, ".."), baselinePath)}: ${error.message}`);
    console.error("Fix the file, or regenerate it with --write-baseline.");
    process.exit(1);
  }
}

if (process.argv.includes("--write-baseline")) {
  writeFileSync(baselinePath, `${JSON.stringify(orphans, null, 2)}\n`);
  console.log(`Baseline written: ${orphans.length} unreachable component(s).`);
  process.exit(0);
}

const known = new Set(baseline);
const added = orphans.filter((f) => !known.has(f));
const removed = baseline.filter((f) => !orphans.includes(f));

if (added.length) {
  if (!baselineExists) {
    console.error("No baseline file exists yet. Create one with --write-baseline.");
  }
  console.error(`Unreachable component(s) added (${added.length}):`);
  for (const f of added) console.error(`  - ${f}`);
  console.error("");
  console.error(
    "No route can render these, so nobody can review them and the bundler will",
  );
  console.error(
    "not ship them. Wire them to a route, or delete them. Do not translate them.",
  );
  process.exit(1);
}

if (removed.length) {
  console.log(`Unreachable components removed (${removed.length}):`);
  for (const f of removed) console.log(`  ${f}`);
  console.log(
    "Update scripts/unreachable-components-baseline.json to lock the improvement in.",
  );
}

console.log(
  `Unreachable component check passed: ${roots.length} entrypoints reach ${reached.size} modules; ` +
    `${orphans.length} known unreachable component(s), none added.`,
);
process.exit(0);
