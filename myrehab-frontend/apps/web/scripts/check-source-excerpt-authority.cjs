/* Execute real React components over local fixtures; no network or build. */
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const ts = require('typescript');
const React = require('react');
const { renderToStaticMarkup } = require('react-dom/server');
const root = path.resolve(__dirname, '..');
let language = 'en';
const dictionaries = Object.fromEntries(['en', 'ru', 'uz', 'uz-Cyrl'].map(lang => [lang, JSON.parse(fs.readFileSync(path.join(root, 'src/locales', `${lang}.json`), 'utf8'))]));
const mocks = {
  '@/lib/i18n': { useLanguage: () => ({ lang: language, t: (key, fallback) => dictionaries[language][key] ?? fallback }), fill: (value, args) => value.replace(/\{(\w+)\}/g, (_, key) => args[key] ?? ''), codeText: value => value, pluralKey: key => key },
  '@/components/uz/align': { Tag: props => React.createElement('span', props), RiIcon: () => null },
  '@/components/uz/plan-doc-lang': { Clin: props => React.createElement('span', props) },
  '@/lib/i18n/datetime': { formatDateTime: (_lang, value) => value },
  '@/lib/utils': { cn: (...parts) => parts.filter(Boolean).join(' ') },
  '@/lib/plan-escalations': { formatPlanEscalations: () => [] },
};
const cache = new Map();
function load(file) {
  if (cache.has(file)) return cache.get(file);
  const source = fs.readFileSync(file, 'utf8');
  const code = ts.transpileModule(source, { compilerOptions: { module: ts.ModuleKind.CommonJS, jsx: ts.JsxEmit.ReactJSX, target: ts.ScriptTarget.ES2020 } }).outputText;
  const moduleRecord = { exports: {} };
  const localRequire = name => {
    if (mocks[name]) return mocks[name];
    if (name.startsWith('@/')) {
      const base = path.join(root, 'src', name.slice(2));
      return load(['.ts', '.tsx'].map(ext => base + ext).find(fs.existsSync));
    }
    return require(name);
  };
  vm.runInNewContext(`(function(require,module,exports){${code}\n})`, {}, { filename: file })(localRequire, moduleRecord, moduleRecord.exports);
  cache.set(file, moduleRecord.exports);
  return moduleRecord.exports;
}
const { ClinicalContext } = load(path.join(root, 'src/components/uz/plan-ws-parts.tsx'));
const { unscheduledMedications } = load(path.join(root, 'src/components/uz/plan-review/model.ts'));
const results = [];
function check(name, fn) { try { fn(); results.push({ name, passed: true }); } catch (error) { results.push({ name, passed: false, error: error.message }); } }
const quote = 'At admission the walking test took 29 seconds.';
/* Static markup escapes text: compare a locale string the way React writes it. */
const html$ = (value) => value.replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;').replace(/'/g, '&#x27;');
/* An extracted excerpt exactly as the engine writes it (backend
   fact_authority.py doctor_source_facts): the code and qualifiers are the case
   assessment's unverified reading, under assessment_annotations. */
