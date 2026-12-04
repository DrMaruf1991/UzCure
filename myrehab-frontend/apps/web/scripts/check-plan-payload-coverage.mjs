/**
 * Plan payload coverage gate.
 *
 * WHY THIS EXISTS
 * Three separate pieces of clinical content were found missing from the review
 * screen by reading code and diffing a payload by hand: `safety_alerts`,
 * `ai_disclosure` and `abstention_reason`. Two were harmless, one
 * (`abstention_reason`) was content the backend explicitly requires the doctor
 * to resolve before approving, and it was displayed nowhere. All three were
 * found by luck. Nothing would have caught the fourth.
 *
 * This turns that into a test. Every field the generator can put in
 * `result` must be classified exactly once, either as rendered by the review
 * surfaces or as deliberately not for display WITH a reason. A new field added
 * to the backend contract fails this gate until somebody decides which it is.
 *
 * It asserts against the REAL contract, read from the backend's own
 * `GeneratedPlan` entity, rather than a list transcribed into this file — so it
 * cannot drift from the source of truth it is protecting.
 *
 * Usage:
 *   node scripts/check-plan-payload-coverage.mjs
 *   node scripts/check-plan-payload-coverage.mjs --payload path/to/job.json
 */

import { readFileSync, existsSync, readdirSync } from 'node:fs';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

const here = dirname(fileURLToPath(import.meta.url));
const webRoot = resolve(here, '..');
const repoRoot = resolve(webRoot, '..', '..', '..');
/* The backend contract is required, not optional: a skipped cross-check is
   how an unclassified field stays unclassified. MYREHAB_BACKEND_DIR points
   at a checkout that is not the sibling (the gate runner, P4-T1). */
const backendRoot = process.env.MYREHAB_BACKEND_DIR ?? join(repoRoot, 'rehab-generation-engine-v2');
const backendEntities = join(backendRoot, 'app', 'features', 'plan_generation', 'domain', 'entities.py');

/**
 * Fields the review surfaces are expected to render. Each name here must appear
 * in at least one component under src/components, otherwise the contract claims
 * something the UI does not do.
 */
/* One list for the static gate and for the screen's own runtime statement
   (src/lib/plan-condition.ts): a field claimed rendered here is measured on
   the live screen there. Reasons for each entry live beside it in git
   history and in the components that draw it. */
const RENDERED = JSON.parse(readFileSync(join(webRoot, 'src', 'lib', 'plan-rendered-fields.json'), 'utf8'));
/* Fields the plan no longer has (owner decision, 2026-10-01): the contract may
   not declare them and no payload may carry them, rendered or not. */
const RETIRED = JSON.parse(readFileSync(join(webRoot, 'src', 'lib', 'retired-plan-fields.json'), 'utf8'));

/**
 * Fields deliberately not shown. A reason is mandatory: "we do not render it"
 * is a decision, and an undocumented decision is indistinguishable from an
 * oversight — which is exactly how the three misses happened.
 */
const NOT_FOR_DISPLAY = JSON.parse(readFileSync(join(webRoot, 'src', 'lib', 'plan-not-for-display-fields.json'), 'utf8'));

const args = process.argv.slice(2);
const payloadFlag = args.indexOf('--payload');
const payloadPath = payloadFlag !== -1 ? args[payloadFlag + 1] : null;

/* ---- 1. the real contract, read from the backend entity ---- */
function contractFields() {
  if (!existsSync(backendEntities)) return null;
  const src = readFileSync(backendEntities, 'utf8');
  const start = src.indexOf('class GeneratedPlan');
  if (start < 0) return null;
  /* TO THE END OF THE CLASS, NOT TO AN ARBITRARY 6000 CHARACTERS. GeneratedPlan
     is 11,347 characters long, so this stopped reading the contract two thirds
     of the way through: every field declared after that point was "covered" by
     never being looked at. This gate exists to make an unclassified field fail,
     and a truncated read is how one stays unclassified in silence. */
  const nextClass = src.slice(start + 10).search(/\nclass /);
  const body = src.slice(start, nextClass < 0 ? undefined : start + 10 + nextClass);
  const fields = new Set();
  for (const line of body.split('\n')) {
    const m = line.match(/^\s{4}([a-z_][a-z0-9_]*)\s*:/);
    if (m) fields.add(m[1]);
  }
  return fields.size ? fields : null;
}

/* ---- 2. what the components actually reference ---- */
function referencedInComponents(field) {
  const dir = join(webRoot, 'src', 'components');
  const stack = [dir];
  while (stack.length) {
    const current = stack.pop();
    for (const entry of readdirSync(current, { withFileTypes: true })) {
      const full = join(current, entry.name);
      if (entry.isDirectory()) {
        stack.push(full);
        continue;
      }
      if (!/\.(tsx|ts)$/.test(entry.name)) continue;
      if (readFileSync(full, 'utf8').includes(field)) return true;
    }
  }
  return false;
}

const problems = [];
const classified = new Set([...RENDERED, ...Object.keys(NOT_FOR_DISPLAY)]);
for (const field of RETIRED) {
  if (classified.has(field)) problems.push(`RETIRED BUT CLASSIFIED: "${field}" was removed from the plan and may not be listed as rendered or not-for-display.`);
}

