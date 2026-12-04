#!/usr/bin/env node
/**
 * Patient 360 field-disposition register — the barrier behind "without silently
 * dropping fields".
 *
 * The mandate (§12) asks for every clinically relevant field the backend can
 * produce for a patient to carry an explicit disposition: rendered, rendered
 * behind progressive disclosure, legitimately not applicable to this surface,
 * or blocked with a named reason. A field that the server sends and the screen
 * never reads is a defect, and it is invisible to every screenshot — the page
 * looks complete precisely because the missing thing left no hole.
 *
 * So the disposition is derived from two machine-readable sources and never
 * from the rendered page:
 *
 *   1. `patient360-contract.json` — the leaf field paths reachable from the
 *      Patient 360 read endpoints, flattened out of the backend's own OpenAPI
 *      document. Refresh it against a running API with `--refresh`; the check
 *      itself runs offline against the committed snapshot so CI needs no stack.
 *
 *   2. `patient360-field-register.json` — one entry per contract field, stating
 *      its disposition and, when it claims to be rendered, the reader token the
 *      component uses to read it.
 *
 * The check fails when the two disagree, in either direction:
 *
 *   - a contract field with no register entry   → a field was added server-side
 *     and nothing decided what the screen does with it. This is the case the
 *     whole artefact exists to catch.
 *   - a register entry for a field the contract no longer has → stale register.
 *   - a field claimed `rendered`/`progressive` whose reader token appears
 *     nowhere in the Patient 360 sources → the claim is false.
 *   - a field claimed `blocked` with no `blocker` reason → an unexplained gap.
 *   - any disposition outside the closed set.
 *
 * The reader-token check is deliberately a source scan rather than a runtime
 * assertion: a field can only be read by name, and a name that does not occur
 * in the source cannot be read at runtime either. It catches the deletion that
 * a passing render test would not, because a dropped field renders nothing.
 */

