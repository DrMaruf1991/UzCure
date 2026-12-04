/**
 * User-visible prose must come from a translation source, never from a literal.
 *
 * This product ships in four languages. A sentence written directly into JSX
 * renders identically to every reader, so the page silently stops being
 * translated. Live evidence from https://uzcure.com before this guard existed:
 *
 *   /dashboard/audit        rendered "KLINIK NAZORAT / Shifokor qarorlari
 *                           tarixi" to Russian and English readers, because
 *                           doctor-audit-gate.tsx used no i18n at all and its
 *                           literals happened to be Uzbek.
 *   /dashboard/inbox        rendered "Klinik xabarlar" while loading, and
 *                           "Your inbox stays protected." when signed out --
 *                           two languages hardcoded in one component.
 *
 * Both were invisible to every existing check: the suite asserted navigation
 * chrome, and chrome was translated. The page BODY was not.
 *
 * THE RULE
 * A JSX text node containing three or more words must be an expression, not a
 * literal. Both supported sources satisfy that:
 *
 *     <h2>{t('auditLoadingTitle', 'Loading decision history.')}</h2>   corpus
 *     <h2>{copy.signedOutTitle}</h2>                                   local table
 *     <h2>Loading decision history.</h2>                               REJECTED
 *
 * Deliberately narrow, so it stays a signal rather than noise:
 *   - two words or fewer are allowed (labels, headings like "Audit log")
 *   - anything inside {} is an expression and is never inspected
 *   - aria-label / alt / title attributes are out of scope; they are checked by
 *     the accessibility suite
 *   - e2e specs and test files are out of scope; their literals are assertions
 */
