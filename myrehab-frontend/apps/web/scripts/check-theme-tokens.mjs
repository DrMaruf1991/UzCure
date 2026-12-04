/**
 * Every `--uz-*` custom property a stylesheet reads must be one a stylesheet
 * defines.
 *
 * CSS answers an undefined custom property by dropping the whole declaration,
 * silently. `hsl(var(--uz-border))` is not an error, a warning, or a wrong
 * colour — the border simply does not exist, and the rule around it still
 * looks correct in the file. Three tokens were being read this way:
 * `--uz-border` (3 sites), `--uz-surface` (2 sites) and `--uz-sunk`, all near
 * misses for `--uz-border-c`, `--uz-surface-1` and `--uz-surface-3`. The plan
 * lifecycle rail had been rendering with no border and no background, and
 * reading the rule was never going to reveal it.
 *
 * A name that is one character away from a real token is exactly the mistake
 * review does not catch, so it is asserted instead.
 *
 * Usage: node scripts/check-theme-tokens.mjs
 */
import { readFileSync, readdirSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { dirname, join, relative } from "node:path";

const here = dirname(fileURLToPath(import.meta.url));
const web = join(here, "..");
const appDir = join(web, "src", "app");

const sheets = readdirSync(appDir)
  .filter((name) => name.endsWith(".css"))
  .map((name) => join(appDir, name));

if (sheets.length === 0) {
  console.error("check-theme-tokens: no stylesheets found; this gate would pass on nothing.");
  process.exit(1);
}

const defined = new Set();
for (const sheet of sheets) {
  const text = readFileSync(sheet, "utf8");
  for (const match of text.matchAll(/(--uz-[a-z0-9-]+)\s*:/g)) defined.add(match[1]);
}

const problems = [];
let readCount = 0;

for (const sheet of sheets) {
  const rel = relative(web, sheet);
  const lines = readFileSync(sheet, "utf8").split(/\r?\n/);
  lines.forEach((line, index) => {
    for (const match of line.matchAll(/var\(\s*(--uz-[a-z0-9-]+)\s*(,|\))/g)) {
      const token = match[1];
      const hasFallback = match[2] === ",";
      readCount += 1;
      if (defined.has(token)) continue;
      /* A fallback keeps the declaration alive, so it is not a broken border —
         but the name still refers to nothing, and the next reader will copy it. */
      problems.push(
        `${hasFallback ? "PHANTOM" : "UNDEFINED"}: ${rel}:${index + 1} reads ${token}, which no stylesheet defines.` +
          (hasFallback ? " It survives on its fallback; name the real token instead." : ""),
      );
    }
  });
}

if (problems.length) {
  console.error("Theme token check failed:\n");
  for (const problem of problems) console.error("  - " + problem);
  console.error(
    `\n${defined.size} tokens are defined. An undefined custom property makes CSS drop the whole declaration without an error.`,
  );
  process.exit(1);
}

console.log(
  `✓ theme tokens: ${readCount} reads across ${sheets.length} stylesheets all resolve to one of ${defined.size} definitions`,
);
