/**
 * Dates and numbers must go through `formatDateTime`/`formatNumber`.
 *
 * Chrome has no Uzbek Latin calendar data, so a direct `toLocaleString('uz', …)`
 * silently renders "M08 26" instead of a date; a direct call with no locale at
 * all follows the browser rather than the language the doctor chose. Both were
 * measured in the running app. The shared formatter is the only place that
 * knows how to avoid them, so it is the only place allowed to call Intl.
 */
import { readFileSync, globSync } from 'node:fs';

const ALLOWED = new Set(['src/lib/i18n/datetime.ts']);
const BANNED = [
  /\.toLocaleDateString\s*\(/,
  /\.toLocaleTimeString\s*\(/,
  /\.toLocaleString\s*\(/,
  /new\s+Intl\.DateTimeFormat\s*\(/,
  /new\s+Intl\.NumberFormat\s*\(/,
];

const files = globSync('src/**/*.{ts,tsx}', { cwd: process.cwd() })
  .map((f) => f.replaceAll(String.fromCharCode(92), "/"))
  .filter((f) => !ALLOWED.has(f) && !f.includes('.test.'));

const hits = [];
for (const file of files) {
  const lines = readFileSync(file, 'utf8').split(/\r?\n/);
  lines.forEach((line, i) => {
    if (line.trimStart().startsWith('*') || line.trimStart().startsWith('//')) return;
    if (BANNED.some((re) => re.test(line))) hits.push(`${file}:${i + 1}  ${line.trim().slice(0, 96)}`);
  });
}

if (hits.length) {
  console.error(`✗ ${hits.length} direct locale format call(s); use formatDateTime/formatNumber from @/lib/i18n/datetime:\n`);
  hits.forEach((h) => console.error('   ' + h));
  process.exit(1);
}
console.log(`✓ locale formatting: ${files.length} files, all dates and numbers go through the shared formatter`);
