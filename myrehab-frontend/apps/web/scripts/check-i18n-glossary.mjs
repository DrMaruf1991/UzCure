/**
 * Terminology-glossary gate: one concept, one root term per locale.
 *
 * WHY THIS EXISTS
 * ux_audit_p2 found the doctor's assigned-patient cohort named three
 * different ways in Russian in one session (Today tile "Назначенные",
 * Today table "Прикреплённые", Monitoring "Закреплённые") and two ways in
 * Uzbek ("Tayinlangan" vs "Biriktirilgan") — see
 * src/lib/i18n/glossary.ts for the full defect note and the registry this
 * reads. Nothing caught it because each corpus entry is translated and
 * grammatically fine in isolation; the defect only exists ACROSS entries.
 *
 * WHAT IT CHECKS
 * For every glossary group and every locale, every member key's value must
 * share at least one significant word (>=4 letters, either script) with
 * every OTHER member key's value in that same locale. A shared root word is
 * good enough — grammatical case/number may differ ("Assigned" vs "Assigned
 * patients") — but two values with NO word in common are exactly the
 * three-synonyms defect this exists to catch.
 *
 * Usage: node scripts/check-i18n-glossary.mjs
 */
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { dirname, join } from "node:path";

const here = dirname(fileURLToPath(import.meta.url));
const web = join(here, "..");
const localeDir = join(web, "src", "locales");

const glossary = JSON.parse(readFileSync(join(web, "src", "lib", "i18n", "glossary.json"), "utf8"));
const LOCALES = ["en", "uz", "ru", "uz-Cyrl"];

const corpora = new Map(
  LOCALES.map((locale) => [locale, JSON.parse(readFileSync(join(localeDir, `${locale}.json`), "utf8"))]),
);

/*
 * The three-synonyms defect this script exists to catch (ux_audit_p2) was not
 * confined to locale-JSON keys: src/lib/workspace-copy.ts carries its own
 * per-locale copy blocks as inline TS object literals, and its `priority`
 * field named the SAME assigned-patient-cohort concept as `assigned` with a
 * different root word per non-English locale (ru "Прикреплённые" vs
 * "Назначенные", uz/uz-Cyrl "Biriktirilgan"/"Бириктирилган" vs
 * "Tayinlangan"/"Тайинланган") — a locale JSON-only scan can never see this,
 * so it passed while the reported split remained. `priority` is
 * doctorTodayCopy.priority, read only by src/components/uz/doctor-today.tsx
 * (the Today-page PanelHeader title) — it is Today-page copy, NOT Patients-
 * page copy (doctor-patients.tsx never reads it), even though it names the
 * same doctor-assigned-patient-cohort concept the Patients page also names.
 * Extracted here as a synthetic "key" injected into the relevant glossary
 * group's corpus so the same shared-root-term check covers it.
 *
 * doctor-inbox-gate.tsx's inboxCopy.body (rendered on the populated Inbox
 * view, src/components/doctor-inbox-gate.tsx) carried the same split and is
 * extracted the same way — it uses single-quoted keys/values and an
 * unquoted `uz` block, unlike workspace-copy.ts's double-quoted style, so
 * extractPerLocaleField() below accepts either quote style.
 *
 * doctor-monitoring-gate.tsx (COPY.assigned, the Monitoring column header)
 * and patient-chart-gate.tsx (selectCopy.roster, the chart patient picker)
 * carried the same split ("Закреплённые"/"Прикреплённые",
 * "Biriktirilgan"/"Бириктирилган") and were corrected at integration; they
 * are scanned here so the split cannot return on either screen.
 */
const INLINE_SOURCES = [
  {
    file: "src/lib/workspace-copy.ts",
    field: "priority",
    intoGroup: "assignedPatients",
    syntheticKey: "workspace-copy.ts:priority",
  },
  {
    file: "src/components/doctor-inbox-gate.tsx",
    field: "body",
    intoGroup: "assignedPatients",
    syntheticKey: "doctor-inbox-gate.tsx:inboxCopy.body",
  },
  {
    file: "src/lib/monitoring-copy.ts",
    field: "assigned",
    intoGroup: "assignedPatients",
    syntheticKey: "monitoring-copy.ts:assigned",
  },
  {
    file: "src/components/patient-chart-gate.tsx",
    field: "roster",
    intoGroup: "assignedPatients",
    syntheticKey: "patient-chart-gate.tsx:selectCopy.roster",
  },
];

/** Pulls `<field>: "<value>"` or `<field>: '<value>'` out of each locale's
 * `<locale>: { ... }` (or `'<locale>': { ... }` / `"<locale>": { ... }`)
 * block, tolerating either quote style used by the source file. */
function extractPerLocaleField(source, field) {
  const out = {};
  for (const locale of LOCALES) {
    const blockKeyVariants =
      locale === "uz-Cyrl" ? [`"uz-Cyrl"`, `'uz-Cyrl'`] : [locale, `"${locale}"`, `'${locale}'`];
    let blockStart = -1;
    let matchedKey = "";
    for (const candidate of blockKeyVariants) {
      const idx = source.indexOf(`${candidate}: {`);
      if (idx !== -1) {
        blockStart = idx;
        matchedKey = candidate;
        break;
      }
    }
    let block;
    if (blockStart !== -1) {
      // Blocks are siblings at one nesting level; the next top-level `<key>: {`
      // (or the closing `} as const;` / `};`) bounds this one.
      const rest = source.slice(blockStart + matchedKey.length + 3);
      const nextBlock = rest.search(/\n {2}(?:"uz-Cyrl"|'uz-Cyrl'|en|uz|ru): \{/);
      const blockEnd = nextBlock === -1 ? rest.search(/\n\}(?: as const)?;/) : nextBlock;
      block = blockEnd === -1 ? rest : rest.slice(0, blockEnd);
    } else {
      // One top-level `const <locale>[: Type] = {` per language
      // (monitoring-copy.ts), bounded by the next top-level declaration.
      const name = locale === "uz-Cyrl" ? "uzCyrl" : locale;
      const declaration = new RegExp(`\\nconst ${name}(?:: [\\w<>, ]+)? = \\{`).exec(source);
      if (!declaration) continue;
      const rest = source.slice(declaration.index + declaration[0].length);
      const blockEnd = rest.search(/\n(?:const|export) /);
      block = blockEnd === -1 ? rest : rest.slice(0, blockEnd);
    }
    const match = block.match(new RegExp(`${field}: (?:"([^"]*)"|'([^']*)')`));
    if (match) out[locale] = match[1] ?? match[2];
  }
  return out;
}