const excerpt = (annotations, source_quote = quote) => ({ category: 'source_excerpt', source_quote, presence: '', temporality: '', certainty: '', laterality: '', annotation_authority: 'unverified', assessment_annotations: annotations });
for (const lang of Object.keys(dictionaries)) {
  language = lang;
  const copy = dictionaries[lang];
  for (const authority of [undefined, 'unverified']) {
    check(`${lang} ${authority ?? 'legacy'} annotations keep their code and are not verified facts`, () => {
      const html = renderToStaticMarkup(React.createElement(ClinicalContext, { facts: [{ category: 'functional_status', presence: 'absent', temporality: 'historical', certainty: 'uncertain', source_quote: quote, annotation_authority: authority }] }));
      assert.match(html, /data-context-group="functional_status"/);
      assert.match(html, /data-context-authority="unverified"/);
      assert.ok(html.includes(quote));
      assert.ok(html.includes(html$(copy.planCtxInterpretationUnverified)));
      assert.ok(!/data-context-accepted/.test(html));
      assert.ok(!html.includes(copy.planCtxPast));
      assert.ok(!html.includes(copy.planCtxAbsent));
    });
  }
  check(`${lang} an extracted excerpt is shown under the code the assessment gave it, as its reading`, () => {
    const html = renderToStaticMarkup(React.createElement(ClinicalContext, { facts: [excerpt({ category: 'index_condition', presence: 'absent', temporality: 'historical', certainty: 'uncertain', laterality: '' })] }));
    assert.match(html, /data-context-group="index_condition"/);
    assert.ok(!/data-context-group="source_excerpt"/.test(html));
    assert.ok(html.includes(copy.planCtx_diagnosis));
    assert.match(html, /data-context-authority="unverified"/);
    assert.ok(html.includes(html$(copy.planCtxInterpretationUnverified)));
    assert.ok(!/data-context-accepted/.test(html));
    assert.ok(!html.includes(copy.planCtxPast));
    assert.ok(!html.includes(copy.planCtxAbsent));
  });
  check(`${lang} accepted record retains confirmed category and qualifiers`, () => {
    const html = renderToStaticMarkup(React.createElement(ClinicalContext, { facts: [{ category: 'functional_status', source_quote: quote, annotation_authority: 'accepted_record', temporality: 'historical', presence: 'absent' }] }));
    assert.match(html, /data-context-group="functional_status"/);
    assert.match(html, /data-context-authority="accepted_record"/);
    assert.match(html, /data-context-accepted/);
    assert.ok(html.includes(html$(copy.planCtxAcceptedRecord)));
    assert.ok(html.includes(copy.planCtxPast));
    assert.ok(html.includes(copy.planCtxAbsent));
    assert.ok(!/data-context-unverified/.test(html));
  });
  check(`${lang} nested annotations never replace source text`, () => {
    const html = renderToStaticMarkup(React.createElement(ClinicalContext, { facts: [excerpt({ category: 'medication', temporality: 'current', value: 'Invented route' })] }));
    assert.match(html, /data-context-group="medication"/);
    assert.match(html, /data-context-authority="unverified"/);
    assert.ok(html.includes(quote));
    assert.ok(!html.includes('Invented route'));
  });
  check(`${lang} an identifier code is never a group of its own`, () => {
    const html = renderToStaticMarkup(React.createElement(ClinicalContext, { facts: [excerpt({ category: 'identifier' })] }));
    assert.ok(!/data-context-group="identifier"/.test(html));
    assert.match(html, /data-context-group="other"/);
  });
}
check('an unreviewed medication reading is stated as the assessment reading, never as a record', () => {
  for (const authority of [undefined, 'unverified']) {
    const legacy = unscheduledMedications({ case_facts: [{ category: 'medication', source_quote: 'An earlier symptom.', value: 'Paraphrase', annotation_authority: authority }] });
    assert.deepEqual(Array.from(legacy.recorded), []);
    assert.deepEqual(Array.from(legacy.assessed), ['An earlier symptom.']);
  }
  const extracted = unscheduledMedications({ case_facts: [excerpt({ category: 'medication', presence: 'present' }, 'takes metformin 500 mg')] });
  assert.deepEqual(Array.from(extracted.recorded), []);
  assert.deepEqual(Array.from(extracted.assessed), ['takes metformin 500 mg']);
  const accepted = unscheduledMedications({ case_facts: [{ category: 'medication', source_quote: 'Recorded medicine.', annotation_authority: 'accepted_record' }] });
  assert.deepEqual(Array.from(accepted.recorded), ['Recorded medicine.']);
  assert.deepEqual(Array.from(accepted.assessed), []);
});
check('a medicine read as absent or negated lists nothing; a scheduled plan lists the named medicine to compare (FE-1)', () => {
  const absent = unscheduledMedications({ case_facts: [excerpt({ category: 'medication', presence: 'absent' }, 'no longer takes aspirin')] });
  assert.equal(absent.recorded.length + absent.assessed.length, 0);
  const negated = unscheduledMedications({ case_facts: [excerpt({ category: 'medication', presence: 'negated' }, 'no anticoagulant')] });
  assert.equal(negated.recorded.length + negated.assessed.length, 0);
  const scheduled = unscheduledMedications({ medication_schedule: [{ medication: 'Metformin' }], case_facts: [excerpt({ category: 'medication', presence: 'present' }, 'takes metformin 500 mg')] });
  assert.equal(scheduled.scheduled, true);
  assert.deepEqual(Array.from(scheduled.assessed), ['takes metformin 500 mg']);
});
console.log(JSON.stringify({ scope: 'actual React SSR with local fixtures and locale dictionaries; not live browser proof', results }, null, 2));
if (results.some(item => !item.passed)) process.exitCode = 1;
if (process.argv.includes('--chrome')) {
  (async () => {
    const { chromium } = require('playwright');
    const browser = await chromium.launch({ channel: 'chrome', headless: true });
    const records = [];
    try {
      const page = await browser.newPage();
      await page.route('**/*', route => route.abort());
      for (const lang of Object.keys(dictionaries)) {
        language = lang;
        const facts = [
          { category: 'functional_status', source_quote: quote + ' Legacy.', temporality: 'historical', presence: 'absent' },
          excerpt({ category: 'functional_status', temporality: 'historical', presence: 'absent' }, quote + ' New.'),
          { category: 'functional_status', source_quote: quote + ' Accepted.', annotation_authority: 'accepted_record', temporality: 'historical', presence: 'absent' },
        ];
        const html = renderToStaticMarkup(React.createElement(ClinicalContext, { facts }));
        await page.setContent(html);
        assert.equal(await page.locator('[data-context-group]').count(), 1);
        assert.equal(await page.locator('[data-context-authority="unverified"]').count(), 2);
        assert.ok((await page.locator('[data-context-unverified]').innerText()).includes(dictionaries[lang].planCtxInterpretationUnverified));
        for (const row of await page.locator('[data-context-authority="unverified"]').allInnerTexts()) {
          assert.ok(!row.includes(dictionaries[lang].planCtxPast));
          assert.ok(!row.includes(dictionaries[lang].planCtxAbsent));
        }
        assert.deepEqual(await page.locator('q').allTextContents(), facts.map(f => f.source_quote));
        const accepted = await page.locator('[data-context-authority="accepted_record"]').innerText();
        assert.ok(accepted.includes(dictionaries[lang].planCtxAcceptedRecord));
        assert.ok(accepted.includes(dictionaries[lang].planCtxPast));
        records.push({ language: lang, unverified_rows: 2, accepted_rows: 1, verbatim_quotes: 3, passed: true });
      }
      console.log(JSON.stringify({ scope: 'Google Chrome rendering actual component SSR; local fixtures, no app hydration or live deployment', browser: await browser.version(), results: records }, null, 2));
    } finally { await browser.close(); }
  })().catch(error => { console.error(error); process.exitCode = 1; });
}
