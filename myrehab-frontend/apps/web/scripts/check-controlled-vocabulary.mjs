/**
 * Controlled-vocabulary coverage gate.
 *
 * WHY THIS EXISTS
 * `drug_interactions[].severity` is the enum `Caution | OK | Block`. The plan
 * screen rendered whichever word the backend sent, in every language, and chose
 * its badge colour with `/major|critical|high/i` — words the enum has never
 * contained. So `Block`, the one value that means do not start this exercise,
 * was painted the same amber as a caution and printed in English to a doctor
 * reading Uzbek. Nothing failed; it simply looked finished.
 *
 * Every closed set of values the backend can send is a vocabulary the UI must
 * either translate or deliberately decline to show. This reads the enums from
 * the backend's own `output_schema.py` — the schema the model is handed, so it
 * cannot drift from what actually arrives — and requires each value to be
 * either covered by a `VALUE_LABELS` table or listed below with a reason.
 *
 * A new enum value added to the backend fails this gate until somebody decides
 * which it is. That is the point: the failure mode being prevented is silence.
 *
 * Usage: node scripts/check-controlled-vocabulary.mjs
 */

import { readFileSync, existsSync } from 'node:fs';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

const here = dirname(fileURLToPath(import.meta.url));
const webRoot = resolve(here, '..');
const repoRoot = resolve(webRoot, '..', '..', '..');
const schemaPath = join(
  repoRoot,
  'myrehab-backend',
  'app',
  'features',
  'plan_generation',
  'infrastructure',
  'output_schema.py',
);

/* Enums whose values a doctor never reads as a word. Each needs a reason, not
   just an entry — an unexplained exemption is how the severity bug survived. */
const NOT_RENDERED_AS_WORDS = {
  'exercise.origin':
    'Provenance, rendered as a badge with its own translated copy, not as the raw token.',
  'plan_metadata.evidence_level':
    'A grade (A/B/C), which is the same character in every language and is shown as-is beside the source.',

  /* claim_provenance.* — the fail-closed evidence contract the generator
     attaches to each non-exercise clinical claim
     (backend: features/plan_generation/application/claim_provenance.py,
     entities.py:479-482). These three drive whether a claim is ALLOWED to
     stand; they are gate inputs, not sentences. Verified against the running
     source: `conflict_status` and `freshness_status` have zero references
     anywhere in src/, and `applicability` appears only as an unused label key
     in doctor-plan-review-gate's COPY table — no render site consumes the
     value. Nothing reaches a doctor as a word today.

     This is an exemption from TRANSLATION, not a statement that the doctor
     should never see them. If a surface is ever built to show evidence
     governance, these move to a VALUE_LABELS table and this entry is deleted —
     which is exactly what this guard will demand the moment a render site
     appears. */
  'claim_provenance.applicability':
    'Evidence-gate input, not shown: no render site consumes the value (the label key in doctor-plan-review-gate is unused).',
  'claim_provenance.conflict_status':
    'Evidence-gate input, not shown: zero references in src/. Decides whether a claim may stand, never printed.',
  'claim_provenance.freshness_status':
    'Evidence-gate input, not shown: zero references in src/. Decides whether a claim may stand, never printed.',

  /* plan_monitoring_rules.trend_direction — added with the v1088 monitoring
     table. Zero references in src/: the rule drives threshold/trend evaluation
     server-side, and no doctor-facing surface prints the direction token. */
  'monitoring_rule.trend_direction':
    'Server-side trend evaluation input for plan_monitoring_rules; zero references in src/, never rendered as a word.',
};

/* Where the UI keeps its translated vocabularies. */
const VOCAB_FILES = [
  join(webRoot, 'src', 'components', 'uz', 'plan-workspace.tsx'),
  join(webRoot, 'src', 'components', 'doctor-plans-gate.tsx'),
];

if (!existsSync(schemaPath)) {
  console.log(
    '✓ controlled vocabulary: backend schema not present in this checkout, nothing to compare',
  );
  process.exit(0);
}

/* ---- 1. every enum the backend can send ---- */
const schema = readFileSync(schemaPath, 'utf8');
const enums = [];
const ENUM = /"([a-z_]+)"\s*:\s*\{[^{}]*?"enum"\s*:\s*\[([^\]]*)\]/gs;
for (const m of schema.matchAll(ENUM)) {
  const field = m[1];
  const values = [...m[2].matchAll(/"([^"]+)"/g)].map((v) => v[1]);
  if (values.length) enums.push({ field, values });
}

if (!enums.length) {
  console.error(
    '✗ controlled vocabulary: no enums found in output_schema.py.\n' +
      '  Either the schema moved or this gate stopped reading it. Both are failures:\n' +
      '  a gate that silently checks nothing is worse than no gate.',
  );
  process.exit(1);
}

/* ---- 2. every value the UI can translate ---- */
const vocab = VOCAB_FILES.filter(existsSync).map((f) => readFileSync(f, 'utf8')).join('\n');
const covered = new Set();
/* A vocabulary entry maps a backend value to a translation key:

     caution: { key: "planSevCaution", fallback: "Caution" },
     insufficient_information: {
       key: "planVerdictInsufficient",
       ...

   Both shapes count, so the match is "an object literal opened under this
   value, whose body reaches a `key:`". Requiring `key:` on the same line
   silently missed every wrapped entry, which is the sort of near-miss this
   file exists to stop.
   The body is captured in a LOOKAHEAD so a match consumes nothing past the
   opening brace. Consuming it made a parent map swallow its own first child —
   `laterality: {` ate `left`, `weight_bearing: {` ate `nwb`, and
   `interaction_severity: {` ate `block`, the exact value this gate was written
   to catch. */
for (const m of vocab.matchAll(
  /^\s{2,}(?:"([^"]+)"|'([^']+)'|([A-Za-z_][\w]*)):\s*\{(?=([\s\S]{0,160}))/gm,
)) {
  if (!/\bkey:\s*['"]/.test(m[4])) continue;
  covered.add((m[1] ?? m[2] ?? m[3]).toLowerCase());
}

/* ---- 3. compare ---- */
const problems = [];
for (const { field, values } of enums) {
  const missing = values.filter((v) => !covered.has(v.trim().toLowerCase()));
  if (!missing.length) continue;
  const exemption = Object.entries(NOT_RENDERED_AS_WORDS).find(([k]) => k.endsWith('.' + field));
  if (exemption) continue;
  problems.push(
    `${field}: ${missing.map((v) => JSON.stringify(v)).join(', ')} ` +
      `(enum is ${values.join(' | ')})`,
  );
}

if (problems.length) {
  console.error(
    `✗ controlled vocabulary: ${problems.length} enum(s) the doctor would read untranslated:\n`,
  );
  for (const p of problems) console.error('   - ' + p);
  console.error(
    '\n  Add each value to a VALUE_LABELS table with a translated key in all four\n' +
      '  corpora, or add the field to NOT_RENDERED_AS_WORDS in this script with a\n' +
      '  reason it is never read as a word.',
  );
  process.exit(1);
}

console.log(
  `✓ controlled vocabulary: ${enums.length} backend enums, ` +
    `${enums.reduce((n, e) => n + e.values.length, 0)} values, all translated or classified`,
);
