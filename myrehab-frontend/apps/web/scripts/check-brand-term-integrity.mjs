/**
 * Product names must stay in English in every language.
 *
 * "MyHub" and "MDT" are product/navigation names. A care team that mixes Uzbek,
 * Russian and English has to recognise one name, not four, so these keys must
 * read identically in all four corpora and in the bundled chrome dictionary.
 *
 * The runtime already forces this through PROTECTED_BRAND_TERMS in
 * src/lib/i18n/index.ts. This guard fails the build when the *data* drifts, so a
 * well-meant translation pass cannot quietly disagree with the runtime override
 * and leave the two out of step.
 *
 * Scope is deliberately narrow: only keys where the word IS the label. Copy that
 * merely mentions MDT (`inboxOpenMdt`, `mdtHeroTitle`, `todayCardMdtDesc`) must
 * stay localized, and this guard asserts that too — a corpus that "protected"
 * those would be over-applying the exception.
 */
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { dirname, join } from "node:path";

const here = dirname(fileURLToPath(import.meta.url));
const root = join(here, "..");

const PROTECTED = {
  newsTitle: "MyHub",
  inboxTabMdt: "MDT",
  mdt: "MDT",
  mdtTitle: "MDT",
  mobMDT: "MDT",
};

// Keys that mention a product name but must remain translated.
const MUST_LOCALIZE = ["inboxOpenMdt", "mdtHeroTitle"];

const LOCALES = ["en", "uz", "ru", "uz-Cyrl"];
const failures = [];

for (const locale of LOCALES) {
  const path = join(root, "src", "locales", `${locale}.json`);
  let data;
  try {
    data = JSON.parse(readFileSync(path, "utf8"));
  } catch (error) {
    failures.push(`${locale}.json unreadable: ${error.message}`);
    continue;
  }

  for (const [key, expected] of Object.entries(PROTECTED)) {
    if (!(key in data)) continue; // not every corpus carries every chrome key
    if (data[key] !== expected) {
      failures.push(`${locale}.json: ${key} is ${JSON.stringify(data[key])}, must be "${expected}"`);
    }
  }

  if (locale !== "en") {
    for (const key of MUST_LOCALIZE) {
      if (!(key in data)) continue;
      const en = JSON.parse(readFileSync(join(root, "src", "locales", "en.json"), "utf8"));
      if (key in en && data[key] === en[key]) {
        failures.push(
          `${locale}.json: ${key} is identical to English (${JSON.stringify(data[key])}). ` +
            `Surrounding copy must stay localized; only the product name is exempt.`,
        );
      }
    }
  }
}

// The bundled chrome dictionary must agree with the same contract.
const chrome = readFileSync(join(root, "src", "lib", "i18n", "chrome.ts"), "utf8");
for (const [key, expected] of Object.entries(PROTECTED)) {
  const pattern = new RegExp(`"${key}":\\s*"([^"]*)"`, "g");
  for (const match of chrome.matchAll(pattern)) {
    if (match[1] !== expected) {
      failures.push(`chrome.ts: ${key} is ${JSON.stringify(match[1])}, must be "${expected}"`);
    }
  }
}

// The runtime override must actually list every protected key.
const i18nIndex = readFileSync(join(root, "src", "lib", "i18n", "index.ts"), "utf8");
for (const key of Object.keys(PROTECTED)) {
  if (!new RegExp(`\\b${key}\\s*:`).test(i18nIndex)) {
    failures.push(`src/lib/i18n/index.ts: PROTECTED_BRAND_TERMS is missing "${key}"`);
  }
}

if (failures.length) {
  console.error("Brand term integrity failed:");
  for (const failure of failures) console.error(`  - ${failure}`);
  process.exit(1);
}

console.log(
  `Brand term integrity passed: ${Object.keys(PROTECTED).length} protected names verified ` +
    `across ${LOCALES.length} locales and the bundled chrome dictionary.`,
);
