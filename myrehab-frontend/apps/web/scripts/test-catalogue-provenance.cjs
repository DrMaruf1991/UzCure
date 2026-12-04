/* Real renderer/content-meter regression for server-owned catalogue metadata. */
const assert = require('node:assert/strict');
const React = require('react');
const { renderToStaticMarkup } = require('react-dom/server');
const { createLoader, i18nOverride, dictionaries, html$, runner } = require('./support/tsx-harness.cjs');
const { check, finish } = runner('catalogue provenance rendering');
const state = { lang: 'en' };
let slot = 0;
const loader = createLoader({
  '@/lib/i18n': i18nOverride(state),
  react: real => ({ ...real, useState(initial) { return real.useState(slot++ === 0 ? true : initial); } }),
}, { window: { location: { origin: 'https://synthetic.example' } } });
const { ExerciseRow } = loader.load('src/components/uz/plan-review/exercise-row.tsx');
const { measurePlanCondition } = loader.load('src/lib/plan-condition.ts');
const source = 'Synthetic catalogue provenance 17';
const base = { name: 'Synthetic movement', instructions: 'Synthetic instructions.', origin: 'registry' };
const draw = (exercise, extra = {}) => {
  slot = 0;
  return renderToStaticMarkup(React.createElement(ExerciseRow, { exercise, path: 'phases.0.exercises.0', ...extra }));
};
for (const language of ['en', 'ru', 'uz', 'uz-Cyrl']) {
  state.lang = language;
  check(`${language}: nested catalogue source survives the real renderer and loss meter`, () => {
    const exercise = { ...base, registry_provenance: { catalogue_evidence_source: source, catalogue_evidence_level: 'A' } };
    const html = draw(exercise);
    assert.ok(html.includes(source));
    assert.ok(html.includes(html$(dictionaries[language].planCatalogGrade)));
    assert.ok(html.includes(html$(dictionaries[language].planCatalogEvidenceNote)));
    const condition = measurePlanCondition({ phases: [{ exercises: [exercise] }] }, html.replace(/<[^>]+>/g, ' '));
    assert.equal(condition.lost.some(row => row.path.endsWith('catalogue_evidence_source')), false);
  });
  for (const nested of [true, false]) {
    check(`${language}: ${nested ? 'nested' : 'historical'} source does not require a grade`, () => {
      const fields = nested ? { registry_provenance: { catalogue_evidence_source: source } } : { evidence_source: source };
      assert.ok(draw({ ...base, ...fields }).includes(source));
    });
  }
  check(`${language}: grade alone remains visible without fabricating a source`, () => {
    const html = draw({ ...base, registry_provenance: { catalogue_evidence_level: 'B' } });
    assert.match(html, /data-catalog-grade/);
    assert.ok(!html.includes(source));
  });
  check(`${language}: recorded provenance survives proposed and unverified status`, () => {
    for (const extra of [{ evidenceUnverified: true }, {}]) {
      const html = draw({ ...base, origin: 'ai_suggested', registry_provenance: { catalogue_evidence_source: source } }, extra);
      assert.ok(html.includes(source));
      assert.ok(html.includes(html$(dictionaries[language].planCatalogEvidenceNote)));
      assert.match(html, /data-catalog/);
    }
  });
}
state.lang = 'en';
check('nested fields take precedence over conflicting historical labels', () => {
  const html = draw({ ...base, evidence_source: 'Obsolete sentinel', evidence_level: 'Z', registry_provenance: { catalogue_evidence_source: source, catalogue_evidence_level: 'A' } });
  assert.ok(html.includes(source));
  assert.ok(!html.includes('Obsolete sentinel'));
});
check('an explicitly empty nested source never resurrects an obsolete flat source', () => {
  const html = draw({ ...base, evidence_source: 'Obsolete sentinel', registry_provenance: { catalogue_evidence_source: '' } });
  assert.ok(!html.includes('Obsolete sentinel'));
});
check('no metadata does not invent catalogue evidence', () => {
  assert.ok(!draw(base).includes('data-catalog-evidence-note'));
});
finish();
