/**
 * Recurrence barrier for i18n:uz-datestyle-month.
 *
 * formatDateTime()'s Uzbek-Latin month/weekday substitution used to read
 * only `options.month`/`options.weekday`. A caller using `dateStyle`
 * instead (doctor-plans-gate.tsx's "Previous plans" list: `{ dateStyle:
 * 'medium', timeStyle: 'short' }`) always saw both as `undefined` and the
 * Cyrillic-structure formatter output went out untouched — a Latin-script
 * screen showing the Cyrillic month "сен" instead of "Sen".
 *
 * Runs the real function under Node's native TS type-stripping (no bundler,
 * no mocked Intl) and asserts the actual visible month name, so this fails
 * exactly the way a doctor would see it fail.
 *
 * Usage: node --experimental-strip-types scripts/check-uz-datestyle-month.mjs
 */
import assert from 'node:assert/strict';
import { formatDateTime, formatPartialDate } from '../src/lib/i18n/datetime.ts';

const date = new Date('2026-09-10T12:54:00Z');

const cases = [
  {
    label: "dateStyle:'medium' (doctor-plans-gate.tsx's actual call)",
    options: { dateStyle: 'medium', timeStyle: 'short' },
    mustContain: 'Sen',
    mustNotContain: 'сен',
  },
  {
    label: "dateStyle:'full'",
    options: { dateStyle: 'full' },
    mustContain: 'Sentabr',
    mustNotContain: 'Сентябрь',
  },
  {
    label: "dateStyle:'long'",
    options: { dateStyle: 'long' },
    mustContain: 'Sentabr',
    mustNotContain: 'Сентябрь',
  },
  {
    // 'short' is fully numeric in this locale structure; there is no month
    // NAME to get wrong, and asserting only the numeral protects against a
    // future change that starts inserting a name where none belongs.
    label: "dateStyle:'short' stays numeric (no substitution to get wrong)",
    options: { dateStyle: 'short' },
    mustContain: '26',
    mustNotContain: 'Sen',
  },
];

const failures = [];
for (const { label, options, mustContain, mustNotContain } of cases) {
  const rendered = formatDateTime('uz', date, options);
  if (!rendered.includes(mustContain)) {
    failures.push(`${label}: expected to contain "${mustContain}", got "${rendered}"`);
  }
  if (rendered.includes(mustNotContain)) {
    failures.push(`${label}: must not contain "${mustNotContain}" (untranslated Cyrillic leaked through), got "${rendered}"`);
  }
}

try {
  assert.equal(failures.length, 0, failures.join('\n  - '));
} catch {
  console.error('uz dateStyle month/weekday substitution failed:\n  - ' + failures.join('\n  - '));
  process.exit(1);
}

console.log(`✓ uz dateStyle substitution: ${cases.length} dateStyle widths render the correct script`);

/*
 * Recurrence barrier for SR-MYHUB-FE year-only date (grouping-separator
 * regression): formatPartialDate()'s year-only branch must render a bare
 * 4-digit year with NO grouping separator in any of the 4 locales — the
 * default Intl.NumberFormat behaviour (no useGrouping:false) inserts one
 * ("2,022" in en, "2 022" in ru/uz/uz-Cyrl using either a regular space or
 * a narrow no-break space depending on ICU data), which is what the
 * pre-fix code produced by routing the year through the plain number
 * formatter with default options.
 */
const GROUPING_SEPARATORS = [',', ' ', ' ', ' '];
const partialDateFailures = [];
for (const lang of ['en', 'ru', 'uz', 'uz-Cyrl']) {
  const rendered = formatPartialDate(lang, '2022');
  if (rendered !== '2022') {
    partialDateFailures.push(`formatPartialDate(${lang}, '2022') = "${rendered}", expected "2022"`);
  }
  for (const sep of GROUPING_SEPARATORS) {
    if (rendered.includes(sep)) {
      partialDateFailures.push(
        `formatPartialDate(${lang}, '2022') = "${rendered}" contains a grouping separator (U+${sep.codePointAt(0).toString(16).toUpperCase().padStart(4, '0')})`,
      );
    }
  }
}
if (partialDateFailures.length) {
  console.error('formatPartialDate year-only branch failed:\n  - ' + partialDateFailures.join('\n  - '));
  process.exit(1);
}
console.log('✓ formatPartialDate year-only branch: bare year, no grouping separator, in en/ru/uz/uz-Cyrl');
