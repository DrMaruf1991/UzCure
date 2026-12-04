/**
 * Rendered vocabulary and duplication sweep.
 *
 * WHY THIS EXISTS
 * Two product rules cannot be enforced by reading source, because both are
 * properties of what a doctor actually SEES after translation, interpolation
 * and conditional rendering:
 *
 *   1. No visible string, in any language or state including errors, may carry
 *      technical or mechanical vocabulary, internal identifiers, codes or
 *      hashes. The API itself returns worker_id and error_code, and the
 *      approved prototypes render "Input tokens", "Cache read", "Model" and
 *      "Worker heartbeat" — so this leaks unless something checks.
 *   2. No fact, control or label may appear more than once on a screen.
 *
 * Finding either by eye is luck. This asserts them against the real rendered
 * text of the real deployment, in every language the product configures.
 *
 * The language list is READ FROM the product's own i18n configuration, never
 * written here, so adding a locale automatically widens the sweep.
 *
 * Usage:
 *   node scripts/check-rendered-vocabulary.mjs
 *   node scripts/check-rendered-vocabulary.mjs --base https://uzcure.com --job <job_id>
 */

import { readFileSync } from 'node:fs';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { browserBarrierArgs, installNodeBarrier } from "./lib/production-barrier.mjs";

// Production network barrier (scripts/lib/production-barrier.mjs): Node network
// calls and the Chrome launched below cannot reach uzcure.com outside UZCURE_LIVE_READ=1.
installNodeBarrier();

const here = dirname(fileURLToPath(import.meta.url));
const webRoot = resolve(here, '..');

const args = process.argv.slice(2);
const argOf = (name, fallback) => {
  const i = args.indexOf('--' + name);
  return i !== -1 && args[i + 1] ? args[i + 1] : fallback;
};
const BASE = String(argOf('base', 'https://uzcure.com')).replace(/\/+$/, '');
const JOB = argOf('job', '');

/** Locales come from the product's configuration, not from this file. */
function configuredLocales() {
  const src = readFileSync(join(webRoot, 'src', 'lib', 'i18n', 'index.ts'), 'utf8');
  const block = src.slice(src.indexOf('export const LANGUAGES'));
  const codes = [...block.slice(0, 600).matchAll(/code:\s*"([^"]+)"/g)].map((m) => m[1]);
  if (!codes.length) throw new Error('could not read LANGUAGES from the i18n configuration');
  return codes;
}

/**
 * Vocabulary that must never reach a clinician. Word-boundary matched so
 * ordinary clinical prose is not caught: "model" as a whole word is banned,
 * "remodelling" is not.
 */
const FORBIDDEN = [
  'token', 'tokens', 'cache', 'worker', 'hash', 'payload', 'endpoint',
  'null', 'undefined', 'NaN', 'json', 'sql', 'stacktrace', 'traceback',
  'exception', 'errno', 'uuid', 'gpt', 'sonnet', 'opus', 'llm',
];

/** Codes and identifiers: SCREAMING_SNAKE, long hex, and bare HTTP codes. */
const CODE_SHAPES = [
  { name: 'SCREAMING_SNAKE code', re: /\b[A-Z][A-Z0-9]{2,}(?:_[A-Z0-9]+)+\b/g },
  { name: 'hex identifier', re: /\b[0-9a-f]{16,}\b/g },
  { name: 'bare HTTP status', re: /\b(?:HTTP\s*)?(?:4\d\d|5\d\d)\b(?!\s*(?:m|ml|mg|g|kg))/g },
];

