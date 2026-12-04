/**
 * A field the backend declares as a LIST must not be read with a string reader.
 *
 * WHY THIS EXISTS
 *
 * `check-plan-payload-coverage.mjs` asks whether a field is MENTIONED by a
 * component. `reassessment` was mentioned, so it counted as rendered, and it
 * had never once appeared on a doctor's screen:
 *
 *     entities.py       reassessment: list[str]
 *     plan-workspace    const reassessment = text(result.reassessment);
 *                       {reassessment ? (...) : null}
 *
 * `text()` returns "" for anything that is not a string or a number, so the
 * section was gated on an empty string and rendered null on every plan ever
 * generated. All four production runs of 2026-09-07 carry entries there --
 * 3, 3, 3 and 2 of them (jobs 57cdcb5a, 3c3e531f, 52b5ebf4, 0427a809): when to
 * re-measure knee range, which functional tests to repeat, when to bring the
 * review forward. A doctor saw none of it, in any of the four languages, and
 * every gate was green.
 *
 * That is a whole class, not one mistake: the declared type and the reader are
 * written in different repositories, and nothing compared them. This compares
 * them. It reads the backend's own `GeneratedPlan` entity for the declared
 * type and the plan surfaces for the reader, so neither side can drift.
 *
 * SCOPE. Only the unambiguous direction is asserted -- `list[...]` read by
 * `text(...)`. A string read by `list(...)` is caught by the same rule in
 * reverse and is reported too. Anything cleverer would produce false failures,
 * and a guard people learn to ignore is worse than no guard.
 *
 *   node scripts/check-plan-field-readers.mjs
 */
import { readFileSync, existsSync, readdirSync } from "node:fs";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";

const here = dirname(fileURLToPath(import.meta.url));
const webRoot = resolve(here, "..");
const repoRoot = resolve(webRoot, "..", "..", "..");
/* MYREHAB_BACKEND_DIR points at a backend checkout that is not the sibling,
   as the other two plan-contract gates read it. */
const entitiesPath = join(
  process.env.MYREHAB_BACKEND_DIR ?? join(repoRoot, "rehab-generation-engine-v2"), "app", "features", "plan_generation", "domain", "entities.py",
);

if (!existsSync(entitiesPath)) {
  console.log("plan field readers: backend entities.py not present, nothing to compare");
  process.exit(0);
}

/* ---- the declared type of every GeneratedPlan field ---- */
const src = readFileSync(entitiesPath, "utf8");
const start = src.indexOf("class GeneratedPlan");
if (start < 0) {
  console.log("plan field readers: GeneratedPlan not found, nothing to compare");
  process.exit(0);
}
/* TO THE END OF THE CLASS, NOT TO AN ARBITRARY 6000 CHARACTERS. GeneratedPlan's
   body is 11,347 characters, so a fixed slice silently stopped reading the
   contract two thirds of the way through and every field after that point was
   unchecked by construction. The class ends where the next top-level one
   begins. */
const nextClass = src.slice(start + 10).search(/\nclass /);
const body = src.slice(start, nextClass < 0 ? undefined : start + 10 + nextClass);
const declared = new Map();
/* SPLIT ON \r?\n, NOT \n. entities.py is CRLF on this checkout, so splitting on
   "\n" leaves a trailing \r on every line -- and JS `.` does not match \r, so
   `(.+?)(?:\s*=\s*|$)` could only ever match a field that had "= Field(...)"
   in the middle of the line. Every BARE declaration silently fell out:
   plan_metadata, diet_plan and actions among them, and the gate reported
   "16 fields" as though that were all of them. */
for (const line of body.split(/\r?\n/)) {
  const m = line.match(/^\s{4}([a-z_][a-z0-9_]*)\s*:\s*(.+?)(?:\s*=\s*|$)/);
  if (m) declared.set(m[1], m[2].trim());
}

const isList = (type) => /^list\[/.test(type) || /^(?:list|List)\b/.test(type);
const isScalar = (type) => /^(?:str|int|float|bool)\b/.test(type) && !type.includes("[");

/* ---- how the plan surfaces read them ---- */
const files = [];
(function walk(dir) {
  for (const entry of readdirSync(dir, { withFileTypes: true })) {
    const full = join(dir, entry.name);
    if (entry.isDirectory()) walk(full);
    else if (/\.tsx?$/.test(entry.name)) files.push(full);
  }
})(join(webRoot, "src", "components"));

/* THE CODE, NOT THE PROSE. A comment that explains this very defect names the
   bad reader in words, and a scanner that reads whole lines would flag the
   explanation as the bug. Block comments are blanked and line numbers kept, so
   only executable text is asserted on. */
function codeOnly(source) {
  return source.replace(/\/\*[\s\S]*?\*\//g, (block) => block.replace(/[^\n]/g, " "));
}

const problems = [];
for (const [field, type] of declared) {
  const listDeclared = isList(type);
  const scalarDeclared = isScalar(type);
  if (!listDeclared && !scalarDeclared) continue;
  // `text(result.field)` / `text(plan.field)` / `text(row.field)` — a string
  // reader; `list(...)` — a list reader.
  const stringReader = new RegExp(`\\btext\\(\\s*[A-Za-z_$][\\w$]*\\.${field}\\b`);
  const listReader = new RegExp(`\\blist\\(\\s*[A-Za-z_$][\\w$]*\\.${field}\\b`);
  for (const file of files) {
    const source = codeOnly(readFileSync(file, "utf8"));
    const rel = file.slice(webRoot.length + 1).replace(/\\/g, "/");
    source.split("\n").forEach((line, i) => {
      if (line.trimStart().startsWith("*") || line.trimStart().startsWith("//")) return;
      if (listDeclared && stringReader.test(line)) {
        problems.push(
          `${rel}:${i + 1}  ${field} is declared ${type} but is read with text(); ` +
            `text() returns "" for a list, so this renders nothing on every plan.`,
        );
      }
      if (scalarDeclared && listReader.test(line)) {
        problems.push(
          `${rel}:${i + 1}  ${field} is declared ${type} but is read with list(); ` +
            `list() returns [] for a string, so this renders nothing on every plan.`,
        );
      }
    });
  }
}

if (problems.length) {
  console.error(`Plan field readers disagree with the backend contract (${problems.length}):\n`);
  for (const p of problems) console.error("  - " + p);
  console.error("\nRead the field with the reader its declared type requires.");
  process.exit(1);
}
console.log(
  `plan field readers: ${declared.size} GeneratedPlan fields, ` +
    `every list and scalar read with a matching reader across ${files.length} components`,
);
process.exit(0);
