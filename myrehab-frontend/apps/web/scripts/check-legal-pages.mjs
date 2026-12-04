/**
 * The three Play Store legal pages must be publishable, in all three languages.
 *
 * WHY A GATE AT ALL
 *
 * public/legal/ is the one part of this application that no other gate sees.
 * check-source-text-integrity.mjs walks src, e2e, scripts and .github and only
 * looks at code extensions; check-retired-brand.mjs walks src. Nothing reads
 * .html under public/. So these three files -- the ones Google reads, and the
 * only pages on uzcure.com that make legal promises -- shipped unchecked.
 *
 * They are also the only pages here that a non-engineer will edit. The failure
 * mode is not a broken build, it is a page that renders perfectly while saying
 * "[FILL IN: registered address]" to a Play Store reviewer.
 *
 * WHAT IS CHECKED
 *
 *   - every page and the stylesheet/script it references exist
 *   - no unfilled placeholder in any of the three languages
 *   - the same number of placeholders in each language, so a fact stated in one
 *     language is not silently missing from another
 *   - `.fill`, the amber "not filled in yet" highlight, wraps only a real
 *     placeholder
 *   - all three language sections are present on every page
 *   - the retired brand name has not come back
 *   - no inline <style>/<script> or style=/on*= attribute
 *
 * The inline rule looks redundant today: static-export.config.json still allows
 * 'unsafe-inline' for script-src and style-src, so an inline block would work
 * on uzcure.com right now. It is checked because dropping that allowance is a
 * change someone will eventually make to the CSP alone, and these pages are the
 * ones that would silently go unstyled with a dead language switcher -- no
 * error anywhere, on the pages a Play Store reviewer opens.
 */
import { readFileSync, existsSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

const legalDir = join(dirname(fileURLToPath(import.meta.url)), "..", "public", "legal");
const PAGES = ["privacy-policy", "terms", "account-deletion"];

// One marker per language. English alone would have passed a page whose Uzbek
// and Russian sections were still entirely unfilled.
const PLACEHOLDER = /\[(FILL IN|TO&#39;LDIRING|TO'LDIRING|ЗАПОЛНИТЬ):[^\]]*\]/g;
const FILL_SPAN = /<span class="fill">([\s\S]*?)<\/span>/g;
const RETIRED_BRAND = /NewMyRehab|MyRehab|MYREHAB|myrehab|My Rehab/;
const INLINE = [
  [/<style[\s>]/i, "inline <style> block"],
  [/<script(?![^>]*\ssrc=)[\s>]/i, "inline <script> block"],
  [/\sstyle="/i, "inline style= attribute"],
  [/\son[a-z]+="/i, "inline event handler attribute"],
];

const failures = [];
const missingValues = new Set();

for (const page of PAGES) {
  const htmlPath = join(legalDir, `${page}.html`);
  if (!existsSync(htmlPath)) {
    failures.push(`public/legal/${page}.html is missing.`);
    continue;
  }
  const html = readFileSync(htmlPath, "utf8");

  for (const asset of [`${page}.css`, `${page}.js`]) {
    if (!existsSync(join(legalDir, asset))) {
      failures.push(`public/legal/${asset} is referenced by ${page}.html but does not exist.`);
    }
  }

  for (const lang of ["uz", "ru", "en"]) {
    if (!html.includes(`id="${lang}"`)) {
      failures.push(`${page}.html has no "${lang}" language section.`);
    }
  }

  const placeholders = html.match(PLACEHOLDER) ?? [];
  if (placeholders.length) {
    failures.push(`${page}.html still shows ${placeholders.length} unfilled placeholder(s) to the reader.`);
    for (const marker of placeholders) missingValues.add(marker);
  }

  // Uzbek section 7 of the privacy policy was a placeholder while Russian and
  // English already named the data centre, so the same document made a
  // different promise depending on which tab you opened.
  const perLanguage = [/\[TO&#39;LDIRING:/g, /\[ЗАПОЛНИТЬ:/g, /\[FILL IN:/g]
    .map((pattern) => (html.match(pattern) ?? []).length);
  if (new Set(perLanguage).size > 1) {
    failures.push(
      `${page}.html has an unequal number of placeholders per language ` +
      `(uz ${perLanguage[0]}, ru ${perLanguage[1]}, en ${perLanguage[2]}); ` +
      `the three versions do not say the same thing.`,
    );
  }

  // Every contact address on all three pages was left inside this span, so the
  // live pages rendered their own support address in the amber "unfinished"
  // highlight. Filling a value and removing its highlight is one operation.
  for (const match of html.matchAll(FILL_SPAN)) {
    if (!PLACEHOLDER.test(match[1])) {
      failures.push(
        `${page}.html highlights already-filled text as a placeholder: ` +
        `"${match[1].replace(/\s+/g, " ").trim().slice(0, 60)}". Unwrap the <span class="fill">.`,
      );
    }
    PLACEHOLDER.lastIndex = 0;
  }

  if (RETIRED_BRAND.test(html)) {
    failures.push(`${page}.html carries the retired brand name.`);
  }

  for (const [pattern, label] of INLINE) {
    if (pattern.test(html)) {
      failures.push(`${page}.html contains an ${label}; move it to ${page}.css / ${page}.js.`);
    }
  }
}

if (failures.length) {
  console.error("Legal page integrity failed:");
  for (const failure of failures) console.error(`- ${failure}`);
  if (missingValues.size) {
    console.error("\nThe business facts still needed, verbatim from the pages:");
    for (const marker of [...missingValues].sort()) console.error(`  ${marker}`);
  }
  process.exit(1);
}

console.log("Legal page integrity passed.");
