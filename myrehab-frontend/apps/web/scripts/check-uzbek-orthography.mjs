/**
 * Uzbek Latin spells oʻ and gʻ with U+02BB (modifier letter turned comma), and
 * the tutuq belgisi with U+02BC (modifier letter apostrophe). Neither is a
 * quotation mark.
 *
 * The corpus had drifted to U+2018 in 590 places and U+2019 in 83 against 1041
 * correct ones, so the same word was spelled two ways on one screen — "Klinik
 * koʻrib chiqish" in the plan rail beside "Ko‘rib chiqish navbatiga qaytish"
 * in the link under it. A reader sees a typo; a search for the word finds one
 * of the two.
 *
 * The wrong characters are visually near-identical to the right ones, which is
 * exactly why this is asserted rather than reviewed.
 *
 * The corpus was only half of it. Uzbek copy also lives inline in components
 * and copy modules, where this check never looked. Both are scanned now.
 *
 * Usage: node scripts/check-uzbek-orthography.mjs
 */
import { readFileSync, readdirSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { dirname, join } from "node:path";

const here = dirname(fileURLToPath(import.meta.url));
const corpus = join(here, "..", "src", "locales", "uz.json");

const LEFT_QUOTE = String.fromCharCode(0x2018);
const RIGHT_QUOTE = String.fromCharCode(0x2019);
const TURNED_COMMA = String.fromCharCode(0x02bb);
const MODIFIER = String.fromCharCode(0x02bc);

const data = JSON.parse(readFileSync(corpus, "utf8"));
const problems = [];

/* A quotation mark sitting between two letters, or straight after o or g, is
   standing in for a letter. Anywhere else it is genuinely punctuation and is
   left alone. */
const letterPosition = new RegExp(
  `(?:[oOgG][${LEFT_QUOTE}${RIGHT_QUOTE}])|(?:[A-Za-z][${LEFT_QUOTE}${RIGHT_QUOTE}][A-Za-z])`,
);

for (const [key, value] of Object.entries(data)) {
  if (typeof value !== "string") continue;
  if (!letterPosition.test(value)) continue;
  problems.push(
    `${key}: "${value.slice(0, 70)}" uses a quotation mark where Uzbek needs ` +
      `${TURNED_COMMA} (U+02BB, as in oʻ/gʻ) or ${MODIFIER} (U+02BC, the tutuq belgisi).`,
  );
}

/* A case suffix belongs to the word it inflects, a quoted name included:
   «Bemor 360»da, «Бемор 360»ни. Written apart («Bemor 360» da) it reads as a
   stray particle (re-review of the P3 final fix). Both scripts. */
const DETACHED_SUFFIX = /»\s+(?:da|dan|ga|ni|ning|dagi|gacha|да|дан|га|ни|нинг|даги|гача)(?![\p{L}ʻʼ])/u;
for (const tag of ["uz", "uz-Cyrl"]) {
  const bundle = tag === "uz" ? data : JSON.parse(readFileSync(join(here, "..", "src", "locales", `${tag}.json`), "utf8"));
  for (const [key, value] of Object.entries(bundle)) {
    if (typeof value === "string" && DETACHED_SUFFIX.test(value)) {
      problems.push(`${tag} ${key}: "${value.slice(0, 70)}" leaves a case suffix detached after a quoted name; attach it (»da, »ni).`);
    }
  }
}

/* Uzbek copy written straight into a component or a copy module is read by
   the same clinician as the corpus, so it is held to the same spelling. An
   English possessive ("the patient’s plan") is punctuation, not a letter, and
   is the one thing this must not touch. */
const ENGLISH_SUFFIX = new RegExp(RIGHT_QUOTE + "(?:s|t|re|ve|ll|d|m)(?![a-z])", "g");

function sourceFiles(dir, out = []) {
  for (const entry of readdirSync(dir, { withFileTypes: true })) {
    const full = join(dir, entry.name);
    if (entry.isDirectory()) sourceFiles(full, out);
    else if (/\.tsx?$/.test(entry.name)) out.push(full);
  }
  return out;
}

const srcRoot = join(here, "..", "src");
let scanned = 0;
for (const file of sourceFiles(srcRoot)) {
  scanned += 1;
  const lines = readFileSync(file, "utf8").split(/\r?\n/);
  lines.forEach((line, index) => {
    if (!letterPosition.test(line)) return;
    if (!letterPosition.test(line.replace(ENGLISH_SUFFIX, ""))) return;
    const shown = file.slice(srcRoot.length + 1).split(String.fromCharCode(92)).join("/");
    problems.push(
      `${shown}:${index + 1}: "${line.trim().slice(0, 70)}" uses a quotation mark ` +
        `where Uzbek needs ${TURNED_COMMA} (U+02BB, as in oʻ/gʻ) or ${MODIFIER} (U+02BC, the tutuq belgisi).`,
    );
  });
}

if (problems.length) {
  console.error(`Uzbek orthography failed — ${problems.length} entries:\n`);
  for (const problem of problems.slice(0, 25)) console.error("  - " + problem);
  if (problems.length > 25) console.error(`  … and ${problems.length - 25} more.`);
  process.exit(1);
}

const counts = {
  "U+02BB": data ? JSON.stringify(data).split(TURNED_COMMA).length - 1 : 0,
  "U+02BC": JSON.stringify(data).split(MODIFIER).length - 1,
};
console.log(
  `✓ uzbek orthography: ${Object.keys(data).length} corpus entries and ${scanned} source files, ` +
    `${counts["U+02BB"]} turned commas and ${counts["U+02BC"]} tutuq belgisi, no quotation marks standing in for letters`,
);
