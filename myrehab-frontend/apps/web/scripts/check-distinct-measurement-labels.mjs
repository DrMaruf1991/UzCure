/**
 * Two different measurements must never wear the same label.
 *
 * WHY THIS EXISTS
 *
 * Observed on production, on the patient's own Today page. The approved plan for
 * a patient eight weeks after an ischaemic stroke prescribes two parameters:
 *
 *     bp_systolic   "Sistolik qon bosimi"   max 180 mmHg
 *     bp_diastolic  "Diastolik qon bosimi"  max 110 mmHg
 *
 * Both rendered as the identical string:
 *
 *     Blood pressure   Mashqdan oldin va bosh aylanishi bo'lsa
 *     Range awaiting clinician confirmation
 *     Blood pressure   Mashqdan oldin va bosh aylanishi bo'lsa
 *     Range awaiting clinician confirmation
 *     [Save measurement]
 *
 * Two input boxes, one label, no way to tell which is systolic. A patient
 * entering 150 into the diastolic box submits a reading their care team then
 * reads as a diastolic crisis — or, worse, a real crisis reads as normal. The
 * cause was MONITORING_LABEL_KEYS mapping both parameters to `vitalBP`.
 *
 * The label is the ONLY thing distinguishing two adjacent numeric inputs, so
 * a collision here is a data-integrity fault in a safety-critical path, not a
 * cosmetic one. This guard fails the build when any two distinct measurement
 * parameters resolve to the same label key or the same English label, in every
 * component that renders a measurement form.
 */
import { readFileSync, readdirSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { dirname, join, relative, resolve } from "node:path";

const here = dirname(fileURLToPath(import.meta.url));
const srcDir = resolve(join(here, "..", "src"));

/**
 * Matches a `Record<string, [string, string]>` label map — the shape
 * MONITORING_LABEL_KEYS uses: parameter -> [i18nKey, englishFallback].
 */
const MAP_BLOCK = /const\s+(\w*LABEL_KEYS\w*)\s*:\s*Record<[^>]*>\s*=\s*\{([\s\S]*?)\n\}/g;
const ENTRY = /^\s*([A-Za-z0-9_]+)\s*:\s*\[\s*['"]([^'"]+)['"]\s*,\s*['"]([^'"]+)['"]\s*\]/gm;

function walk(dir, out = []) {
  for (const entry of readdirSync(dir, { withFileTypes: true })) {
    if (entry.name === "node_modules" || entry.name.startsWith(".")) continue;
    const full = join(dir, entry.name);
    if (entry.isDirectory()) walk(full, out);
    else if (/\.tsx?$/.test(entry.name)) out.push(full);
  }
  return out;
}

const collisions = [];
let mapsChecked = 0;
let entriesChecked = 0;

for (const file of walk(srcDir)) {
  const source = readFileSync(file, "utf8");
  const rel = relative(join(here, ".."), file).replace(/\\/g, "/");

  for (const block of source.matchAll(MAP_BLOCK)) {
    const [, mapName, body] = block;
    mapsChecked += 1;
    const byKey = new Map();
    const byLabel = new Map();

    for (const entry of body.matchAll(ENTRY)) {
      const [, parameter, i18nKey, english] = entry;
      entriesChecked += 1;

      if (byKey.has(i18nKey)) {
        collisions.push({
          file: rel, mapName, kind: "i18n key",
          shared: i18nKey,
          parameters: [byKey.get(i18nKey), parameter],
        });
      } else {
        byKey.set(i18nKey, parameter);
      }

      const normalised = english.trim().toLowerCase();
      if (byLabel.has(normalised)) {
        collisions.push({
          file: rel, mapName, kind: "English label",
          shared: english,
          parameters: [byLabel.get(normalised), parameter],
        });
      } else {
        byLabel.set(normalised, parameter);
      }
    }
  }
}

if (collisions.length) {
  console.error(`Measurements sharing a label (${collisions.length}):`);
  console.error("");
  for (const c of collisions) {
    console.error(`  ${c.file}  ${c.mapName}`);
    console.error(`    ${c.parameters[0]} and ${c.parameters[1]} both use ${c.kind} "${c.shared}"`);
  }
  console.error("");
  console.error("Two measurement inputs rendered with the same label cannot be told apart.");
  console.error("Give each parameter its own label key and its own wording in all four locales.");
  process.exit(1);
}

console.log(
  `Measurement label check passed: ${entriesChecked} parameters across ${mapsChecked} label map(s), ` +
    `every one distinctly labelled.`,
);
process.exit(0);
