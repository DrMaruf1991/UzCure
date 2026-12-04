// Copies the product's own four-language headline copy for findings, escalation reasons, verdicts and
// case-fact categories out of myrehab-frontend (read only) into src/i18n/frontend-copy.json.
//
//   node scripts/import-frontend-copy.mjs [path-to-myrehab-frontend]
//
// The preview must say what the product says, so these strings are imported, never rewritten here.
// The output records the frontend commit it was read from.
import { execFileSync } from "node:child_process";
import { readFileSync, writeFileSync } from "node:fs";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";

const here = dirname(fileURLToPath(import.meta.url));
const frontend = resolve(process.argv[2] ?? "D:/NewMyRehab/myrehab-frontend");
const web = join(frontend, "apps", "web");
const locales = { en: "en", ru: "ru", uz: "uz", "uz-Cyrl": "uz-Cyrl" };

const read = (path) => readFileSync(join(web, path), "utf8");
const commit = execFileSync("git", ["-C", frontend, "rev-parse", "HEAD"], { encoding: "utf8" }).trim();

// code -> [locale key, english fallback], parsed from the frontend's own tables.
function table(source, name) {
  const start = source.indexOf(`const ${name}`);
  if (start < 0) throw new Error(`${name} not found`);
  const body = source.slice(start, source.indexOf("};", start));
  const out = {};
  for (const match of body.matchAll(/^\s*([A-Za-z_]+):\s*\[\s*['"]([^'"]+)['"],\s*['"]([^'"]*)['"]/gm)) {
    out[match[1]] = [match[2], match[3]];
  }
  return out;
}

const escalations = table(read("src/lib/plan-escalations.ts"), "ESCALATION_COPY");
const verdicts = table(read("src/lib/plan-escalations.ts"), "VERDICT_COPY");
const factSource = read("src/lib/fact-categories.ts");
const factStart = factSource.indexOf("FACT_CATEGORY_LABELS");
const factBody = factSource.slice(factStart, factSource.indexOf("};", factStart));
const facts = {};
for (const match of factBody.matchAll(/^\s*([a-z_]+):\s*\[\s*"([^"]+)",\s*"([^"]*)"\]/gm)) facts[match[1]] = [match[2], match[3]];
const otherFacts = /OTHER_FACTS[^=]*=\s*\["([^"]+)",\s*"([^"]+)"\]/.exec(factSource);

const wanted = new Set([
  ...Object.values(escalations).map(([key]) => key),
  ...Object.values(verdicts).map(([key]) => key),
  ...Object.values(facts).map(([key]) => key),
  otherFacts[1],
]);
const messages = {};
for (const [locale, file] of Object.entries(locales)) {
  const bundle = JSON.parse(read(`src/locales/${file}.json`));
  messages[locale] = {};
  for (const [key, value] of Object.entries(bundle)) {
    if (key.startsWith("finding.") || wanted.has(key)) messages[locale][key] = value;
  }
}

const output = {
  source: { repository: "myrehab-frontend", commit, files: ["apps/web/src/locales/*.json", "apps/web/src/lib/plan-escalations.ts", "apps/web/src/lib/fact-categories.ts"] },
  escalation: escalations,
  verdict: verdicts,
  factCategory: facts,
  otherFacts: [otherFacts[1], otherFacts[2]],
  messages,
};
const target = join(here, "..", "src", "i18n", "frontend-copy.json");
writeFileSync(target, JSON.stringify(output, null, 1) + "\n", "utf8");
console.log(`frontend-copy.json: ${Object.keys(messages.en).length} keys x 4 locales from ${commit.slice(0, 12)}`);
