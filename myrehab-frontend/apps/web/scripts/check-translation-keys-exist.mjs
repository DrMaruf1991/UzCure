/**
 * Every translation key used in code must exist in the corpus.
 *
 * WHY THIS EXISTS
 *
 * `t("key", "English fallback")` renders the fallback when the key is absent. So
 * a call that looks translated in review can render English to every reader, in
 * every language, forever. Found on production, on the patient's own care plan:
 *
 *     /dashboard/patient-plan  in Uzbek showed "Watch demonstration",
 *                              "Rehabilitation phases", "Planned duration",
 *                              "Started", "Expected finish", "Near-term",
 *                              "Long-term", "sets", "repetitions", "seconds"
 *
 * Twenty keys on that one page existed in NO corpus. The page a recovering
 * patient reads most was substantially English for a Russian or Uzbek reader.
 *
 * WHY EVERY EXISTING GUARD MISSED IT
 *
 *   check-locale-integrity   compares the four locales to EACH OTHER. A key
 *                            missing from all four keeps parity perfectly, so it
 *                            is invisible there.
 *   check-hardcoded-copy     sees `{t(...)}` -- an expression, not a literal --
 *                            and is satisfied.
 *   the browser suite        asserts particular strings on particular routes.
 *                            Nobody had written an assertion for these, and a
 *                            string nobody asserts is never checked.
 *
 * Three guards, all green, all blind to the same defect. This one closes it by
 * comparing code against the corpus rather than the corpus against itself.
 *
 * SCOPE
 *
 * Only calls with a literal key are checked. `t(someVariable)` cannot be
 * resolved statically and is skipped rather than guessed at -- a false failure
 * here would train people to ignore the guard.
 */
import { readFileSync, readdirSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { dirname, join, relative, resolve, sep } from "node:path";
import { translationKeyUsage, missingTranslations } from "./lib/translation-key-usage.mjs";

const here = dirname(fileURLToPath(import.meta.url));
const srcDir = resolve(join(here, "..", "src"));
const localesDir = join(srcDir, "locales");

const LOCALES = ["en", "uz", "ru", "uz-Cyrl"];

const corpora = new Map();
for (const locale of LOCALES) {
  const raw = readFileSync(join(localesDir, `${locale}.json`), "utf8").replace(/^﻿/, "");
  corpora.set(locale, JSON.parse(raw));
}

// These existing declaration owners also carry indirect key/fallback records.
const DATA_KEY_FILES = new Set(["lib/plan-failures.ts", "components/uz/plan-workspace.tsx"]);
const TUPLE_KEY_FILES = new Set(["components/doctor-plan-review-gate.tsx", "components/doctor-plans-gate.tsx", "components/uz/plan-workspace.tsx", "components/uz/plan-evidence.tsx", "lib/refusal.tsx"]);

function walk(dir, out = []) {
  for (const entry of readdirSync(dir, { withFileTypes: true })) {
    if (entry.name === "node_modules" || entry.name.startsWith(".")) continue;
    const full = join(dir, entry.name);
    if (full === localesDir) continue;
    if (entry.isDirectory()) walk(full, out);
    else if (/\.(tsx|ts)$/.test(entry.name)) out.push(full);
  }
  return out;
}

const usage = walk(srcDir).flatMap(file => {
  const relSrc = relative(srcDir, file).split(sep).join("/");
  return translationKeyUsage(readFileSync(file, "utf8"), file, {
    dataRecords: DATA_KEY_FILES.has(relSrc), tupleRecords: TUPLE_KEY_FILES.has(relSrc),
  }).map(item => ({ ...item, file: relative(join(here, ".."), file).split(sep).join("/") }));
});
const missing = missingTranslations(usage, corpora);

if (missing.length) {
  const everywhere = missing.filter((m) => m.everywhere);
  const partial = missing.filter((m) => !m.everywhere);

  console.error(`Translation keys used in code but missing from the corpus (${missing.length}):`);
  if (everywhere.length) {
    console.error("");
    console.error("  Missing from EVERY locale — the English fallback is what every reader sees:");
    for (const m of everywhere) console.error(`    ${m.file}:${m.line}  ${m.key}`);
  }
  if (partial.length) {
    console.error("");
    console.error("  Missing from some locales — English in those languages only:");
    for (const m of partial) {
      console.error(`    ${m.file}:${m.line}  ${m.key}  absent in ${m.absentIn.join(", ")}`);
    }
  }
  console.error("");
  console.error("Add the key to all four locales. A fallback is not a translation:");
  console.error("it renders English and every other locale check still passes.");
  process.exit(1);
}

const total = new Set(usage.map(item => item.key)).size;

console.log(
  `Translation key check passed: ${total} distinct keys used in code, all present in ` +
    `${LOCALES.length} locales.`,
);
process.exit(0);
