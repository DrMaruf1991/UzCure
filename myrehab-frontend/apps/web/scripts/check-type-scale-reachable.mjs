/**
 * THE TYPOGRAPHY SCALE IS CONSUMED BY NAME, NOT BY HAND.
 *
 * The --type-* families are the one governed scale (mandate section 5). They
 * were defined but not exposed to Tailwind, so a component could only reach
 * them by hand-writing
 *
 *     text-[length:var(--type-label-size)] leading-[var(--type-label-line)] ...
 *
 * which is four chances to get a role wrong, or by giving up and using
 * text-xs / text-2xl -- which is how the MDT stat strip came to fork its own
 * scale, and what two executors independently reported as the gap that would
 * cause the next fork.
 *
 * With the @theme bindings in place, `text-label` applies size, line height,
 * weight and tracking together. This guard asserts three things:
 *   1. every --type-* family is bound, so a new role cannot be added to the
 *      scale and remain unreachable from JSX;
 *   2. every binding points at the token, never at a literal;
 *   3. no component hand-writes an arbitrary --type-* reference any more.
 *
 *   node scripts/check-type-scale-reachable.mjs
 */
import { readFileSync, readdirSync, statSync } from "node:fs";
import { join } from "node:path";

const THEME = "src/app/uzcure-theme.css";
const css = readFileSync(THEME, "utf8");

const families = [...new Set([...css.matchAll(/--type-([a-z-]+?)-(?:size|line|weight|tracking)\s*:/g)].map((m) => m[1]))].sort();
const problems = [];

const PARTS = [
  ["", "size", "font-size"],
  ["--line-height", "line", "line height"],
  ["--font-weight", "weight", "font weight"],
  ["--letter-spacing", "tracking", "letter spacing"],
];

/* Exact declaration text rather than an assembled regex: the pattern is the
   thing being asserted, so it should be readable as itself. */
const normalised = css.replace(/\s+/g, " ");
for (const f of families) {
  for (const [suffix, part, human] of PARTS) {
    const decl = `--text-${f}${suffix}: var(--type-${f}-${part});`;
    if (!normalised.includes(decl)) {
      problems.push(`${THEME}: ${human} of the "${f}" role is not reachable — expected \`${decl}\` inside @theme`);
    }
  }
}

const walk = (dir, out = []) => {
  for (const name of readdirSync(dir)) {
    const p = join(dir, name);
    if (statSync(p).isDirectory()) walk(p, out);
    else if (/\.tsx?$/.test(name)) out.push(p);
  }
  return out;
};

for (const file of walk("src")) {
  const src = readFileSync(file, "utf8");
  for (const m of src.matchAll(/(?:text|leading|font|tracking)-\[[^\]]*var\(--type-[a-z-]+\)[^\]]*\]/g)) {
    problems.push(`${file}: hand-written "${m[0]}" — use the named utility (text-<role>) so the whole role travels together`);
  }
}

if (problems.length) {
  console.error("Typography scale is not reachable by name:\n" + problems.map((p) => `  ${p}`).join("\n"));
  process.exit(1);
}
console.log(`Typography scale holds: ${families.length} roles, each reachable as text-<role> with line height, weight and tracking.`);