/* ---- 3. every contract field must be classified ---- */
/* THE COMMITTED SNAPSHOT IS ALWAYS READ (contracts/served-result-keys.json,
   generated by the engine's scripts/build_served_result_keys.py and pinned
   by its test_served_result_keys.py). The sibling-checkout read below was the
   only source before, so wherever the engine was not beside this repo the
   check was skipped and evidence_gaps drifted out unseen (2026-10-10). */
const SERVED = JSON.parse(readFileSync(join(webRoot, 'contracts', 'served-result-keys.json'), 'utf8'));
for (const [group, keys] of Object.entries(SERVED)) {
  for (const field of keys) {
    if (RETIRED.includes(field)) problems.push(`RETIRED FIELD SERVED: ${group}.${field} is in the engine's served snapshot.`);
    else if (!classified.has(field)) problems.push(`UNCLASSIFIED: ${group}.${field} is served by the engine (contracts/served-result-keys.json) but is neither listed as rendered nor documented as not-for-display. Decide which it is.`);
  }
}
const contract = contractFields();
if (contract) {
  for (const field of contract) {
    if (RETIRED.includes(field)) {
      problems.push(
        `RETIRED FIELD IN THE CONTRACT: GeneratedPlan.${field} was removed from the plan (src/lib/retired-plan-fields.json) and is still declared by the backend entity.`,
      );
      continue;
    }
    if (!classified.has(field)) {
      problems.push(
        `UNCLASSIFIED: GeneratedPlan.${field} exists in the backend contract but is neither listed as rendered nor documented as not-for-display. Decide which it is.`,
      );
    }
  }
} else if (!args.includes('--allow-missing-backend')) {
  problems.push(
    `BACKEND CONTRACT UNREADABLE: ${backendEntities} is not there. Check the backend out beside this repo or set MYREHAB_BACKEND_DIR; --allow-missing-backend skips the cross-check on purpose.`,
  );
}

/* ---- 4. everything claimed rendered must really be referenced ---- */
for (const field of RENDERED) {
  if (!referencedInComponents(field)) {
    problems.push(
      `CLAIMED BUT ABSENT: "${field}" is listed as rendered, but no component under src/components references it.`,
    );
  }
}

/* ---- 5. a real payload, when supplied, must carry no populated surprise ---- */
if (payloadPath) {
  const job = JSON.parse(readFileSync(payloadPath, 'utf8'));
  const result = job.result ?? job;
  for (const key of RETIRED) {
    if (key in result) problems.push(`RETIRED FIELD ON THE WIRE: the payload carries "${key}", which the server strips from every read.`);
  }
  for (const [key, value] of Object.entries(result)) {
    if (RETIRED.includes(key)) continue;
    const populated = Array.isArray(value)
      ? value.length > 0
      : value && typeof value === 'object'
        ? Object.keys(value).length > 0
        : value !== '' && value !== null && value !== undefined;
    if (populated && !classified.has(key)) {
      problems.push(
        `POPULATED BUT UNCLASSIFIED: the live payload carries "${key}" with content, and nothing declares whether a doctor should see it.`,
      );
    }
  }
}

/* ---- 6. the case-fact category codes equal the engine's ---- */
/* The review screen groups case facts by the engine's category code
   (src/lib/fact-categories.ts); a code the screen does not know would fall to
   "Other", a code the engine dropped would be dead. Both lists are read, never
   transcribed. */
const backendCategories = join(backendRoot, 'app', 'features', 'plan_generation', 'domain', 'fact_categories.py');
if (existsSync(backendCategories)) {
  const py = readFileSync(backendCategories, 'utf8');
  const block = py.slice(py.indexOf('FACT_CATEGORY_SECTIONS'), py.indexOf('FACT_CATEGORIES:'));
  const engine = [...block.matchAll(/^\s{4}"([a-z_]+)":/gm)].map((m) => m[1]);
  const ts = readFileSync(join(webRoot, 'src', 'lib', 'fact-categories.ts'), 'utf8');
  const screen = [...ts.slice(ts.indexOf('FACT_CATEGORY_CODES = ['), ts.indexOf('] as const')).matchAll(/"([a-z_]+)"/g)].map((m) => m[1]);
  if (!engine.length || engine.join(',') !== screen.join(',')) {
    problems.push(`FACT CATEGORY DRIFT: engine ${JSON.stringify(engine)} != screen ${JSON.stringify(screen)} (fact_categories.py vs src/lib/fact-categories.ts).`);
  }
} else if (!args.includes('--allow-missing-backend')) {
  problems.push(`BACKEND FACT CATEGORIES UNREADABLE: ${backendCategories} is not there.`);
}

if (problems.length) {
  console.error('Plan payload coverage failed:\n');
  for (const p of problems) console.error('  - ' + p);
  console.error(
    '\nEvery field the generator can produce is either shown to the doctor or explicitly not shown, with a reason.',
  );
  process.exit(1);
}

console.log(
  `✓ plan payload coverage: ${RENDERED.length} rendered, ${Object.keys(NOT_FOR_DISPLAY).length} documented as not-for-display, ${RETIRED.length} retired fields absent from the contract`,
);
