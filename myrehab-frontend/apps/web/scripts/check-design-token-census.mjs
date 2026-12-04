/**
 * Design-token hard-coding census (FINAL ledger DS-008; original ledger
 * "Design-token hardcoding audit" and "Z-index, overlays and scroll-lock").
 *
 * Counts, per source file, the values a governed token should carry:
 *   z-index        raw numeric `z-index:` in CSS, and `z-<n>` / `z-[<n>]` utilities in TSX
 *   hex            `#rgb[a]` / `#rrggbb[aa]` colour literals
 *   colorFn        `rgb(…)` / `hsl(…)` literals with numeric arguments (not `hsl(var(--…))`)
 *   twArbColor     Tailwind arbitrary colours `bg-[#…]`, `text-[rgb(…)]`, …
 *
 * The existing counts are frozen in design-token-census-baseline.json. A file
 * whose count RISES fails; a file whose count falls asks for the baseline to be
 * lowered so the improvement is locked in. This does not claim the remaining
 * literals are wrong — many live in the legacy public palette — only that no new
 * one-off value enters without a deliberate baseline change in review.
 *
 * Usage: node scripts/check-design-token-census.mjs [--write-baseline]
 */
import { readFileSync, readdirSync, statSync, writeFileSync } from "node:fs";
import { dirname, join, relative } from "node:path";
import { fileURLToPath } from "node:url";

const root = join(dirname(fileURLToPath(import.meta.url)), "..");
const baselinePath = join(root, "scripts", "design-token-census-baseline.json");

const PATTERNS = {
  css: {
    zIndex: /z-index:\s*-?\d+/g,
    hex: /#[0-9a-fA-F]{3,8}\b/g,
    colorFn: /\b(?:rgba?|hsla?)\(\s*-?\d/g,
  },
  tsx: {
    zIndex: /(?<![\w-])z-(?:\d+|\[\d+\])(?![\w-])/g,
    hex: /(?<![&\w])#[0-9a-fA-F]{3,8}\b/g,
    colorFn: /\b(?:rgba?|hsla?)\(\s*-?\d/g,
    twArbColor: /\b(?:bg|text|border|fill|stroke|ring|outline|shadow)-\[(?:#|rgb|hsl\(\s*\d)/g,
  },
};

function walk(dir) {
  return readdirSync(dir).flatMap((name) => {
    const path = join(dir, name);
    return statSync(path).isDirectory() ? walk(path) : [path];
  });
}

const census = {};
for (const file of walk(join(root, "src"))) {
  const kind = file.endsWith(".css") ? "css" : /\.(tsx?|mjs)$/.test(file) ? "tsx" : null;
  if (!kind) continue;
  const rel = relative(root, file).replaceAll("\\", "/");
  if (rel === "src/lib/i18n/chrome.ts" || rel.startsWith("src/locales/")) continue;
  const text = readFileSync(file, "utf8");
  const counts = {};
  for (const [name, pattern] of Object.entries(PATTERNS[kind])) {
    const n = text.match(pattern)?.length ?? 0;
    if (n) counts[name] = n;
  }
  if (Object.keys(counts).length) census[rel] = counts;
}

if (process.argv.includes("--write-baseline")) {
  const sorted = Object.fromEntries(Object.keys(census).sort().map((file) => [file, census[file]]));
  writeFileSync(baselinePath, `${JSON.stringify(sorted, null, 2)}\n`);
  console.log(`Baseline written: ${Object.keys(census).length} files.`);
  process.exit(0);
}

const baseline = JSON.parse(readFileSync(baselinePath, "utf8"));
const rises = [];
const falls = [];
for (const file of new Set([...Object.keys(census), ...Object.keys(baseline)])) {
  for (const name of new Set([...Object.keys(census[file] ?? {}), ...Object.keys(baseline[file] ?? {})])) {
    const now = census[file]?.[name] ?? 0;
    const was = baseline[file]?.[name] ?? 0;
    if (now > was) rises.push(`${file}: ${name} ${was} -> ${now}`);
    if (now < was) falls.push(`${file}: ${name} ${was} -> ${now}`);
  }
}
const total = (obj) => Object.values(obj).reduce((sum, c) => sum + Object.values(c).reduce((a, b) => a + b, 0), 0);
if (rises.length) {
  console.error(`New hard-coded design values (use a token from uzcure-theme.css, or justify and raise the baseline in review):\n  ${rises.join("\n  ")}`);
  process.exit(1);
}
if (falls.length) {
  console.error(`Hard-coded values were removed — lower the baseline to lock it in (node scripts/check-design-token-census.mjs --write-baseline):\n  ${falls.join("\n  ")}`);
  process.exit(1);
}
console.log(`Design-token census holds: ${total(census)} governed-value literals across ${Object.keys(census).length} files, none added.`);
