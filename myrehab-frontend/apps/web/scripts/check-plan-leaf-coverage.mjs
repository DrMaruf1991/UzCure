/**
 * Deep plan coverage gate: every clinical LEAF, not just every top-level section.
 *
 * WHY THIS EXISTS
 * `check-plan-payload-coverage.mjs` classifies the twenty-two top-level fields
 * of `GeneratedPlan`, and it passes. That is a real guard and it is not enough:
 * a section can be "rendered" while most of what it contains is dropped. The
 * screen shows an exercise; the backend also sent its sets, its repetitions,
 * its intensity, its progression rule, its regression rule and the criteria for
 * stopping it. A top-level check cannot tell those apart, because `phases` is
 * referenced either way.
 *
 * So this reads every nested model the plan entity is built from and asks the
 * same question one level down: is this leaf referenced by a component, or is
 * it written down as deliberately not shown? A leaf that is neither is a field
 * the doctor was sent and cannot see.
 *
 * It reads the backend's own entity file, so it cannot drift from the contract
 * it protects.
 *
 *   node scripts/check-plan-leaf-coverage.mjs
 *   node scripts/check-plan-leaf-coverage.mjs --json
 */

import { readFileSync, existsSync, readdirSync } from 'node:fs';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

const here = dirname(fileURLToPath(import.meta.url));
const webRoot = resolve(here, '..');
const repoRoot = resolve(webRoot, '..', '..', '..');
const entitiesPath = join(process.env.MYREHAB_BACKEND_DIR ?? join(repoRoot, 'rehab-generation-engine-v2'), 'app', 'features', 'plan_generation', 'domain', 'entities.py');

/**
 * Leaves that are deliberately not on any screen. A reason is mandatory:
 * "we do not render it" is a decision, and an undocumented decision is
 * indistinguishable from an oversight.
 */
const NOT_FOR_DISPLAY = {
  duration_days:
    'The phase length as a machine quantity. The doctor reads `duration`, which says the same thing in their language; this is what the server builds the patient schedule from. Recovering the number by parsing the prose is what refused an Uzbek-Cyrillic plan at the approval click (job 66dccc40, 2026-09-07), so the number travels beside the words rather than being extracted from them.',
  exercise_id:
    'Internal registry key. The doctor identifies an exercise by its name; the id is how the server binds media and provenance to it.',
  source:
    'Transport metadata saying which channel supplied a claim, not a claim itself.',
  has_video:
    'Consumed as behaviour, not printed: it decides whether the exercise row renders a frame or the no-video state. The doctor sees the outcome, which is the information.',
  reward_day:
    'Patient-app gamification scheduling. It drives when a streak is credited; it is not a clinical instruction and does not belong on a plan a doctor approves.',
  post_discharge_cap_weeks:
    'A ceiling the server enforces on plan duration after discharge. The doctor reads the resulting duration on each phase; the cap that produced it is a rule, not a finding.',
  /* v2 MedicationScheduleItem (entities.py:846-892): "These carry the same
     facts as numbers" as the record's own `frequency` / `duration` words,
     which the medication row prints verbatim. Like duration_days, they are
     what the server builds the patient's dose times from. */
  doses_per_day: 'The daily dose count as a machine quantity; the doctor reads the same fact in `frequency`, printed verbatim (v2 entities.py:846-857).',
  interval_days: 'The dosing interval as a machine quantity; the doctor reads the same fact in `frequency` (v2 entities.py:858-867).',
  as_needed: 'An as-needed flag the server schedules from; the doctor reads the same fact in `frequency` (v2 entities.py:876-879).',
  course_days: 'The course length as a machine quantity; the doctor reads the same fact in `duration` (v2 entities.py:880-888).',
  open_course: 'An ongoing-course flag the server schedules from; the doctor reads the same fact in `duration` (v2 entities.py:889-892).',
  approve_button: 'Server-supplied label. The UI resolves its own through the locale files so all four languages stay consistent.',
  edit_button: 'Server-supplied label. Same reason.',
  reject_button: 'Server-supplied label. Same reason.',
};