import { readFileSync, readdirSync, writeFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { dirname, join, relative } from "node:path";

const here = dirname(fileURLToPath(import.meta.url));
const srcDir = join(here, "..", "src");

/** JSX text between tags: `>Some words here<`.
 *
 * The `>` must not be the tail of an arrow. A callback type written
 * `(url: string) => void | Promise<void>` puts a `>` and a `<` around the words
 * " void | Promise", which reads as a text node and was reported as untranslated
 * copy in a file that has none. Excluding `=>` and `->` costs nothing: neither
 * can close a JSX tag. */
const TEXT_NODE = /(?<![=\->])>([^<>{}]+)</g;
/** Three or more words of prose. */
const PROSE = /^[A-Za-zÀ-ÿА-Яа-яЎўҚқҒғҲҳЁё][^<>{}]*?(?:\s+\S+){2,}$/;

// Literals that are not prose even though they contain spaces.
const ALLOWED = [
  /^[\s ]*$/,
  /^[0-9\s.,:%/+-]+$/,
  /^[|·—–-]+$/,
];

function walk(dir, out = []) {
  for (const entry of readdirSync(dir, { withFileTypes: true })) {
    if (entry.name === "node_modules" || entry.name.startsWith(".")) continue;
    const full = join(dir, entry.name);
    if (entry.isDirectory()) walk(full, out);
    else if (entry.name.endsWith(".tsx")) out.push(full);
  }
  return out;
}

/**
 * User-visible text also arrives through PROPS, not only between tags.
 *
 * The double Chrome pass against the deployed build found copy this file had
 * declared clean:
 *
 *   /dashboard/patient-progress   "Exercises done", "Adherence", "Pain trend",
 *                                 "Compared with the previous week"
 *
 * All four were literals on `label=`, `title=` and `description=` props of
 * MetricTile and PanelHeader, so they never appeared between tags and the
 * TEXT_NODE scan above could not see them. They rendered identically in uz, ru
 * and uz-Cyrl on a patient's own progress page.
 *
 * Scoped to the props of this design system that actually paint text. Two
 * exclusions, both established by checking the deployed site rather than by
 * reading the code:
 *
 *   aria-label   The accessibility suite owns it, as documented above. The
 *                first version of this rule used \b before the prop name, which
 *                matches INSIDE "aria-label" and flagged four accessibility
 *                labels in patient-chart-gate. `(?<![-\w])` fixes that.
 *
 *   src/app/**   Route pages pass `title` / `eyebrow` to WorkspaceShell as
 *                server-side defaults. app-shell.tsx:141 resolves
 *                `titleByLanguage?.[lang] ?? routeTitle ?? title`, where
 *                routeTitle is `t(activeRoute.i18nKey, ...)` from the navigation
 *                manifest -- so the plain prop is a last resort that a reader
 *                almost never sees. Verified on production: of ten routes whose
 *                pages pass only the plain prop, eight render a translated H1
 *                (Audit/Аудит, Documents/Документы, Users/Пользователи). The two
 *                that do not are MyHub and MDT, which are protected product
 *                names required to stay English in every language.
 *
 * LIMIT, STATED PLAINLY: this reuses the PROSE test above, which needs three or
 * more words. So it catches "Loading your progress" and "No progress recorded
 * yet." but NOT the short labels that started this -- "Adherence", "Pain trend",
 * "Exercises done" are one and two words and stay invisible to it. Those were
 * found by the live Chrome pass and fixed by hand.
 *
 * Lowering the bar to one word is not the answer: it would flag every icon name,
 * variant and enum string in the codebase and bury the signal. The honest
 * position is that static scanning covers long copy and the live language pass
 * covers short labels, and neither replaces the other.
 */
const PROP_TEXT =
  /(?<![-\w])(?:label|title|description|placeholder|heading|caption)=["']([^"']+)["']/g;
const BLOCK_COMMENT = /\/\*[\s\S]*?\*\//g;
const LINE_COMMENT = /(^|[^:])\/\/[^\n]*/gm;
const NON_NEWLINE = /[^\n]/g;
// Scanning whole files means a `>` from an arrow function or a comparison can
// pair with a `<` many lines later, capturing CODE between them. Those are not
// copy and must not be reported: without this, the scan surfaced fragments like
//   "response.status === 403)) return active && setState('forbidden')"
// alongside genuine sentences, and noise that large buries the signal the guard
// exists to give.

// Scanning whole files means a `>` from an arrow function or a comparison can
// pair with a `<` many lines later, capturing CODE between them. Those are not
// copy and must not be reported: without this filter the scan surfaced
// fragments such as "response.status === 403)) return active && setState(...)"
// alongside genuine sentences, and noise that large buries the signal this
// guard exists to give.
const CODE_LIKE = /[;{}]|=>|===|!==|&&|\|\||\?|\($|\)\s*$|\breturn\b|\bconst\b|\blet\b|\bfunction\b|\.\w+\(/;
const WHITESPACE = /\s+/g;
const ROUTE_PAGE = /(^|\/)src\/app\//;

const failures = [];

for (const file of walk(srcDir)) {
  const raw = readFileSync(file, "utf8");
  const rel = relative(join(here, ".."), file).replace(/\\/g, "/");

  // Comments are stripped BEFORE scanning. The detector is a raw regex over
  // source text, so a doc comment that merely QUOTES markup - explaining a
  // defect, say - was read as JSX and reported as hardcoded copy. Each
  // comment is blanked to spaces of the same length, so every later offset
  // survives and reported line numbers stay true.
  const source = raw
    .replace(BLOCK_COMMENT, (m) => m.replace(NON_NEWLINE, ' '))
    .replace(LINE_COMMENT, (m, lead) => lead + ' '.repeat(m.length - lead.length));

  const lineAt = (index) => source.slice(0, index).split('\n').length;

  // Scanned over the WHOLE FILE, not line by line.
  //
  // The detector used to run per line, so a JSX text node Prettier had
  // wrapped across several lines had no '>' before it and no '<' after it on
  // any single line, and never matched. That is how "Skip to content" - the
  // first focusable element on every workspace route - stayed English in all
  // four languages while this guard reported a pass.
  //
  // The captured text is whitespace-normalised, so wrapped copy is judged as
  // the one sentence a reader sees, not the fragments Prettier produced.
  for (const match of source.matchAll(TEXT_NODE)) {
    const text = match[1].replace(WHITESPACE, ' ').trim();
    if (!text) continue;
    if (ALLOWED.some((re) => re.test(text))) continue;
    if (!PROSE.test(text)) continue;
    if (CODE_LIKE.test(text)) continue;
    failures.push({ file: rel, line: lineAt(match.index), text: text.slice(0, 80) });
  }
  if (ROUTE_PAGE.test(rel)) continue;
  for (const match of source.matchAll(PROP_TEXT)) {
    const text = match[1].replace(WHITESPACE, ' ').trim();
    if (!text) continue;
    if (ALLOWED.some((re) => re.test(text))) continue;
    if (!PROSE.test(text)) continue;
    if (CODE_LIKE.test(text)) continue;
    failures.push({ file: rel, line: lineAt(match.index), text: text.slice(0, 80) });
  }
}

// ------------------------------------------- copy made from code (2026-10-11) --
// The owner's translation audit (staging-probes/TRANSLATION, staging afa8373c) found
// English on the Russian and Uzbek plan screens that no rule above could see,
// because it was never a literal: a component turned a SERVER CODE into words,
//   plan-safety-review.tsx   readable(rule_id): "current_orthostatic_dizziness"
//                            -> "current orthostatic dizziness" in ru, uz and uz-Cyrl;
// and the same `code.replace(/_/g, " ")` stood as the fallback label in eight more
// places (evidence fields, withheld-field places, progress steps, the patient-chart
// summary, MDT terms, MyHub fields, Patient 360 fields). A code this screen has no
// word for is named by a locale key (planFieldOther), never respelled as English.
//
// The same audit found a size written as `${n.toFixed(1)} MB`: an English unit and
// a decimal point in every language. A number with a unit goes through
// formatNumber() and a translated unit.
const CODE_TO_WORDS = /\.replace\(\s*\/\[?_[^/\n]{0,6}\/g\s*,\s*(["'`]) \1\s*\)/g;
const FIXED_WITH_UNIT = /toFixed\(\d\)\}?\s?(?:MB|KB|GB|TB|kg|cm|mm|km|min|sec|ms|ml|mg|kcal|bpm|МБ|КБ)(?![A-Za-zА-Яа-я])/g;
for (const file of walk(srcDir).concat(walkTs(srcDir))) {
  const rel = relative(join(here, ".."), file).replace(/\\/g, "/");
  if (/\.test\.|\/generated\//.test(rel)) continue;
  const raw = readFileSync(file, "utf8");
  const source = raw
    .replace(BLOCK_COMMENT, (m) => m.replace(NON_NEWLINE, " "))
    .replace(LINE_COMMENT, (m, lead) => lead + " ".repeat(m.length - lead.length));
  const lineAt = (index) => source.slice(0, index).split("\n").length;
  for (const match of source.matchAll(CODE_TO_WORDS)) {
    failures.push({ file: rel, line: lineAt(match.index), text: `a code respelled as words: ${match[0]}` });
  }
  for (const match of source.matchAll(FIXED_WITH_UNIT)) {
    failures.push({ file: rel, line: lineAt(match.index), text: `a number with a hard-coded unit: ${match[0]}` });
  }
}
function walkTs(dir, out = []) {
  for (const entry of readdirSync(dir, { withFileTypes: true })) {
    if (entry.name === "node_modules" || entry.name.startsWith(".")) continue;
    const full = join(dir, entry.name);
    if (entry.isDirectory()) walkTs(full, out);
    else if (entry.name.endsWith(".ts") && !entry.name.endsWith(".d.ts")) out.push(full);
  }
  return out;
}

// ---------------------------------------------------------------- ratchet --
// 287 literals already existed when this guard was written. Failing on all of
// them would either block every unrelated change or force one enormous
// translation commit reviewed by nobody. So the known set is frozen per file:
// a NEW file with hardcoded copy fails, and an INCREASE in any known file
// fails. The count can only go down, and the baseline is updated as files are
// cleaned. That prevents the class from growing while the existing debt is
// burned down deliberately.
const baselinePath = join(here, "hardcoded-copy-baseline.json");
let baseline = {};
try {
  baseline = JSON.parse(readFileSync(baselinePath, "utf8"));
} catch {
  baseline = {};
}

const counts = {};
for (const f of failures) counts[f.file] = (counts[f.file] || 0) + 1;

// THE RATCHET IS CLOSED (FE-8, 2026-10-05). The last 45 accepted literals were
// moved into the four locale files; the baseline is empty and stays empty. A
// literal that comes back fails here with its file and line, and re-opening the
// baseline (by hand or with --write-baseline) fails too.
if (Object.keys(baseline).length || process.argv.includes("--write-baseline")) {
  console.error("hardcoded-copy-baseline.json must stay {}: every user-visible literal is a locale key.");
  process.exit(1);
}
if (failures.length) {
  console.error(`Hardcoded user-visible copy (${failures.length}):`);
  for (const f of failures) console.error(`  - ${f.file}:${f.line}: ${f.text}`);
  console.error("");
  console.error("Wrap the text in t('key', 'English fallback') with the key in all four locale files.");
  process.exit(1);
}

// `--write-baseline` records the current state. Detection lives here and only
// here, so the baseline can never drift from the rule that produced it.
if (process.argv.includes("--write-baseline")) {
  const sorted = Object.fromEntries(Object.entries(counts).sort((a, b) => b[1] - a[1]));
  writeFileSync(baselinePath, `${JSON.stringify(sorted, null, 2)}
`);
  console.log(
    `Baseline written: ${Object.keys(sorted).length} files, ` +
      `${Object.values(sorted).reduce((a, b) => a + b, 0)} literals.`,
  );
  process.exit(0);
}

const regressions = [];
for (const [file, count] of Object.entries(counts)) {
  const allowed = baseline[file] ?? 0;
  if (count > allowed) {
    regressions.push(
      allowed === 0
        ? `${file}: ${count} hardcoded string(s) in a file that had none`
        : `${file}: ${count} hardcoded strings, baseline allows ${allowed}`,
    );
  }
}
const improved = Object.entries(baseline)
  .filter(([file, allowed]) => (counts[file] ?? 0) < allowed)
  .map(([file, allowed]) => `${file}: ${counts[file] ?? 0} (was ${allowed})`);

if (regressions.length) {
  console.error(`Hardcoded user-visible copy regressed (${regressions.length}):`);
  for (const r of regressions) console.error(`  - ${r}`);
  console.error("");
  console.error("Wrap the text in t('key', 'English fallback') or the component's copy table.");
  process.exit(1);
}

const total = failures.length;
const baselineTotal = Object.values(baseline).reduce((a, b) => a + b, 0);
if (improved.length) {
  console.log(`Hardcoded copy improved in ${improved.length} file(s):`);
  for (const i of improved.slice(0, 8)) console.log(`  ${i}`);
  console.log("Update scripts/hardcoded-copy-baseline.json to lock the improvement in.");
}
console.log(
  `Hardcoded copy check passed: ${total} known literals (baseline ${baselineTotal}), no regressions.`,
);
process.exit(0);