for (const { file, field, intoGroup, syntheticKey } of INLINE_SOURCES) {
  const source = readFileSync(join(web, file), "utf8");
  const values = extractPerLocaleField(source, field);
  for (const locale of LOCALES) {
    if (!(locale in values)) continue;
    corpora.get(locale)[syntheticKey] = values[locale];
  }
  glossary[intoGroup].keys.push(syntheticKey);
}

/** Significant words: >=4 letters (Latin or Cyrillic), lower-cased. */
function terms(value) {
  return new Set((String(value ?? "").toLowerCase().match(/[a-zʻʼЀ-ӿ]{4,}/gu) ?? []));
}

const problems = [];

for (const [concept, group] of Object.entries(glossary)) {
  const keys = group.keys ?? [];
  if (keys.length < 2) continue;
  for (const locale of LOCALES) {
    const corpus = corpora.get(locale);
    const values = keys.map((key) => ({ key, value: corpus[key] }));
    const missing = values.filter((v) => typeof v.value !== "string" || !v.value.trim());
    if (missing.length) {
      problems.push(
        `${concept} (${locale}): missing/empty value for ${missing.map((m) => m.key).join(", ")}`,
      );
      continue;
    }
    const termSets = values.map((v) => ({ key: v.key, terms: terms(v.value) }));
    // Every key must share at least one term with EVERY other key in the group.
    for (let i = 0; i < termSets.length; i += 1) {
      for (let j = i + 1; j < termSets.length; j += 1) {
        const a = termSets[i];
        const b = termSets[j];
        const shared = [...a.terms].some((word) => b.terms.has(word));
        if (!shared) {
          problems.push(
            `${concept} (${locale}): "${a.key}" (${JSON.stringify(corpus[a.key])}) and ` +
              `"${b.key}" (${JSON.stringify(corpus[b.key])}) share no root term — ` +
              `a reader cannot tell these name the same concept.`,
          );
        }
      }
    }
  }
}

/*
 * ONE ROOT PER CONCEPT ACROSS A WHOLE SURFACE (Astra NEW-5, live f14396c): ru named the doctor's PLAN APPROVAL
 * «Утверждение» in 86 plan strings and «Одобрение» in 8 (held line, bar, edit notices, critical-safety
 * confirmation, refusal copy), because the group check above only compares keys someone listed. This rule needs no
 * list of keys: on the plan surface (every plan / critical-safety locale key and every plan copy module or plan
 * component) the plan-approval concept never uses the other root. A key naming ANOTHER concept with that root (the
 * library video's clinical review) is declared here with its reason.
 */
const PLAN_SURFACE_KEY = /^(plan|criticalSafety)/;
const PLAN_APPROVAL_FORBIDDEN = { ru: ["одобр"] };
const OTHER_CONCEPT_KEYS = new Set([
  "planVideoApprovedNotDelivered", // the library video's clinical review, not the plan approval
]);
const { readdirSync } = await import("node:fs");
const planFiles = [
  ...readdirSync(join(web, "src", "lib")).filter((f) => /^plan-.*\.ts$/.test(f)).map((f) => `src/lib/${f}`),
  ...readdirSync(join(web, "src", "components")).filter((f) => /^doctor-plans?-.*\.tsx$/.test(f)).map((f) => `src/components/${f}`),
  ...readdirSync(join(web, "src", "components", "uz")).filter((f) => /^plan-.*\.tsx$/.test(f)).map((f) => `src/components/uz/${f}`),
];
for (const [locale, roots] of Object.entries(PLAN_APPROVAL_FORBIDDEN)) {
  const corpus = corpora.get(locale);
  for (const [key, value] of Object.entries(corpus)) {
    if (!PLAN_SURFACE_KEY.test(key) || OTHER_CONCEPT_KEYS.has(key) || typeof value !== "string") continue;
    for (const root of roots) {
      if (value.toLowerCase().includes(root)) {
        problems.push(`planApproval (${locale}): "${key}" uses «${root}…»: ${JSON.stringify(value)}`);
      }
    }
  }
  for (const file of planFiles) {
    readFileSync(join(web, file), "utf8").split(String.fromCharCode(10)).forEach((line, index) => {
      for (const root of roots) {
        if (line.toLowerCase().includes(root)) problems.push(`planApproval (${locale}): ${file}:${index + 1} uses «${root}…»`);
      }
    });
  }
}

if (problems.length) {
  console.error(`Terminology glossary failed (${problems.length}):\n`);
  for (const p of problems) console.error("  - " + p);
  console.error(
    "\n  Edit the LOCALE JSON values (src/locales/*.json) so every key in the group " +
      "uses the same root word for the concept described in src/lib/i18n/glossary.json.",
  );
  process.exit(1);
}

const groupCount = Object.keys(glossary).length;
console.log(
  `✓ terminology glossary: ${groupCount} concept(s) x ${LOCALES.length} locales, ` +
    "no divergent translations of the same term",
);
