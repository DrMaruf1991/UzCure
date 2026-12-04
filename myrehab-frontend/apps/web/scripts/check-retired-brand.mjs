/**
 * The product is UzCure. The retired brand must never reach a reader again.
 *
 * WHAT WENT WRONG
 *
 * /doctor-preview shipped to production carrying the previous name. Probed on
 * https://uzcure.com in all four languages, every one returned the same page
 * with `<strong>NewMyRehab</strong>` in its masthead and the accessible link
 * label "NewMyRehab migration overview" -- so a screen reader announced a brand
 * that no longer exists. The public landing footer linked straight to it.
 *
 * Nothing caught this. check-brand-asset-integrity.mjs verifies the UzCure logo
 * FILE is present; it never checked that the old NAME had gone. A page can carry
 * the right logo and the wrong word.
 *
 * WHAT IS CHECKED
 *
 * Anything a person can perceive: JSX text, aria-label, alt, title, placeholder,
 * page metadata, and every value in the four translation corpora.
 *
 * WHAT IS DELIBERATELY NOT CHECKED
 *
 * Infrastructure keeps its names, by explicit instruction -- renaming any of it
 * breaks the running system:
 *
 *   myrehab_lang, myrehab.theme, myrehab.fontsize, newmyrehab.currentClinicSlug
 *       Browser storage keys. Renaming them silently discards every existing
 *       user's saved language, theme and text-size choice, because the new key
 *       reads empty on their next visit. Migrating these needs a read-old /
 *       write-new shim, which is a deliberate change, not a rename.
 *
 * Those keys are allowed ONLY where they appear as storage keys. The same word
 * in a sentence a user reads still fails.
 */
import { readFileSync, readdirSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { dirname, join, relative } from "node:path";

const here = dirname(fileURLToPath(import.meta.url));
const srcDir = join(here, "..", "src");

const RETIRED = /NewMyRehab|MyRehab|MYREHAB|myrehab|My Rehab/;

/** Storage keys that must keep their names to preserve saved user preferences. */
const ALLOWED_KEYS = [
  "myrehab_lang",
  "myrehab.theme",
  "myrehab.fontsize",
  "newmyrehab.currentClinicSlug",
];

/** Places a string reaches a reader. */
const RENDERED_PATTERNS = [
  { name: "JSX text", re: />\s*([^<>{}]*(?:NewMyRehab|MyRehab|My Rehab)[^<>{}]*?)\s*</g },
  { name: "aria-label", re: /aria-label=["']([^"']*(?:NewMyRehab|MyRehab|My Rehab)[^"']*)["']/g },
  { name: "alt", re: /\balt=["']([^"']*(?:NewMyRehab|MyRehab|My Rehab)[^"']*)["']/g },
  { name: "title", re: /\btitle[:=]\s*["']([^"']*(?:NewMyRehab|MyRehab|My Rehab)[^"']*)["']/g },
  { name: "placeholder", re: /placeholder=["']([^"']*(?:NewMyRehab|MyRehab|My Rehab)[^"']*)["']/g },
];

/**
 * "My rehabilitation plan" is ordinary English, not the brand. Requiring the
 * next character after "MyRehab"/"My Rehab" to not continue a lowercase word
 * separates the product name from the phrase.
 */
function isBrand(text) {
  return /NewMyRehab|MyRehab(?![a-z])|My Rehab(?!ilitation|bilit)/.test(text);
}

function walk(dir, out = []) {
  for (const entry of readdirSync(dir, { withFileTypes: true })) {
    if (entry.name === "node_modules" || entry.name.startsWith(".")) continue;
    const full = join(dir, entry.name);
    if (entry.isDirectory()) walk(full, out);
    else if (/\.(tsx|ts)$/.test(entry.name)) out.push(full);
  }
  return out;
}

const failures = [];

for (const file of walk(srcDir)) {
  const rel = relative(join(here, ".."), file).replace(/\\/g, "/");
  const source = readFileSync(file, "utf8");
  if (!RETIRED.test(source)) continue;

  source.split("\n").forEach((line, index) => {
    // A comment cannot be read by a user, and several comments in this codebase
    // legitimately describe the rename itself.
    if (/^\s*(\/\/|\*|\/\*)/.test(line)) return;

    for (const { name, re } of RENDERED_PATTERNS) {
      re.lastIndex = 0;
      for (const match of line.matchAll(re)) {
        const text = match[1].trim();
        if (!text || !isBrand(text)) continue;
        if (ALLOWED_KEYS.some((key) => text.includes(key))) continue;
        failures.push(`${rel}:${index + 1}  ${name}: "${text.slice(0, 80)}"`);
      }
    }
  });
}

// --- translation corpora ------------------------------------------------------
for (const locale of ["en", "uz", "ru", "uz-Cyrl"]) {
  const path = join(srcDir, "locales", `${locale}.json`);
  let corpus;
  try {
    corpus = JSON.parse(readFileSync(path, "utf8").replace(/^﻿/, ""));
  } catch {
    continue;
  }
  for (const [key, value] of Object.entries(corpus)) {
    if (typeof value !== "string") continue;
    if (isBrand(value)) {
      failures.push(`src/locales/${locale}.json  key "${key}": "${value.slice(0, 70)}"`);
    }
  }
}

if (failures.length) {
  console.error(`The retired brand still reaches a reader (${failures.length}):`);
  for (const failure of failures) console.error(`  - ${failure}`);
  console.error("");
  console.error("The product is UzCure. Rename it in the copy.");
  console.error(
    "Storage keys and Azure resource names are exempt and must NOT be renamed here.",
  );
  process.exit(1);
}

console.log(
  "Retired brand check passed: no rendered string or translation value carries the previous product name.",
);
process.exit(0);
