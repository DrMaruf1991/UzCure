/**
 * ONE COUNTED-MESSAGE MECHANISM, AND NOTHING BESIDE IT (root CG, 2026-10-12).
 *
 * A number and the words it counts are one message per plural category
 * (lib/i18n/counted.ts). This gate refuses every other way of joining them,
 * because each one shipped a defect in at least one language:
 *
 *   1. a corpus key family (`key.one` … `key.other`) that lacks a category its
 *      language requires, or a member without `{n}`, or a stray noun-only base
 *      entry beside it (the old pluralKey's "many" form);
 *   2. a corpus value or a TypeScript string that puts a number placeholder
 *      before a word outside a counted message ("{n} sets" -> "1 sets");
 *   3. a template literal or a concatenation that puts a number expression
 *      before translated text (`${n} minute${…}`, `n + " " + t(…)`);
 *   4. JSX that renders a number beside a translated label
 *      (`{phases.length} {c.tilePhases}` -> "3 Босқичлар" in uz-Cyrl);
 *   5. the retired helpers and hand-rolled plural rules (`pluralKey`,
 *      `countedLabel`, `countOf`, `unitOf`, `headCount`, `n === 1 ? "" : "s"`).
 *
 * A word that never inflects after a number in its language (a preposition,
 * a unit abbreviation, the Uzbek counter "та") is not a counted noun.
 *
 * Usage: node scripts/check-count-agreement.mjs [--self-test]
 */
