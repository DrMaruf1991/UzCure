/**
 * THE STYLESHEETS PARSE.
 *
 * WHY THIS EXISTS
 *
 * On 2026-09-08 a block was spliced out of rehab-generation.css by index and
 * left one orphaned `}` at the end of the file. Every one of the 29 static
 * gates passed. The failure surfaced three minutes later inside `next build`,
 * as `tailwindcss: src/app/globals.css Missing opening { (1:1)` — pointing at
 * the first line of a DIFFERENT file, because Tailwind reports the entry of the
 * import tree rather than the file that is actually unbalanced. The deploy
 * stopped safely, which is what it is for, but a brace count is fifty
 * milliseconds and naming the right file is worth more than that.
 *
 * WHAT IS CHECKED, per stylesheet:
 *   - braces balance, and never close below zero
 *   - parentheses balance
 *   - no unterminated block comment
 *   - no unterminated string
 *
 * Strings and comments are skipped when counting, so a `content: "}"` and a
 * commented-out block cannot make a sound file fail.
 *
 *   node scripts/check-css-syntax.mjs
 */
import { readFileSync, readdirSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { dirname, join } from "node:path";

const root = join(dirname(fileURLToPath(import.meta.url)), "..", "src", "app");
const files = readdirSync(root).filter((name) => name.endsWith(".css"));
const failures = [];

for (const name of files) {
  const text = readFileSync(join(root, name), "utf8");
  let depth = 0;
  let parens = 0;
  let line = 1;
  let comment = null;
  let quote = null;
  let deepest = 0;
  let firstNegative = 0;

  for (let i = 0; i < text.length; i += 1) {
    const ch = text[i];
    if (ch === "\n") line += 1;

    if (comment !== null) {
      if (ch === "*" && text[i + 1] === "/") {
        comment = null;
        i += 1;
      }
      continue;
    }
    if (quote !== null) {
      if (ch === "\\") i += 1;
      else if (ch === quote) quote = null;
      else if (ch === "\n") {
        failures.push(`${name}:${line}  unterminated string`);
        quote = null;
      }
      continue;
    }
    if (ch === "/" && text[i + 1] === "*") {
      comment = line;
      i += 1;
      continue;
    }
    if (ch === '"' || ch === "'") {
      quote = ch;
      continue;
    }
    if (ch === "{") depth += 1;
    else if (ch === "}") {
      depth -= 1;
      if (depth < 0 && !firstNegative) firstNegative = line;
    } else if (ch === "(") parens += 1;
    else if (ch === ")") parens -= 1;
    if (depth > deepest) deepest = depth;
  }

  if (comment !== null) failures.push(`${name}:${comment}  block comment is never closed`);
  if (firstNegative) failures.push(`${name}:${firstNegative}  a '}' closes a block that was never opened`);
  if (depth > 0) failures.push(`${name}  ${depth} block(s) left open at end of file`);
  if (parens !== 0) failures.push(`${name}  parentheses unbalanced by ${parens}`);
  console.log(`  ${failures.length ? "    " : "ok  "}${name.padEnd(30)} depth ${deepest}`);
}

if (failures.length) {
  console.error("\nStylesheets that do not parse:");
  for (const failure of failures) console.error(`  ${failure}`);
  process.exit(1);
}
console.log(`\n${files.length} stylesheets parse.`);
