#!/usr/bin/env node
/**
 * Does the native React app have a runtime dependency on the legacy HTML app?
 *
 * The migration rule is that the legacy app is a design and data SOURCE, never a
 * runtime dependency — no embedding, no iframe, no compatibility wrapper. That
 * is easy to claim and easy to violate by accident: one `../../src/...` import,
 * one link to a `.html` file, and deleting the legacy tree takes production
 * down.
 *
 * This answers only the runtime-independence part of the removal gate
 * mechanically, so it can be re-run after every change. It deliberately does
 * not authorize deletion: route/data/behaviour/RBAC/browser parity is proved by
 * separate gates. Four things are checked here:
 *
 *   1. no embedding of any kind in the React source;
 *   2. no module specifier escaping apps/web;
 *   3. no runtime link or fetch to a .html file;
 *   4. every build script that reads the legacy tree self-disables when it is
 *      gone, so CI survives the deletion rather than going red on it.
 *
 * Exits non-zero with the specific blocker if any of those fail. A pass means
 * only that removing the legacy tree would not break the React runtime/build;
 * all other migration gates must still pass before deletion is authorized.
 */
import { existsSync, readFileSync, readdirSync, statSync } from "node:fs";
import { join, relative, resolve } from "node:path";

const root = process.cwd();
const srcDir = resolve(root, "src");
const scriptsDir = resolve(root, "scripts");
const blockers = [];
const notes = [];

function walk(dir, test) {
  for (const entry of readdirSync(dir)) {
    const full = join(dir, entry);
    if (statSync(full).isDirectory()) walk(full, test);
    else if (/\.(ts|tsx|js|jsx|mjs|css)$/.test(entry)) test(full, readFileSync(full, "utf8"));
  }
}

/* Comments record where a recovered value came from — provenance, not a
   dependency. Only code is a blocker, so comment lines are stripped first. */
function codeOnly(text) {
  return text
    .replace(/\/\*[\s\S]*?\*\//g, "")
    .split("\n")
    .filter((line) => !line.trim().startsWith("*") && !line.trim().startsWith("//"))
    .join("\n");
}

/* 1. Embedding. */
walk(srcDir, (file, text) => {
  const code = codeOnly(text);
  for (const [pattern, what] of [
    [/<iframe\b/i, "an iframe"],
    [/<embed\b/i, "an embed element"],
    [/<object\b/i, "an object element"],
  ]) {
    if (pattern.test(code)) blockers.push(`${relative(root, file)} renders ${what}`);
  }
});

/* 2. Module specifiers escaping apps/web. `@/` is mapped to ./src by tsconfig,
      so only relative specifiers can climb out. */
walk(srcDir, (file, text) => {
  const code = codeOnly(text);
  for (const [, specifier] of code.matchAll(/(?:from|import)\s*\(?\s*["']([^"']+)["']/g)) {
    if (!specifier.startsWith(".")) continue;
    const resolved = resolve(file, "..", specifier);
    if (!resolved.startsWith(srcDir)) {
      blockers.push(`${relative(root, file)} imports "${specifier}", which resolves outside src/`);
    }
  }
});

/* 3. Runtime references to a .html file. The offline fallback is a PWA asset the
      React app owns, not part of the legacy application. */
walk(srcDir, (file, text) => {
  const code = codeOnly(text);
  for (const [match] of code.matchAll(/["'][^"']*\.html(?:["'#?])/g)) {
    if (match.includes("offline.html")) continue;
    blockers.push(`${relative(root, file)} references ${match.trim()} at runtime`);
  }
});

/* 4. Build scripts that read the legacy APPLICATION must survive its deletion.
      Reaching ../../ is not itself a dependency — check-source-text-integrity
      does so to scan .github, which outlives the legacy app. Only paths into the
      legacy application's own directories count. */
const LEGACY_APP_DIRS = /"(?:src)"\s*,\s*"(?:js|styles)"|"index\.html"|"landing"/;
for (const entry of readdirSync(scriptsDir)) {
  if (!entry.endsWith(".mjs") || entry === "check-legacy-deletable.mjs") continue;
  const file = join(scriptsDir, entry);
  const text = readFileSync(file, "utf8");
  const climbs = /resolve\([^)]*"\.\.",\s*"\.\."/.test(text);
  const readsLegacy = climbs && LEGACY_APP_DIRS.test(text);
  if (!readsLegacy) continue;
  // It must test for the file's absence and exit successfully, rather than
  // throwing, so removing the legacy app does not turn CI red.
  const guarded = /existsSync\([^)]*\)/.test(text) && /process\.exit\(0\)/.test(text);
  if (guarded) notes.push(`${entry} reads the legacy tree but self-disables when it is gone`);
  else blockers.push(`${entry} reads the legacy tree and does NOT self-disable when it is gone`);
}

const legacyPresent = existsSync(resolve(root, "..", "..", "src", "js", "app"));

if (blockers.length) {
  console.error("Legacy HTML is NOT safe to delete yet:");
  for (const blocker of blockers) console.error("- " + blocker);
  process.exit(1);
}

for (const note of notes) console.log("  note: " + note);
console.log(
  legacyPresent
    ? "Legacy runtime-independence check passed: the React app has no runtime dependency on the legacy HTML, and every gate that reads it self-disables. This does not authorize deletion; all route/data/behaviour/RBAC/responsive/browser parity gates must also pass."
    : "Legacy runtime-independence check passed: the legacy HTML is already absent and the React app stands alone.",
);