/* ---- 1. the contract, read from the backend entity ---- */
function parseModels(source) {
  const models = new Map();
  // Normalise line endings first. JavaScript's `.` does not match a carriage
  // return, so on a CRLF checkout every field-annotation match fails and the
  // gate reports a contract with zero fields — passing by finding nothing,
  // which is the worst way for a guard to fail.
  const lines = source.replace(/\r\n?/g, '\n').split('\n');
  let current = null;
  for (const line of lines) {
    const classMatch = line.match(/^class\s+([A-Za-z_][A-Za-z0-9_]*)\s*\(([^)]*)\)\s*:/);
    if (classMatch) {
      const [, name, bases] = classMatch;
      current = /BaseModel|_LLMOutputModel/.test(bases) ? name : null;
      if (current) models.set(current, []);
      continue;
    }
    if (!current) continue;
    // A field declaration at class-body indentation, with its annotation.
    const fieldMatch = line.match(/^ {4}([a-z_][a-z0-9_]*)\s*:\s*(.+?)(?:\s*=\s*.*)?$/);
    if (fieldMatch) {
      models.get(current).push({ name: fieldMatch[1], annotation: fieldMatch[2].trim() });
    }
  }
  return models;
}

function leafPaths(models, rootName) {
  const out = [];
  const walk = (modelName, prefix, depth, seen) => {
    if (depth > 6 || seen.has(modelName)) return;
    const fields = models.get(modelName);
    if (!fields) return;
    for (const field of fields) {
      const path = prefix ? `${prefix}.${field.name}` : field.name;
      // The first model name mentioned in the annotation, if any: that is what
      // `list[Exercise]`, `Exercise | None` and `dict[str, Phase]` all resolve to.
      const nested = (field.annotation.match(/[A-Z][A-Za-z0-9_]*/g) || []).find((token) =>
        models.has(token),
      );
      if (nested) {
        walk(nested, path, depth + 1, new Set([...seen, modelName]));
      } else {
        out.push({ path, leaf: field.name, model: modelName, annotation: field.annotation });
      }
    }
  };
  walk(rootName, '', 0, new Set());
  return out;
}

/* ---- 2. what the components actually reference ---- */
function componentSources() {
  const roots = [join(webRoot, 'src', 'components'), join(webRoot, 'src', 'lib')];
  const files = [];
  const stack = roots.filter((dir) => existsSync(dir));
  while (stack.length) {
    const current = stack.pop();
    for (const entry of readdirSync(current, { withFileTypes: true })) {
      const full = join(current, entry.name);
      if (entry.isDirectory()) stack.push(full);
      else if (/\.(tsx|ts)$/.test(entry.name)) files.push(readFileSync(full, 'utf8'));
    }
  }
  return files.join('\n');
}

/* ---- 3. the report ---- */
if (!existsSync(entitiesPath)) {
  console.error(`Cannot read the backend contract at ${entitiesPath}`);
  process.exit(2);
}

const models = parseModels(readFileSync(entitiesPath, 'utf8'));
if (!models.has('GeneratedPlan')) {
  console.error('GeneratedPlan is not in the entity file; the parser needs updating.');
  process.exit(2);
}

const source = componentSources();
/* The exercise fields the v2 API plan withholds (entities.py
   API_WITHHELD_EXERCISE_FIELDS, removed by GeneratedPlan.to_api_dict): never
   sent to any screen, so no screen can lose them. Read from the engine. */
const entitySource = readFileSync(entitiesPath, 'utf8');
const withheldBlock = entitySource.match(/API_WITHHELD_EXERCISE_FIELDS[^=]*=\s*\(([^)]*)\)/);
const apiWithheld = new Set(withheldBlock ? [...withheldBlock[1].matchAll(/"([a-z_]+)"/g)].map((m) => m[1]) : []);
const leaves = leafPaths(models, 'GeneratedPlan').filter(
  (leaf) => !(leaf.path.startsWith('phases.exercises.') && apiWithheld.has(leaf.leaf)),
);
const rendered = [];
const documented = [];
const hidden = [];

for (const leaf of leaves) {
  // A leaf counts as rendered when a component names it. Deliberately a
  // reference check, not a render check: proving a value reaches the screen
  // needs a browser, and this gate is what runs on every change.
  if (new RegExp(`\\b${leaf.leaf}\\b`).test(source)) rendered.push(leaf);
  else if (NOT_FOR_DISPLAY[leaf.leaf]) documented.push(leaf);
  else hidden.push(leaf);
}

if (process.argv.includes('--json')) {
  console.log(JSON.stringify({ rendered, documented, hidden }, null, 2));
} else {
  console.log(`plan leaves in the backend contract: ${leaves.length}`);
  console.log(`  referenced by a component:      ${rendered.length}`);
  console.log(`  documented as not-for-display:  ${documented.length}`);
  console.log(`  NEITHER — sent and unreachable: ${hidden.length}`);
  for (const leaf of hidden) console.log(`      ${leaf.path}   (${leaf.annotation})`);
}

process.exit(hidden.length ? 1 : 0);