import { readFileSync, readdirSync, statSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { dirname, join, relative } from "node:path";

const here = dirname(fileURLToPath(import.meta.url));
const web = join(here, "..");
const srcDir = join(web, "src");
const localeDir = join(srcDir, "locales");

const REQUIRED = { en: ["one", "other"], ru: ["one", "few", "many", "other"], uz: ["one", "other"], "uz-Cyrl": ["one", "other"] };
const CATEGORIES = ["one", "few", "many", "other"];

/* Placeholders that carry a number. */
/* `from`/`to` are not here: they are dates as often as numbers (adtShowing);
   nor are ordinal labels (`page`, `position`, `number`, `day`: "page 3", "Day 2"). */
const NUMBER_PLACEHOLDER = "(?:n|count|total|range|days|weeks|hours|minutes|max|min|shown|done|taken|ready|used|chars|declared|pages|stopped|of|peak|left|remaining|size|sets|reps|words|weeksTotal|sessions|editCount|items)";
/* Words that do not change with the number before them, per language. */
const INVARIANT = new Set([
  // English function words and unit abbreviations
  "of", "to", "from", "and", "or", "more", "done", "shown", "selected", "pending", "unread", "decided", "awaiting", "CPD", "min", "s", "h", "XP", "wk", "kg", "cm", "mm", "km", "m", "x", "MB", "KB", "GB", "mg", "ml", "bpm", "mmHg", "per",
  // Russian
  "из", "до", "и", "или", "ещё", "еще", "мин", "мин.", "с", "ч", "ч.", "дн.", "нед.", "мес.", "кг", "см", "мм", "км", "МБ", "КБ", "мг", "мл", "подх.", "повт.", "по",
  // Uzbek (Latin and Cyrillic): the counter "ta"/"та" and the case endings written apart
  "ta", "та", "tadan", "тадан", "tasi", "таси", "tasini", "тасини", "tasida", "тасида", "dan", "дан", "ga", "га", "gacha", "гача", "va", "ва", "yoki", "ёки", "daq", "дақ", "s", "с",
]);
const TEMPLATE = new RegExp(`\\{${NUMBER_PLACEHOLDER}\\}[ \\u00a0]+([\\p{L}][\\p{L}.\\-ʻʼ']*)`, "gu");

function uncountedWord(value) {
  for (const match of value.matchAll(TEMPLATE)) {
    if (!INVARIANT.has(match[1]) && !INVARIANT.has(match[1].replace(/[.]+$/, ""))) return match[0];
  }
  return null;
}

function walk(dir) {
  const out = [];
  for (const entry of readdirSync(dir)) {
    const full = join(dir, entry);
    if (statSync(full).isDirectory()) {
      if (entry === "node_modules" || entry === "locales" || entry === "generated") continue;
      out.push(...walk(full));
    } else if (/\.tsx?$/.test(entry)) {
      out.push(full);
    }
  }
  return out;
}

/* Comments may quote a defect; they are blanked (offsets and lines kept). */
function code(source) {
  return source
    .replace(/\/\*[\s\S]*?\*\//g, (m) => m.replace(/[^\n]/g, " "))
    .replace(/(^|[^:\\])\/\/[^\n]*/gm, (m, lead) => lead + " ".repeat(m.length - lead.length));
}
const lineOf = (text, index) => text.slice(0, index).split("\n").length;

export function checkCounts({ corpora, files }) {
  const problems = [];

  /* ---- 1. corpus key families ---- */
  const families = new Set();
  for (const corpus of Object.values(corpora)) {
    for (const [key, value] of Object.entries(corpus)) {
      const match = /^(.+)\.(one|few|many|other)$/.exec(key);
      if (!match) continue;
      /* `.other` is also an enum value name (ptPauseReason.other): a family is a
         key whose members are counted phrases, i.e. carry `{n}`, or whose
         `.one`/`.few`/`.many` exists. */
      if (match[2] !== "other" || String(value).includes("{n}")) families.add(match[1]);
    }
  }
  const used = new Map();
  for (const [file, text] of files) {
    for (const match of text.matchAll(/\b(?:counted|countedRange)\(\s*[^,]+,\s*[^,]+,\s*"([^"]+)"/g)) used.set(match[1], file);
    for (const match of text.matchAll(/\bcorpusCounted\(\s*[^,]+,\s*"([^"]+)"/g)) used.set(match[1], file);
  }
  for (const [key, file] of used) {
    if (!families.has(key)) problems.push(`NOT A COUNTED MESSAGE: ${file} counts "${key}", which has no ${key}.one/.other family in the corpus.`);
  }
  for (const family of families) {
    for (const [locale, corpus] of Object.entries(corpora)) {
      if (family in corpus) problems.push(`STRAY BASE: ${locale}.json "${family}" sits beside its counted family; a counted phrase is only its category members.`);
      for (const category of REQUIRED[locale] ?? ["other"]) {
        const value = corpus[`${family}.${category}`];
        if (typeof value !== "string" || !value.trim()) problems.push(`MISSING CATEGORY: ${locale}.json "${family}.${category}" (${locale} needs ${REQUIRED[locale].join("/")}).`);
        else if (!value.includes("{n}")) problems.push(`NO NUMBER: ${locale}.json "${family}.${category}" is a counted phrase without {n}.`);
      }
      for (const category of CATEGORIES) {
        const key = `${family}.${category}`;
        if (key in corpus && !(REQUIRED[locale] ?? []).includes(category)) problems.push(`EXTRA CATEGORY: ${locale}.json "${key}" is not a ${locale} plural category.`);
      }
    }
  }

  /* ---- 2. corpus values outside a family ---- */
  /* Uzbek never changes a noun after a number, so an Uzbek value alone does
     not make a key counted; its plural after a number is refused by
     check-locale-integrity. English and Russian decide whether a key counts. */
  for (const [locale, corpus] of Object.entries(corpora)) {
    if (locale === "uz" || locale === "uz-Cyrl") continue;
    for (const [key, value] of Object.entries(corpus)) {
      if (typeof value !== "string") continue;
      const family = /^(.+)\.(one|few|many|other)$/.exec(key);
      if (family && families.has(family[1])) continue;
      const hit = uncountedWord(value);
      if (hit) problems.push(`UNCOUNTED TEMPLATE: ${locale}.json "${key}" puts a number before a word ("${hit}") outside a counted message.`);
    }
  }

  /* ---- 3-5. the sources ---- */
  const QUOTED = /(["'`])((?:(?!\1)[^\\\n]|\\.)*)\1/g;
  const NUMBER_EXPR = String.raw`(?:[\w.]*\.length|[\w.]*(?:[cC]ount|[tT]otal|Number|Weeks|Days|Hours|Minutes|Size)\w*|n|count|total|days|weeks|hours|minutes|index \+ 1|\d+)`;
  const TEMPLATE_GLUE = new RegExp(String.raw`\$\{\s*(?:formatNumber\([^}]*\)|String\([^}]*\)|${NUMBER_EXPR})\s*\}[  ]+(?:\$\{\s*(?:t|ui)\(|\$\{\s*(?:c|copy|ui|labels?)\.|([\p{L}][\p{L}.\-ʻʼ']*))`, "gu");
  const CONCAT_GLUE = new RegExp(String.raw`\b${NUMBER_EXPR}\s*\+\s*["'\`] ["'\`]\s*\+\s*(?:t|ui)\(`, "g");
  const JSX_GLUE = new RegExp(String.raw`\{\s*${NUMBER_EXPR}\s*\}(?:\s*<\/\w+>)?[ \t]+\{\s*((?:[A-Za-z_$][\w$]*\.)+[A-Za-z_$][\w$]*|(?:t|ui)\(\s*["'][^"']+["'][^}]*\))\s*\}`, "g");
  const RETIRED = /\b(?:pluralKey|countedLabel|countOf|unitOf|headCount)\b/;
  const HAND_PLURAL = /===\s*1\s*\?\s*(["'`])[^"'`]*\1\s*:\s*(["'`])[\p{L}]*\2/u;
  const english = corpora.en ?? {};
  for (const [file, source] of files) {
    if (file.endsWith("lib/i18n/counted.ts")) continue;
    const text = code(source);
    for (const match of text.matchAll(QUOTED)) {
      const body = match[2];
      const before = text.slice(Math.max(0, match.index - 40), match.index);
      const inCounted = /\b(?:one|few|many|other)\s*:\s*$/.test(before);
      if (match[1] !== "`" || !body.includes("${")) {
        const hit = uncountedWord(body);
        if (hit && !inCounted) problems.push(`UNCOUNTED TEMPLATE: ${file}:${lineOf(text, match.index)} "${hit}" puts a number before a word outside a counted message (write it as { one, …, other }).`);
      }
      if (match[1] === "`") {
        for (const glue of body.matchAll(TEMPLATE_GLUE)) {
          if (glue[1] && (INVARIANT.has(glue[1]) || INVARIANT.has(glue[1].replace(/[.]+$/, "")))) continue;
          problems.push(`GLUED TEMPLATE: ${file}:${lineOf(text, match.index)} \`${glue[0]}\` joins a number to words by hand; use countedText/counted.`);
        }
      }
    }
    for (const match of text.matchAll(CONCAT_GLUE)) problems.push(`GLUED CONCATENATION: ${file}:${lineOf(text, match.index)} "${match[0]}" joins a number to translated text by hand.`);
    /* A value placed before a corpus lookup whose English changes with a
       number (`${ex.sets} ${t("sets")}`): the value's name says nothing
       reliable, so the looked-up word decides. A value that is itself text
       (t(), a copy entry) is a sentence beside a sentence, not a count. */
    for (const match of text.matchAll(LOOKUP_GLUE)) {
      if (textValue(match[1]) || !countsWord(english, match[2])) continue;
      problems.push(`GLUED LOOKUP: ${file}:${lineOf(text, match.index)} "${match[0]}" puts a value before the word "${english[match[2]]}" by hand; write a counted message.`);
    }
    if (file.endsWith(".tsx")) {
      for (const match of text.matchAll(JSX_GLUE)) problems.push(`GLUED LABEL: ${file}:${lineOf(text, match.index)} renders "${match[0]}": a number beside a translated label. Render the counted message.`);
      for (const match of text.matchAll(JSX_LOOKUP_GLUE)) {
        if (textValue(match[1]) || !countsWord(english, match[2])) continue;
        problems.push(`GLUED LOOKUP: ${file}:${lineOf(text, match.index)} "${match[0]}" renders a value before the word "${english[match[2]]}"; render a counted message.`);
      }
    }
    const lines = text.split("\n");
    lines.forEach((line, index) => {
      if (RETIRED.test(line)) problems.push(`RETIRED HELPER: ${file}:${index + 1} uses ${line.match(RETIRED)[0]}; the one mechanism is lib/i18n/counted.ts.`);
      if (HAND_PLURAL.test(line)) problems.push(`HAND PLURAL: ${file}:${index + 1} chooses a plural by hand ("=== 1 ? …"); write a counted message.`);
    });
  }
  return problems;
}

const LOOKUP_GLUE = /\$\{\s*([^{}]+?)\s*\}[  ]+\$\{\s*(?:t|ui)\(\s*["'`]([^"'`]+)["'`]/g;
const JSX_LOOKUP_GLUE = /\{\s*([^{}<>]+?)\s*\}(?:\s*<\/\w+>)?[ \t]+\{\s*(?:t|ui)\(\s*["']([^"']+)["']/g;
function textValue(expr) {
  return /^(?:t|ui|fill|counted|countedText|formatDateTime|dayLabel)\(|^(?:copy|c|ui|labels?|words|text|name|title|label)\b/.test(expr.trim());
}
function countsWord(english, key) {
  const value = String(english[key] ?? "").trim();
  const first = value.split(/\s+/)[0] ?? "";
  return value !== "" && !INVARIANT.has(first) && !INVARIANT.has(value) && !/[{:]/.test(value);
}

function load() {
  const corpora = {};
  for (const file of readdirSync(localeDir).filter((f) => f.endsWith(".json"))) {
    corpora[file.replace(/\.json$/, "")] = JSON.parse(readFileSync(join(localeDir, file), "utf8"));
  }
  const files = walk(srcDir).map((file) => [relative(web, file).replace(/\\/g, "/"), readFileSync(file, "utf8")]);
  return { corpora, files };
}

function selfTest() {
  const ok = { en: {}, ru: {}, uz: {}, "uz-Cyrl": {} };
  const cases = [
    ["glued JSX label", { corpora: ok, files: [["a.tsx", "<b>{phases.length}</b> {c.tilePhases}"]] }],
    ["uncounted corpus template", { corpora: { ...ok, en: { setsN: "{n} sets" } }, files: [] }],
    ["uncounted TS string", { corpora: ok, files: [["a.ts", 'const c = { setsN: "{n} sets" };']] }],
    ["hand plural", { corpora: ok, files: [["a.ts", 'const f = (n) => `${n} week${n === 1 ? "" : "s"}`;']] }],
    ["glued template", { corpora: ok, files: [["a.ts", "const f = (n) => `${n} weeks`;"]] }],
    ["glued concatenation", { corpora: ok, files: [["a.ts", 'const s = count + " " + t("x");']] }],
    ["retired helper", { corpora: ok, files: [["a.ts", "pluralKey(lang, n, k)"]] }],
    ["value glued before a counted lookup", { corpora: { ...ok, en: { sets: "sets" } }, files: [["a.ts", 'const s = `${ex.sets} ${t("sets", "sets")}`;']] }],
    ["family missing ru few", { corpora: { en: { "x.one": "{n} x", "x.other": "{n} xs" }, ru: { "x.one": "{n} x", "x.many": "{n} x", "x.other": "{n} x" }, uz: { "x.one": "{n} x", "x.other": "{n} x" }, "uz-Cyrl": { "x.one": "{n} x", "x.other": "{n} x" } }, files: [] }],
  ];
  let failed = 0;
  for (const [name, input] of cases) {
    const found = checkCounts(input).length;
    console.log(`${found ? "PASS" : "FAIL"}  self-test refuses: ${name}`);
    if (!found) failed += 1;
  }
  const clean = checkCounts({ corpora: ok, files: [["a.ts", 'const c = { setsN: { one: "{n} set", other: "{n} sets" }, of: "{count} of {total}" };']] });
  console.log(`${clean.length ? "FAIL" : "PASS"}  self-test accepts a counted message and "{count} of {total}"`);
  if (clean.length || failed) process.exit(1);
}

if (process.argv.includes("--self-test")) selfTest();
else if (process.argv[1] && fileURLToPath(import.meta.url) === process.argv[1]) {
  const problems = checkCounts(load());
  if (problems.length) {
    console.error(`Count agreement failed (${problems.length}):\n`);
    for (const problem of problems) console.error("  - " + problem);
    process.exit(1);
  }
  console.log("✓ count agreement: every number is joined to its words by the one counted-message mechanism");
}
