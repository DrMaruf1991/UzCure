/**
 * The patient's Today never shows the server's own prose.
 *
 * THE DEFECT THIS GUARDS (reproduced live on preview, 2026-10-08). GET
 * /dashboard/today (backend PlanSlicer.get_patient_today) sends, beside the
 * structured state of the day, English sentences it composes for a human:
 * `message` ("No active plan found", "Your plan is paused. Take the time you
 * need."), `ramp_up_note` ("Day 2 of 3: reduced intensity"),
 * `safety_hold_reason` (with the clinical numbers inside the sentence), and
 * `rest_message`, which falls back to the English column default
 * "Recovery day - rest is part of healing". `pause_reason` is a code
 * ("pain_flare"). patient-today.tsx rendered each of them ahead of its own
 * four-language copy (`data.message ?? t(...)`), so a patient reading Uzbek
 * saw "Faol reja yoʻq" over "No active plan found".
 *
 * The rule, enforced on every source file that reads a PlanSlicer patient
 * payload (/dashboard/today, /dashboard/window):
 *   - `message`, `ramp_up_note`, `safety_hold_reason` and an alert's
 *     `message`/`reason` are never read (property access or a declared field);
 *   - `rest_message` is read only inside authoredRestMessage() (shown only when
 *     the server says a clinician wrote it), `pause_reason` only inside
 *     pauseReasonCode() / enteredPauseReason() (a code is named in the reader's
 *     language, never shown raw).
 * Comments are ignored, so the reasons can be documented in place.
 *
 * The detector proves it bites on every run: the 8fc623db rendering lines are
 * checked first and must be flagged, or the gate fails as vacuous.
 *
 * Usage: node scripts/check-patient-today-reader-language.mjs
 */
import { readFileSync, readdirSync, statSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { dirname, join, relative } from "node:path";

const here = dirname(fileURLToPath(import.meta.url));
const web = join(here, "..");
const srcDir = join(web, "src");

const CONSUMER = /apiFetch\(\s*['"`]\/dashboard\/(?:today|window)\b/;
const NEVER = [
  { pattern: /\.\s*message\b/, what: "reads `.message` (server prose)" },
  { pattern: /(?:^|[\s{;,])message\??\s*:/, what: "declares a `message` field (server prose)" },
  { pattern: /\bramp_up_note\b/, what: "reads `ramp_up_note` (server prose)" },
  { pattern: /\bsafety_hold_reason\b/, what: "reads `safety_hold_reason` (server prose)" },
  { pattern: /\.\s*reason\b/, what: "reads an alert's `.reason` (server prose)" },
];
const GUARDED = [
  { pattern: /\.\s*rest_message\b(?!_)/, owners: ["authoredRestMessage"], what: "reads `rest_message` outside authoredRestMessage()" },
  { pattern: /\.\s*pause_reason\b(?!_)/, owners: ["pauseReasonCode", "enteredPauseReason"], what: "reads `pause_reason` outside pauseReasonCode()/enteredPauseReason()" },
];

/** Source with comments blanked (strings and template literals kept). */
function stripComments(text) {
  let out = "";
  let i = 0;
  let quote = null;
  while (i < text.length) {
    const c = text[i];
    const n = text[i + 1];
    if (quote) {
      out += c;
      if (c === "\\") { out += n ?? ""; i += 2; continue; }
      if (c === quote) quote = null;
      i += 1;
      continue;
    }
    if (c === "'" || c === '"' || c === "`") { quote = c; out += c; i += 1; continue; }
    if (c === "/" && n === "/") { while (i < text.length && text[i] !== "\n") i += 1; continue; }
    if (c === "/" && n === "*") {
      const end = text.indexOf("*/", i + 2);
      const stop = end < 0 ? text.length : end + 2;
      out += text.slice(i, stop).replace(/[^\n]/g, " ");
      i = stop;
      continue;
    }
    out += c;
    i += 1;
  }
  return out;
}

/** The text with the named functions' bodies blanked. */
function withoutFunctions(text, names) {
  let result = text;
  for (const name of names) {
    const start = result.search(new RegExp(`function\\s+${name}\\s*\\(`));
    if (start < 0) continue;
    const open = result.indexOf("{", result.indexOf(")", start));
    let depth = 0;
    let end = open;
    for (; end < result.length; end += 1) {
      if (result[end] === "{") depth += 1;
      else if (result[end] === "}" && --depth === 0) break;
    }
    result = result.slice(0, start) + result.slice(start, end + 1).replace(/[^\n]/g, " ") + result.slice(end + 1);
  }
  return result;
}

function violations(source) {
  const code = stripComments(source);
  const found = [];
  const lines = code.split("\n");
  lines.forEach((line, index) => {
    for (const rule of NEVER) if (rule.pattern.test(line)) found.push({ line: index + 1, what: rule.what, text: line.trim() });
  });
  for (const rule of GUARDED) {
    withoutFunctions(code, rule.owners).split("\n").forEach((line, index) => {
      if (rule.pattern.test(line)) found.push({ line: index + 1, what: rule.what, text: line.trim() });
    });
  }
  return found;
}

/* 1. The detector bites: the rendering lines patient-today.tsx shipped at 8fc623db. */
const KNOWN_BAD = [
  "description={data.message ?? t('ptEmptyTasksBody', 'x')}",
  "description={data.safety_hold_reason ?? t('ptSafetyHoldBody', 'x')}",
  "description={data.pause_reason ?? data.message ?? t('ptPlanPausedDesc', 'x')}",
  "description={data.rest_message ?? t('statNoTasksToday', 'x')}",
  "{data.ramp_up_active && data.ramp_up_note ? <Alert>{data.ramp_up_note}</Alert> : null}",
  "type PatientToday = { message?: string | null };",
  "const why = alert.reason;",
];
const problems = [];
for (const sample of KNOWN_BAD) {
  if (violations(sample).length === 0) problems.push(`self-test: the detector does not flag ${JSON.stringify(sample)}`);
}
const KNOWN_GOOD = "function authoredRestMessage(data) { return data.rest_message_authored === true ? data.rest_message : null; } /* data.message */";
if (violations(KNOWN_GOOD).length !== 0) problems.push(`self-test: the detector flags the allowed reader ${JSON.stringify(KNOWN_GOOD)}`);

/* 2. Every consumer of the PlanSlicer patient payload. */
function walk(dir) {
  const out = [];
  for (const entry of readdirSync(dir)) {
    const full = join(dir, entry);
    if (statSync(full).isDirectory()) {
      if (entry === "node_modules" || entry === "locales") continue;
      out.push(...walk(full));
    } else if (/\.tsx?$/.test(entry)) out.push(full);
  }
  return out;
}
const consumers = walk(srcDir).filter((file) => CONSUMER.test(readFileSync(file, "utf8")));
if (consumers.length === 0) problems.push("no source file reads /dashboard/today or /dashboard/window: the gate would be vacuous");
for (const file of consumers) {
  for (const hit of violations(readFileSync(file, "utf8"))) {
    problems.push(`${relative(web, file)}:${hit.line} ${hit.what}: ${hit.text}`);
  }
}

if (problems.length) {
  console.error("patient Today reader-language gate FAILED:");
  for (const problem of problems) console.error(`  - ${problem}`);
  process.exit(1);
}
console.log(`patient Today reader-language gate passed: ${consumers.length} consumer(s) (${consumers.map((f) => relative(web, f)).join(", ")}), ${KNOWN_BAD.length} known-bad samples flagged.`);
