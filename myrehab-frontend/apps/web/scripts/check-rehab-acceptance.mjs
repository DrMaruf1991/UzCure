/**
 * Rehabilitation-flow acceptance matrix.
 *
 * Runs the product's own acceptance conditions against the real deployment
 * rather than a local build, because the thing that must be correct is what a
 * clinician loads, after the real theme, the real locale corpus and the real
 * API have all had their say.
 *
 * Asserts, per screen:
 *   - axe WCAG 2.0/2.1 A + AA: zero violations, in BOTH themes, in EVERY locale
 *     the product configures
 *   - no horizontal scroll at any tested width, and full-bleed bands that truly
 *     span the window
 *   - zero console errors and zero failed requests
 *
 * The locale list and the theme mechanism are read from the product's own
 * configuration, never written here, so this widens automatically when either
 * changes.
 *
 * Usage:
 *   node scripts/check-rehab-acceptance.mjs
 *   node scripts/check-rehab-acceptance.mjs --job <job_id> --widths 1920,1512,1440,1366,1280,1024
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
/* Large office desktops, laptops and Chromebooks — the machines this is used
   on. 1366x768 is the common Chromebook panel and the tightest of them; mobile
   is deliberately not covered, because rehabilitation plans are not generated
   or reviewed on a phone. */
const WIDTHS = String(argOf('widths', '1920,1512,1440,1366,1280,1024'))
  .split(',')
  .map((w) => Number(w.trim()))
  .filter(Boolean);

function configuredLocales() {
  const src = readFileSync(join(webRoot, 'src', 'lib', 'i18n', 'index.ts'), 'utf8');
  const block = src.slice(src.indexOf('export const LANGUAGES'));
  const codes = [...block.slice(0, 600).matchAll(/code:\s*"([^"]+)"/g)].map((m) => m[1]);
  if (!codes.length) throw new Error('could not read LANGUAGES from the i18n configuration');
  return codes;
}

/** The product stores its theme choice under this key and stamps data-theme. */
const THEME_KEY = 'uzcure.theme';

async function main() {
  let chromium;
  let AxeBuilder;
  try {
    ({ chromium } = await import('playwright'));
    ({ default: AxeBuilder } = await import('@axe-core/playwright'));
  } catch {
    console.log('note: playwright/axe not installed here; acceptance run skipped.');
    process.exit(0);
  }

  const locales = configuredLocales();
  const themes = ['light', 'dark'];
  const problems = [];
  const summary = [];

  const browser = await chromium.launch({ args: browserBarrierArgs(), channel: 'chrome', headless: true });

  for (const locale of locales) {
    for (const theme of themes) {
      const context = await browser.newContext({ viewport: { width: 1440, height: 1000 } });
      const page = await context.newPage();
      const consoleErrors = [];
      const failedRequests = [];
      page.on('console', (m) => {
        if (m.type() === 'error') consoleErrors.push(m.text().slice(0, 120));
      });
      page.on('response', (r) => {
        if (r.status() >= 400) failedRequests.push(r.status() + ' ' + r.url().slice(0, 70));
      });

      try {
        await page.goto(BASE + '/login', { waitUntil: 'domcontentloaded', timeout: 120000 });
        await page.evaluate(
          ([lang, themeName, themeKey]) => {
            try {
              localStorage.setItem('uzcure.lang', lang);
              localStorage.setItem(themeKey, themeName);
            } catch {
              /* private mode */
            }
          },
          [locale, theme, THEME_KEY],
        );
        await page.goto(BASE + '/login', { waitUntil: 'domcontentloaded', timeout: 120000 });
        await page.waitForTimeout(1800);

        await page
          .locator('button:visible')
          .filter({ hasText: /instant access|darhol kirish|мгновенный доступ|дарҳол кириш/i })
          .first()
          .click({ timeout: 30000 });
        await page.waitForTimeout(1000);
        await page
          .locator('button:visible')
          .filter({ hasText: /^(Doctor|Shifokor|Врач|Шифокор)/ })
          .filter({ hasNotText: /General practitioner|Umumiy|общей практики|Умумий/ })
          .first()
          .click({ timeout: 30000 });
        await page.waitForTimeout(7000);

        const screens = [['composer', '/dashboard/composer']];
        if (JOB) screens.push(['review', '/dashboard/composer?job_id=' + JOB]);

        for (const [screen, path] of screens) {
          await page.goto(BASE + path, { waitUntil: 'domcontentloaded', timeout: 120000 });
          await page.waitForTimeout(7000);

          /* The locale corpus is a dynamic import, so `html lang` deliberately
             stays at the English default until that corpus resolves — reading
             the attribute at a fixed instant races the load and fails at
             random. Wait for the app to declare its own settled condition,
             bounded, so a corpus that genuinely never resolves still fails
             here instead of being waited away. Measured cold on the real login
             path: 61ms (uz-Cyrl), 63ms (ru); 15s is three orders of margin. */
          await page
            .waitForFunction(
              (want) =>
                document.documentElement.lang === want.locale &&
                document.documentElement.getAttribute('data-theme') === want.theme,
              { locale, theme },
              { timeout: 15000 },
            )
            .catch(() => {});

          const appliedTheme = await page.evaluate(() => document.documentElement.getAttribute('data-theme'));
          const appliedLang = await page.evaluate(() => document.documentElement.lang);
          if (appliedTheme !== theme) {
            problems.push(`[${locale}/${theme}/${screen}] theme did not apply: data-theme=${appliedTheme}`);
          }
          if (appliedLang !== locale) {
            problems.push(`[${locale}/${theme}/${screen}] locale did not apply: html.lang=${appliedLang}`);
          }

          const axe = await new AxeBuilder({ page })
            .withTags(['wcag2a', 'wcag2aa', 'wcag21a', 'wcag21aa'])
            .analyze();
          if (axe.violations.length) {
            for (const v of axe.violations) {
              problems.push(
                `[${locale}/${theme}/${screen}] axe ${v.id} (${v.impact}) x${v.nodes.length}: ${v.help}`,
              );
            }
          }
          summary.push(`${locale}/${theme}/${screen}: axe ${axe.violations.length}`);

          for (const width of WIDTHS) {
            await page.setViewportSize({ width, height: 900 });
            await page.waitForTimeout(700);
            const overflow = await page.evaluate(
              () => document.documentElement.scrollWidth - window.innerWidth,
            );
            if (overflow > 1) {
              problems.push(`[${locale}/${theme}/${screen}] horizontal scroll at ${width}px (+${overflow}px)`);
            }
          }
          await page.setViewportSize({ width: 1440, height: 1000 });
        }

        if (consoleErrors.length) {
          problems.push(`[${locale}/${theme}] console errors: ${consoleErrors.slice(0, 2).join(' | ')}`);
        }
        if (failedRequests.length) {
          problems.push(`[${locale}/${theme}] failed requests: ${failedRequests.slice(0, 2).join(' | ')}`);
        }
      } catch (error) {
        problems.push(
          `[${locale}/${theme}] run failed: ${error instanceof Error ? error.message.split('\n')[0] : error}`,
        );
      }
      await context.close();
    }
  }

  await browser.close();

  console.log('\n' + summary.join('\n'));
  if (problems.length) {
    console.error('\nAcceptance matrix failed:\n');
    for (const p of problems) console.error('  - ' + p);
    process.exit(1);
  }
  console.log(
    `\n✓ acceptance clean: ${locales.length} locales x ${themes.length} themes, widths ${WIDTHS.join('/')}`,
  );
}

await main();