import { readFileSync, writeFileSync, existsSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { dirname, join, relative } from 'node:path';

const HERE = dirname(fileURLToPath(import.meta.url));
const WEB = join(HERE, '..');
const CONTRACT_PATH = join(HERE, 'patient360-contract.json');
const REGISTER_PATH = join(HERE, 'patient360-field-register.json');

/** Closed set. A disposition outside it is a defect, not a new category. */
const DISPOSITIONS = new Set(['rendered', 'progressive', 'not_applicable', 'blocked']);

/**
 * The Patient 360 surface. A reader token counts as present only if it occurs
 * in one of these files: a field "read" somewhere else on the site is not read
 * on this screen.
 */
const SURFACE_FILES = [
  'src/components/patient-chart-gate.tsx',
  // The chart's modules since the 2026-10-18 rebuild (Patient 360 directive): the
  // wire readers, the overview band, the tabs, the record list and its editor.
  'src/components/uz/patient360/data.ts',
  'src/components/uz/patient360/overview.tsx',
  'src/components/uz/patient360/workspace-tabs.tsx',
  'src/components/uz/patient360/record-section.tsx',
  'src/components/uz/patient360/record-editor.tsx',
  'src/components/uz/patient360/record-value.tsx',
  'src/components/uz/patient360/clinical-record.tsx',
  'src/components/uz/patient360/field-state.ts',
];

/** Endpoints whose response bodies make up the Patient 360 read contract. */
const CONTRACT_ENDPOINTS = [
  { path: '/api/doctor-patient/patient/{patient_id}/chart', method: 'get', root: 'PatientChart' },
  { path: '/api/doctor-patient/my', method: 'get', root: 'PatientSummary' },
];

function readJson(path) {
  return JSON.parse(readFileSync(path, 'utf8'));
}

/**
 * Flatten an OpenAPI schema into leaf field paths.
 *
 * Arrays contribute `parent[]/child` so a per-row field is distinguishable
 * from a top-level one; a doctor drops a per-row field just as easily.
 * Recursion is depth-capped and cycle-guarded because `$ref` graphs can close.
 */
function flatten(schema, schemas, prefix, seen, out, depth = 0) {
  if (!schema || depth > 8) return out;

  if (schema.$ref) {
    const name = schema.$ref.split('/').pop();
    if (seen.has(name)) return out;
    return flatten(schemas[name], schemas, prefix, new Set([...seen, name]), out, depth + 1);
  }

  // anyOf is how Pydantic spells Optional[X]; the non-null arm is the shape.
  const union = schema.anyOf || schema.oneOf;
  if (union) {
    const real = union.filter((arm) => arm.type !== 'null');
    if (real.length === 1) return flatten(real[0], schemas, prefix, seen, out, depth + 1);
    // A genuine union of shapes: record the leaf itself, do not guess an arm.
    out.push({ path: prefix, type: 'union' });
    return out;
  }

  if (schema.type === 'array') {
    return flatten(schema.items, schemas, `${prefix}[]`, seen, out, depth + 1);
  }

  if (schema.properties) {
    for (const [key, value] of Object.entries(schema.properties)) {
      flatten(value, schemas, prefix ? `${prefix}.${key}` : key, seen, out, depth + 1);
    }
    return out;
  }

  // Carry the enum forward: a closed vocabulary on the wire is the only thing
  // that lets a consumer be exhaustive over what a patient could have.
  out.push({ path: prefix, type: schema.type || 'any', ...(schema.enum ? { enum: schema.enum } : {}) });
  return out;
}

async function refresh(apiBase) {
  const url = `${apiBase.replace(/\/$/, '')}/openapi.json`;
  const response = await fetch(url);
  if (!response.ok) throw new Error(`could not read ${url}: HTTP ${response.status}`);
  const spec = await response.json();
  const schemas = spec.components?.schemas ?? {};

  const fields = [];
  for (const endpoint of CONTRACT_ENDPOINTS) {
    const operation = spec.paths?.[endpoint.path]?.[endpoint.method];
    if (!operation) throw new Error(`endpoint absent from spec: ${endpoint.method} ${endpoint.path}`);
    const body = operation.responses?.['200']?.content?.['application/json']?.schema;
    if (!body) throw new Error(`no 200 JSON schema for ${endpoint.path}`);
    for (const leaf of flatten(body, schemas, endpoint.root, new Set(), [])) {
      fields.push({ ...leaf, endpoint: endpoint.path });
    }
  }

  /*
   * A context entry is one row of a vocabulary, not one field. Flattening it
   * structurally yields four leaves — field, value, field_state, source — and
   * hides the thirty-seven clinical concepts the vocabulary actually carries.
   * Those concepts are what a doctor reads: diagnosis, ICD-10 code,
   * comorbidities, absolute contraindications, Barthel index, walking
   * distance. A register that disposes of "clinical_context[].value" has said
   * nothing about any of them, and "comorbidities is never rendered" would
   * pass it.
   *
   * So each enum member of the discriminating `field` property is expanded
   * into its own register path. The vocabulary is an OpenAPI enum precisely so
   * this expansion is possible.
   */
  const expanded = [];
  const concepts = new Map();
  for (const leaf of fields) {
    expanded.push(leaf);
    if (!leaf.path.endsWith('.field') || !leaf.enum) continue;
    // `clinical_context` and `rehabilitation_context` are two transport lanes
    // carrying one vocabulary, so a concept is enumerated once rather than
    // once per lane. A doctor owes "comorbidities" a disposition; which array
    // it arrived in is not a clinical distinction.
    for (const code of leaf.enum) {
      concepts.set(code, { path: `PatientChart.context{${code}}`, type: 'context-field', endpoint: leaf.endpoint });
    }
  }
  expanded.push(...concepts.values());
  fields.length = 0;
  fields.push(...expanded);

  fields.sort((a, b) => a.path.localeCompare(b.path));
  const contract = {
    note: 'Generated by check-patient360-field-coverage.mjs --refresh. Do not hand-edit.',
    endpoints: CONTRACT_ENDPOINTS,
    fields,
  };
  writeFileSync(CONTRACT_PATH, `${JSON.stringify(contract, null, 2)}\n`, 'utf8');
  return contract;
}

/**
 * Does the surface actually read this token?
 *
 * A substring test is not enough. `ClinicalRecord` occurs inside
 * `ClinicalRecordProps`, so deleting every <ClinicalRecord /> from the gate
 * left the check green on the strength of a type annotation in the component's
 * own props. The token must end at a real boundary, which also makes
 * `med.drug_name` stop matching `med.drug_name_state` — two different fields
 * that owe two different dispositions.
 */
function readsToken(source, token) {
  // Boundaries on BOTH sides. A right boundary alone still matched the token
  // inside a longer identifier that merely ends with it: `ClinicalRecord` was
  // found in the translation key `p360ClinicalRecord`, one line below the
  // panels that had just been deleted, and the check stayed green while the
  // whole clinical record had left the screen.
  const escaped = token.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
  return new RegExp(`(?<![\\w$])${escaped}(?![\\w$])`).test(source);
}

function check() {
  if (!existsSync(CONTRACT_PATH)) {
    console.error(`Contract snapshot missing: ${relative(WEB, CONTRACT_PATH)}`);
    console.error('Run with --refresh against a live API to create it.');
    process.exit(1);
  }
  const contract = readJson(CONTRACT_PATH);
  const register = existsSync(REGISTER_PATH) ? readJson(REGISTER_PATH) : { fields: {} };
  const entries = register.fields ?? {};

  /*
   * Declaration lines are stripped before the search, and that is not a detail.
   * Without it a reader token is satisfied by the module that DEFINES it, so
   * deleting the only call site — the precise defect this barrier exists to
   * catch — left the check green: `readContextEntry` still occurred, in
   * field-state.ts, as `export function readContextEntry`. A definition is not
   * a use. Only call sites count, so only call sites are searched.
   */
  const source = SURFACE_FILES.map((file) => {
    const full = join(WEB, file);
    if (!existsSync(full)) return '';
    return readFileSync(full, 'utf8')
      .split('\n')
      .filter(
        (line) =>
          !/^\s*export\s+(async\s+)?(function|const|class|type|interface|let)\s/.test(line) &&
          !/^\s*import[\s{]/.test(line) &&
          !/^\s*\}\s*from\s+['"]/.test(line) &&
          !/^\s*[A-Za-z_$][\w$]*,?\s*$/.test(line)
      )
      .join('\n');
  }).join('\n');

  const failures = [];
  const counts = { rendered: 0, progressive: 0, not_applicable: 0, blocked: 0 };
  const contractPaths = new Set(contract.fields.map((f) => f.path));

  for (const field of contract.fields) {
    const entry = entries[field.path];
    if (!entry) {
      failures.push(
        `UNDISPOSED  ${field.path}\n` +
          '            The API can produce this field and the register says nothing about it.\n' +
          '            Add an entry: render it, or state why it is not applicable or blocked.'
      );
      continue;
    }
    if (!DISPOSITIONS.has(entry.disposition)) {
      failures.push(
        `BAD STATE   ${field.path}\n` +
          `            disposition "${entry.disposition}" is outside the closed set ` +
          `(${[...DISPOSITIONS].join(', ')}).`
      );
      continue;
    }
    counts[entry.disposition] += 1;

    if (entry.disposition === 'rendered' || entry.disposition === 'progressive') {
      const token = entry.reader;
      if (!token) {
        failures.push(
          `NO READER   ${field.path}\n` +
            `            Claimed "${entry.disposition}" but names no reader token to verify.`
        );
      } else if (!readsToken(source, token)) {
        failures.push(
          `NOT READ    ${field.path}\n` +
            `            Claimed "${entry.disposition}" via reader \`${token}\`, which occurs in\n` +
            '            none of the Patient 360 sources. The claim is false: a field that is\n' +
            '            never named is never read, whatever the screenshot shows.'
        );
      }
    }

    if (entry.disposition === 'blocked' && !entry.blocker) {
      failures.push(
        `NO BLOCKER  ${field.path}\n` +
          '            Claimed "blocked" without naming what blocks it. An unexplained gap is\n' +
          '            indistinguishable from a forgotten one.'
      );
    }
    if (entry.disposition === 'not_applicable' && !entry.reason) {
      failures.push(
        `NO REASON   ${field.path}\n` +
          '            Claimed "not_applicable" without a reason.'
      );
    }
  }

  for (const path of Object.keys(entries)) {
    if (!contractPaths.has(path)) {
      failures.push(
        `STALE       ${path}\n` +
          '            The register disposes of a field the contract no longer produces.\n' +
          '            Refresh the contract snapshot and remove the entry.'
      );
    }
  }

  const total = contract.fields.length;
  console.log(`Patient 360 field-disposition register — ${total} contract fields`);
  console.log(
    `  rendered ${counts.rendered} · progressive ${counts.progressive} · ` +
      `not applicable ${counts.not_applicable} · blocked ${counts.blocked}`
  );

  if (failures.length) {
    console.error(`\n${failures.length} field-disposition failure(s):\n`);
    for (const failure of failures) console.error(`${failure}\n`);
    process.exit(1);
  }
  console.log('Every field the API can produce has an explicit, verified disposition.');
}

const argv = process.argv.slice(2);
if (argv.includes('--refresh')) {
  const base =
    argv.find((a) => a.startsWith('--api='))?.slice('--api='.length) ?? 'http://127.0.0.1:8123';
  refresh(base)
    .then((contract) => {
      console.log(`Refreshed contract: ${contract.fields.length} leaf fields from ${base}`);
      check();
    })
    .catch((error) => {
      console.error(`Refresh failed: ${error.message}`);
      process.exit(1);
    });
} else {
  check();
}
