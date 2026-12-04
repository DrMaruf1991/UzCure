/**
 * One label source for medical specialties (USER-ADDENDUM ADD-SPEC-001/008).
 *
 * Every screen names a specialty with the practitioner title served by
 * GET /api/eb-feed/specialties, through useSpecialtyNames() in
 * src/lib/specialties.ts. This guard fails when source code grows a second
 * source:
 *   1. a request to /eb-feed/specialties outside src/lib/specialties.ts;
 *   2. a table of specialty names — three or more specialty keys used as
 *      object properties in one file (`neurology: …`);
 *   3. use of the retired corpus keys spec* / refDept* (field names such as
 *      "Neurology" that predate the practitioner titles);
 *   4. a component-local function named like the retired helpers
 *      (specialtyLabel, specialtyName, SPECIALTY_KEYS, SPECIALTIES).
 * Static source scan; the runtime oracle is e2e/specialty-label-source.spec.ts.
 *
 * Usage: node scripts/check-specialty-label-source.mjs
 */
import { readdirSync, readFileSync, statSync } from "node:fs";
import { dirname, join, relative } from "node:path";
import { fileURLToPath } from "node:url";

const root = join(dirname(fileURLToPath(import.meta.url)), "..");
const LIB = "src/lib/specialties.ts";

const walk = (dir) =>
  readdirSync(dir).flatMap((name) => {
    const path = join(dir, name);
    return statSync(path).isDirectory() ? walk(path) : [path];
  });
const rel = (file) => relative(root, file).replaceAll("\\", "/");
const withoutComments = (text) => text.replace(/\/\*[\s\S]*?\*\//g, "").replace(/(^|[^:"'`])\/\/.*$/gm, "$1");

const KEY_STEMS = [
  "allergology", "anesthesiology", "cardiology", "dermatology", "endocrinology", "gastroenterology", "geriatrics",
  "gynecology", "hematology", "infectious_diseases", "nephrology", "neurology", "neurosurgery", "oncology",
  "ophthalmology", "orthopedics", "otolaryngology", "pediatrics", "psychiatry", "pulmonology", "radiology",
  "rehabilitation", "rheumatology", "traumatology", "urology",
];
const keyProperty = new RegExp(`(?:^|[\\s{,])["']?(${KEY_STEMS.join("|")})["']?\\s*:`, "gm");

const failures = [];
for (const file of walk(join(root, "src")).filter((f) => /\.(tsx?|mjs|js)$/.test(f))) {
  const path = rel(file);
  if (path === LIB || path.startsWith("src/locales/")) continue;
  const code = withoutComments(readFileSync(file, "utf8"));
  if (/["'`]\/?(?:api\/)?eb-feed\/specialties/.test(code)) failures.push(`${path}: reads /eb-feed/specialties directly — use useSpecialtyNames() from ${LIB}`);
  const keys = new Set([...code.matchAll(keyProperty)].map((m) => m[1]));
  if (keys.size >= 3) failures.push(`${path}: defines a specialty name table (${[...keys].join(", ")}) — names come only from the vocabulary`);
  const retired = code.match(/["'`](?:spec(?:Cardio|Neuro|Onco|Ortho|Pulmo|Rheum|Trauma)|refDept[A-Z]\w*)["'`]/g);
  if (retired) failures.push(`${path}: uses retired specialty corpus keys ${[...new Set(retired)].join(", ")}`);
  const local = code.match(/\b(?:function|const|let)\s+(specialtyLabel|specialtyName|SPECIALTY_KEYS|SPECIALTIES)\b/g);
  if (local) failures.push(`${path}: declares ${local.join(", ")} — use useSpecialtyNames()`);
}

if (failures.length) {
  console.error(`Specialty label source check failed:\n  ${failures.join("\n  ")}`);
  process.exit(1);
}
console.log(`Specialty label source holds: names come only from ${LIB} (useSpecialtyNames).`);