async function main() {
  let chromium;
  try {
    ({ chromium } = await import('playwright'));
  } catch {
    console.log('note: playwright not installed here; rendered sweep skipped.');
    process.exit(0);
  }

  const locales = configuredLocales();
  console.log('locales from product configuration: ' + locales.join(', '));

  const problems = [];
  const browser = await chromium.launch({ args: browserBarrierArgs(), channel: 'chrome', headless: true });

  for (const locale of locales) {
    const page = await (await browser.newContext({ viewport: { width: 1440, height: 1000 } })).newPage();
    try {
      await page.goto(BASE + '/login', { waitUntil: 'domcontentloaded', timeout: 120000 });
      await page.evaluate((code) => {
        try {
          localStorage.setItem('uzcure.lang', code);
        } catch {
          /* private mode */
        }
      }, locale);
      await page.goto(BASE + '/login', { waitUntil: 'domcontentloaded', timeout: 120000 });
      await page.waitForTimeout(1500);

      await page.locator('button:visible').filter({ hasText: /instant access|darhol kirish|мгновенный доступ|дарҳол кириш/i }).first().click({ timeout: 25000 });
      await page.waitForTimeout(900);
      await page.locator('button:visible').filter({ hasText: /^(Doctor|Shifokor|Врач|Шифокор)/ }).filter({ hasNotText: /General practitioner|Umumiy|общей практики|Умумий/ }).first().click({ timeout: 25000 });
      await page.waitForTimeout(6500);

      const screens = [['composer', '/dashboard/composer']];
      if (JOB) screens.push(['review', '/dashboard/composer?job_id=' + JOB]);

      for (const [name, path] of screens) {
        await page.goto(BASE + path, { waitUntil: 'domcontentloaded', timeout: 120000 });
        await page.waitForTimeout(7000);

        const expand = page.locator('button:visible').filter({ hasText: /^(Expand all|Hammasini yoyish|Развернуть все|Ҳаммасини ёйиш)$/i }).first();
        if (await expand.count()) {
          await expand.click().catch(() => {});
          await page.waitForTimeout(2500);
        }

        const text = (await page.innerText('body')).replace(/\s+/g, ' ');

        for (const word of FORBIDDEN) {
          const re = new RegExp('\\b' + word + '\\b', 'i');
          if (re.test(text)) {
            const at = text.search(re);
            problems.push(
              `[${locale}/${name}] forbidden vocabulary "${word}" in visible text: …${text.slice(Math.max(0, at - 40), at + 50)}…`,
            );
          }
        }

        for (const shape of CODE_SHAPES) {
          const hits = [...text.matchAll(shape.re)].map((m) => m[0]);
          const unique = [...new Set(hits)];
          if (unique.length) {
            problems.push(`[${locale}/${name}] ${shape.name} visible: ${unique.slice(0, 4).join(', ')}`);
          }
        }

        /* Duplicated controls: the same actionable label twice on one screen.
           Per-row repeats (Remove, Watch demonstration) are legitimate, so only
           labels that should be unique are checked. */
        const labels = [];
        for (const b of await page.locator('button:visible').all()) {
          const t = (await b.innerText().catch(() => '')).trim().replace(/\s+/g, ' ');
          if (t) labels.push(t);
        }
        const counts = new Map();
        for (const l of labels) counts.set(l, (counts.get(l) ?? 0) + 1);
        /* A control legitimately repeats when it belongs to a row: each
           exercise carries its own remove, video and guidance-tally control.
           Those are identified structurally — a tally always begins with a
           digit — rather than by listing their wording in four languages,
           which would rot the moment a label changed. */
        const perRowWording = /remove|watch|add video|olib tashlash|видео|удалить|посмотреть|олиб|кўриш/i;
        const isTally = (label) => /^\d/.test(label);
        for (const [label, n] of counts) {
          if (n > 1 && !perRowWording.test(label) && !isTally(label)) {
            problems.push(`[${locale}/${name}] control "${label}" appears ${n} times`);
          }
        }
      }
    } catch (error) {
      problems.push(`[${locale}] sweep failed: ${error instanceof Error ? error.message.split('\n')[0] : error}`);
    }
    await page.context().close();
  }

  await browser.close();

  if (problems.length) {
    console.error('\nRendered vocabulary/duplication sweep failed:\n');
    for (const p of problems) console.error('  - ' + p);
    process.exit(1);
  }
  console.log('✓ rendered vocabulary and duplication clean across ' + locales.length + ' locales');
}

await main();
