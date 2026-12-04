/* ROOT CG: A NUMBER AND ITS WORDS ARE ONE COUNTED MESSAGE, RENDERED (2026-10-12).
   Measured on e1498120 (uz-Cyrl, ards): the plan head rendered "3 Босқичлар /
   5 Машқлар / 11 Дорилар" (a tile TITLE glued to a number; Uzbek keeps the
   noun singular after a numeral) and "{range}-ҳафталар" rendered
   "2-3-ҳафталар". This renders the real screen and every counted message at
   n = 1, 2, 5, 11, 21 in en, ru, uz and uz-Cyrl:
     1. the plan head's figures, against hand-written expected text (an oracle
        independent of the corpus: a wrong corpus entry fails here too);
     2. every corpus counted family: each language's categories, the number in
        the text, Russian one/few/many by CLDR, no Uzbek plural after the number;
     3. every copy-table counted message (counter(...) and Counted objects):
        the same, per its own language.
   Run: node scripts/test-count-render.cjs (fails on e1498120). */
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const React = require('react');
const { renderToStaticMarkup } = require('react-dom/server');
const { createLoader, i18nOverride, dictionaries, runner, root } = require('./support/tsx-harness.cjs');

const LANGS = ['en', 'ru', 'uz', 'uz-Cyrl'];
const NS = [1, 2, 5, 11, 21];
const state = { lang: 'en' };
const LOCATION = { hash: '#overview', pathname: '/', search: '' };
const loader = createLoader({
  '@/lib/i18n': i18nOverride(state),
  'next/navigation': { useRouter: () => ({ push() {}, replace() {}, refresh() {} }), useSearchParams: () => new URLSearchParams(), usePathname: () => '/' },
}, { window: { location: LOCATION, matchMedia: () => ({ matches: false }) } });
const { check, finish } = runner('every number is rendered with its words by one counted message');
const fixtures = loader.load('e2e/fixtures/rehab-generation.ts');
const { PlanWorkspace } = loader.load('src/components/uz/plan-workspace.tsx');

