/* FE-8 / OM-96 / OM-97, the remainder:
   (b) the 45 literals the hardcoded-copy guard accepted (doctor-preview/*,
       ui-kit/kit-gallery.tsx, doctor-settings.tsx, doctor-session-boundary.tsx)
       are locale keys in all four languages, and the guard's baseline is
       closed: one literal coming back fails `npm run test:hardcoded-copy`.
   (c) the dead code audit-4 F4-08 named: four components no route reaches
       (doctor-conversations, doctor-today-schedule, doctor-work-queue,
       plan-phase-navigator) are deleted and the reachability guard is part of
       `npm run verify`; `clinician_override` (always false, read by nothing on
       the server: it only copies the field into the job payload) is no longer
       sent by the composer.
   (a) is pinned in e2e/progression-phase-contract.spec.ts (pure logic).
   Run: node scripts/test-fe8-remainder.cjs */
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const { spawnSync } = require('node:child_process');
const { dictionaries, root, runner } = require('./support/tsx-harness.cjs');

const { check, finish } = runner('FE-8 remainder: copy in the locales, dead code gone');
const read = (rel) => fs.readFileSync(path.join(root, rel), 'utf8');
const LANGS = ['en', 'ru', 'uz', 'uz-Cyrl'];
const FILES = [
  'src/app/doctor-preview/page.tsx',
  'src/app/doctor-preview/session/page.tsx',
  'src/app/doctor-preview/settings/page.tsx',
  'src/components/doctor-settings.tsx',
  'src/components/doctor-session-boundary.tsx',
  'src/app/ui-kit/kit-gallery.tsx',
];

check('the hardcoded-copy guard passes with an empty baseline', () => {
  assert.deepEqual(JSON.parse(read('scripts/hardcoded-copy-baseline.json')), {});
  const run = spawnSync(process.execPath, ['scripts/check-hardcoded-copy.mjs'], { cwd: root, encoding: 'utf8' });
  assert.equal(run.status, 0, run.stderr || run.stdout);
});

const used = new Set();
const fallbacks = [];
for (const file of FILES) {
  const source = read(file);
  for (const match of source.matchAll(/["']((?:doctorPreview|doctorSettings|doctorSession|uiKit)\.[A-Za-z0-9]+)["']/g)) used.add(match[1]);
  // A key and its English fallback, as a t() call or a [key, fallback] pair.
  for (const match of source.matchAll(/["']((?:doctorPreview|doctorSettings|doctorSession|uiKit)\.[A-Za-z0-9]+)["'],\s*("(?:[^"\\]|\\.)*"|'(?:[^'\\]|\\.)*')/g)) {
    fallbacks.push([file, match[1], match[2].startsWith('"') ? JSON.parse(match[2]) : match[2].slice(1, -1)]);
  }
}
check('the six files read their words from locale keys', () => {
  assert.ok(used.size >= 90, `only ${used.size} keys read`);
});
check('each English fallback is the en locale value itself, so the two cannot drift', () => {
  assert.ok(fallbacks.length >= 90, `only ${fallbacks.length} fallbacks`);
  assert.deepEqual(fallbacks.filter(([, key, text]) => dictionaries.en[key] !== text), []);
});
for (const lang of LANGS) {
  check(`${lang}: every key those files read exists and is worded`, () => {
    const missing = [...used].filter((key) => typeof dictionaries[lang][key] !== 'string' || !dictionaries[lang][key].trim());
    assert.deepEqual(missing, []);
  });
}
check('ru, uz and uz-Cyrl are not the English words (product names aside)', () => {
  const same = {};
  for (const lang of ['ru', 'uz', 'uz-Cyrl']) {
    same[lang] = [...used].filter((key) => key !== 'uiKit.eyebrow' && dictionaries[lang][key] === dictionaries.en[key]);
  }
  assert.deepEqual(same, { ru: [], uz: [], 'uz-Cyrl': [] });
});

const ORPHANS = [
  'src/components/doctor-conversations.tsx',
  'src/components/uz/doctor-today-schedule.tsx',
  'src/components/uz/doctor-work-queue.tsx',
  'src/components/uz/plan-phase-navigator.tsx',
];
check('the four components no route reached are gone', () => {
  assert.deepEqual(ORPHANS.filter((file) => fs.existsSync(path.join(root, file))), []);
});
check('no component is unreachable, and verify runs that guard', () => {
  const run = spawnSync(process.execPath, ['scripts/check-unreachable-components.mjs'], { cwd: root, encoding: 'utf8' });
  assert.equal(run.status, 0, run.stderr || run.stdout);
  assert.deepEqual(JSON.parse(read('scripts/unreachable-components-baseline.json')), []);
  assert.match(JSON.parse(read('package.json')).scripts.verify, /npm run test:unreachable-components/);
});
check('the composer no longer sends clinician_override', () => {
  assert.doesNotMatch(read('src/components/doctor-plans-gate.tsx'), /clinician_override/);
});

finish();