/* 1. THE PLAN HEAD, against expected text written here by hand. */
const EXPECTED = {
  en: { phases: ['phase', 'phases'], exercises: ['exercise', 'exercises'], medications: ['medication', 'medications'] },
  ru: { phases: ['этап', 'этапа', 'этапов'], exercises: ['упражнение', 'упражнения', 'упражнений'], medications: ['препарат', 'препарата', 'препаратов'] },
  uz: { phases: ['bosqich'], exercises: ['mashq'], medications: ['dori'] },
  'uz-Cyrl': { phases: ['босқич'], exercises: ['машқ'], medications: ['дори'] },
};
const ruForm = (n, [one, few, many]) => (n % 10 === 1 && n % 100 !== 11 ? one : n % 10 >= 2 && n % 10 <= 4 && (n % 100 < 12 || n % 100 > 14) ? few : many);
const expectedWord = (lang, kind, n) => {
  const forms = EXPECTED[lang][kind];
  if (lang === 'ru') return ruForm(n, forms);
  if (lang === 'en') return n === 1 ? forms[0] : forms[1];
  return forms[0];
};
const planWith = (n) => ({
  ...structuredClone(fixtures.PLAN_RESULT),
  phases: Array.from({ length: n }, (_, p) => ({ phase_number: p + 1, phase_name: `Phase ${p + 1}`, duration: '', exercises: p === 0 ? Array.from({ length: n }, (_, e) => ({ name: `Exercise ${e + 1}`, sets: 1, reps: 1 })) : [] })),
  medication_schedule: Array.from({ length: n }, (_, m) => ({ medication: `Medicine ${m + 1}`, dose: '1 tablet', frequency: 'daily' })),
});
const textOf = (html) => html.replace(/<[^>]+>/g, '').replace(/&#x27;/g, "'").replace(/\s+/g, ' ').trim();
for (const lang of LANGS) {
  for (const n of NS) {
    check(`${lang} n=${n}: the plan head says each figure with the noun its number takes`, () => {
      state.lang = lang;
      const html = renderToStaticMarkup(React.createElement(PlanWorkspace, { result: planWith(n), canEdit: false, revision: 0 }));
      const stats = html.split('data-plan-stats=""')[1]?.split('</dl>')[0] ?? '';
      assert.ok(stats, 'the head figures are drawn');
      const figure = (id) => textOf(stats.split(`data-plan-stat="${id}"`)[1]?.split('</dd>')[0]?.replace(/^[^>]*>/, '') ?? '');
      for (const kind of ['phases', 'exercises', 'medications']) {
        assert.equal(figure(kind), `${n} ${expectedWord(lang, kind, n)}`, `${lang} ${kind}`);
      }
    });
  }
}
state.lang = 'en';

/* 2. EVERY CORPUS COUNTED FAMILY. */
/* The one mechanism (lib/i18n/counted.ts); absent before root CG, which fails every check below. */
let mechanism = {};
try { mechanism = loader.load('src/lib/i18n/counted.ts'); } catch { mechanism = {}; }
const missing = () => { throw new Error('lib/i18n/counted.ts: no counted-message mechanism'); };
const { countedText = missing, pluralCategory = missing, REQUIRED_CATEGORIES = { en: [], ru: [], uz: [], 'uz-Cyrl': [] } } = mechanism;
const UZ_PLURAL_AFTER_NUMBER = /\d+(?:[–-]\d+)?(?:[\s\u00a0-]+(?:ta|та))?[\s\u00a0-]+[A-Za-zʻʼЀ-ӿ]+(?:lar|лар)(?![A-Za-zЀ-ӿ])/;
const families = [...new Set(Object.keys(dictionaries.en).filter((key) => /\.(?:one|other)$/.test(key) && String(dictionaries.en[key]).includes('{n}')).map((key) => key.replace(/\.(?:one|other)$/, '')))];
check('the corpus holds counted families (the check is not passing on nothing)', () => { assert.ok(mechanism.countedText, 'mechanism'); assert.ok(families.length >= 40, String(families.length)); });
check('Russian categories follow CLDR at 1, 2, 5, 11, 21', () => {
  assert.deepEqual(NS.map((n) => pluralCategory('ru', n)), ['one', 'few', 'many', 'many', 'one']);
  assert.deepEqual(NS.map((n) => pluralCategory('uz-Cyrl', n)), ['one', 'other', 'other', 'other', 'other']);
  assert.equal(pluralCategory('ru', 1.5), 'other');
});
const renderAll = (label, lang, message) => {
  assert.ok(mechanism.countedText, 'lib/i18n/counted.ts');
  for (const category of REQUIRED_CATEGORIES[lang]) assert.ok(typeof message[category] === 'string' && message[category].trim(), `${label}: ${lang} has ${category}`);
  for (const n of NS) {
    const text = countedText(lang, message, n, { field: 'F', declared: 1, shown: 1, used: 1, visible: 1, done: 1, completed: 1, total: 9, peak: 1, time: '08:00', title: 'T', number: 1, phase: 'P', phases: 'P' });
    /* A category may say its number in words ("once a day"); one written with {n} shows the number. */
    const template = message[pluralCategory(lang, n)] ?? message.other;
    if (template.includes('{n}')) assert.ok(text.includes(String(n)), `${label} ${lang} n=${n}: the number is in "${text}"`);
    assert.doesNotMatch(text, /\{n\}/, `${label} ${lang} n=${n}`);
    if (lang === 'uz' || lang === 'uz-Cyrl') assert.doesNotMatch(text, UZ_PLURAL_AFTER_NUMBER, `${label} ${lang} n=${n}: "${text}"`);
  }
};
for (const lang of LANGS) {
  check(`${lang}: every corpus counted family renders at n = ${NS.join(', ')}`, () => {
    for (const family of families) {
      const message = {};
      for (const category of ['one', 'few', 'many', 'other']) if (dictionaries[lang][`${family}.${category}`]) message[category] = dictionaries[lang][`${family}.${category}`];
      renderAll(family, lang, message);
    }
  });
}

/* 3. EVERY COPY-TABLE COUNTED MESSAGE: counter("lang", {...}) calls, read from the sources. */
const sources = [];
const walk = (dir) => { for (const entry of fs.readdirSync(dir)) { const full = path.join(dir, entry); if (fs.statSync(full).isDirectory()) { if (entry !== 'locales') walk(full); } else if (/\.tsx?$/.test(entry)) sources.push(full); } };
walk(path.join(root, 'src'));
const calls = [];
for (const file of sources) {
  const text = fs.readFileSync(file, 'utf8');
  for (const match of text.matchAll(/\bcounter\(\s*["'](en|ru|uz|uz-Cyrl)["']\s*,\s*\{/g)) {
    /* The object literal, to its closing brace outside quotes ("{n}" sits inside them). */
    let at = match.index + match[0].length;
    let depth = 1;
    let quote = '';
    for (; at < text.length && depth; at += 1) {
      const ch = text[at];
      if (quote) { if (ch === '\\') at += 1; else if (ch === quote) quote = ''; }
      else if (ch === '"' || ch === "'" || ch === '`') quote = ch;
      else if (ch === '{') depth += 1;
      else if (ch === '}') depth -= 1;
    }
    const body = text.slice(match.index + match[0].length, at - 1);
    const message = {};
    for (const part of body.matchAll(/\b(one|few|many|other)\s*:\s*(["'])((?:(?!\2)[^\\]|\\.)*)\2/g)) message[part[1]] = part[3].replace(/\\(["'\\])/g, '$1');
    calls.push({ where: `${path.relative(root, file)}:${text.slice(0, match.index).split('\n').length}`, lang: match[1], message });
  }
}
check('copy tables hold counter() messages (the check is not passing on nothing)', () => { assert.ok(mechanism.counter, 'mechanism'); assert.ok(calls.length >= 60, String(calls.length)); });
check('every counter() message carries its language\'s categories and renders at every n', () => {
  for (const call of calls) renderAll(call.where, call.lang, call.message);
});
/* Counted objects in the plan screen's own copy tables (read by the screen with countedText). */
for (const [file, table] of [['src/lib/plan-screen-copy.ts', 'PLAN_SCREEN_COPY'], ['src/lib/plan-review-tasks-copy.ts', 'PLAN_REVIEW_TASKS_COPY']]) {
  check(`${table}: every Counted entry renders at every n in its language`, () => {
    const copy = loader.load(file)[table];
    let found = 0;
    for (const lang of LANGS) {
      for (const [field, value] of Object.entries(copy[lang])) {
        if (value && typeof value === 'object' && typeof value.other === 'string') { renderAll(`${table}.${lang}.${field}`, lang, value); found += 1; }
      }
    }
    assert.ok(found >= 8, String(found));
  });
}
finish();
