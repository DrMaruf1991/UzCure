const assert = require('node:assert/strict');
const React = require('react');
const { renderToStaticMarkup } = require('react-dom/server');
const { createLoader, i18nOverride, runner } = require('./support/tsx-harness.cjs');
const { check, finish } = runner('recorded evidence filtering and source preservation');
const loader = createLoader({ '@/lib/i18n': i18nOverride({ lang: 'en' }) });
const { planEvidenceOf, PlanEvidence } = loader.load('src/components/uz/plan-evidence.tsx');
const { evidenceMatches, recordedEvidenceIds } = loader.load('src/lib/plan-evidence-view.ts');
const rows = Array.from({ length: 95 }, (_, index) => ({
  claim_path: `medication_schedule.${index}.instructions`, claim_text: `Recorded synthetic statement ${index}`,
  grounding_source: index % 2 ? 'patient_context' : 'external_evidence', applicability: 'applicable',
  conflict_status: index % 3 ? 'clear' : 'unchecked', freshness_status: 'unknown',
  evidence_pmids: index === 0 ? ['12345678', 'fdalabel:synthetic-set:7:warnings', 'registry:unfamiliar', '12345678'] : [],
}));
const result = { claim_provenance: rows };
const items = planEvidenceOf(result);
const all = { query: '', source: '', status: '' };
check('all 95 recorded statements survive projection', () => assert.equal(items.length, 95));
check('FDA and unfamiliar recorded IDs survive without becoming PubMed IDs', () => {
  assert.deepEqual([...items[0].sourceIds], ['12345678', 'fdalabel:synthetic-set:7:warnings', 'registry:unfamiliar']);
  assert.deepEqual([...items[0].pmids], ['12345678']);
});
check('IDs reject nonstring values without stringifying objects', () => assert.deepEqual([...recordedEvidenceIds([' 123 ', {}, null, 42, '', '123'])], ['123']));
check('source and status combine, rather than unioning unrelated rows', () => {
  const found = items.filter(item => evidenceMatches(item, { ...all, source: 'external_evidence', status: 'unchecked' }));
  assert.equal(found.length, 16);
  assert.ok(found.every(item => Number(item.claimPath.split('.')[1]) % 6 === 0));
});
check('query searches recorded claim text with case-insensitive terms', () => {
  assert.equal(items.filter(item => evidenceMatches(item, { ...all, query: 'STATEMENT 94' })).length, 1);
});
check('query searches exact recorded path and FDA identifier', () => {
  assert.equal(items.filter(item => evidenceMatches(item, { ...all, query: 'medication_schedule.94.instructions' })).length, 1);
  assert.equal(items.filter(item => evidenceMatches(item, { ...all, query: 'FDALABEL:synthetic-set:7' })).length, 1);
});
check('a no-match search returns no claims, and clear restores all', () => {
  assert.equal(items.filter(item => evidenceMatches(item, { ...all, query: 'absent phrase' })).length, 0);
  assert.equal(items.filter(item => evidenceMatches(item, all)).length, 95);
});
check('filtering changes no statement, provenance or source data', () => {
  const before = JSON.stringify(result);
  items.filter(item => evidenceMatches(item, { ...all, source: 'patient_context' }));
  assert.equal(JSON.stringify(result), before);
});
const html = renderToStaticMarkup(React.createElement(PlanEvidence, { items, language: 'en' }));
check('actual component links only numeric PMID to PubMed', () => {
  assert.ok(html.includes('href="https://pubmed.ncbi.nlm.nih.gov/12345678/"'));
  assert.ok(html.includes('FDA label: <code lang="en">fdalabel:synthetic-set:7:warnings</code>'));
  assert.ok(!html.includes('href="https://pubmed.ncbi.nlm.nih.gov/fdalabel'));
  assert.ok(html.includes('registry:unfamiliar'));
});
check('actual component count describes statements, not sources or verification success', () => {
  assert.ok(html.includes('95 of 95 recorded statements shown'));
  assert.equal((html.match(/data-claim-row=""/g) || []).length, 95);
});
for (const lang of ['en', 'ru', 'uz', 'uz-Cyrl']) {
  check(`${lang}: filtered renderer keeps every claim mounted and printable`, () => {
    const values = ['statement 94', '', '']; let at = 0;
    const filteredLoader = createLoader({
      '@/lib/i18n': i18nOverride({ lang }),
      react: { ...React, useState: () => [values[at++], () => {}] },
    });
    const { PlanEvidence: Filtered } = filteredLoader.load('src/components/uz/plan-evidence.tsx');
    const filtered = renderToStaticMarkup(React.createElement(Filtered, { items, language: 'en' }));
    assert.equal((filtered.match(/data-claim-row=""/g) || []).length, 95);
    assert.equal((filtered.match(/data-evidence-filtered="true"/g) || []).length, 94);
    assert.equal((filtered.match(/print:flex/g) || []).length, 94);
    assert.ok(!/\shidden=""/.test(filtered), 'hidden attribute would suppress print');
    assert.ok(filtered.includes('Recorded synthetic statement 0'));
    assert.ok(filtered.includes('Recorded synthetic statement 94'));
    if (lang !== 'en') assert.ok(!filtered.includes('Clear filters'));
  });
}
check('unknown recorded statuses remain visible, rather than silently discarded', () => {
  const unknownItems = planEvidenceOf({ claim_provenance: [{ ...rows[0], freshness_status: 'not_assessed_by_legacy_engine' }] });
  const output = renderToStaticMarkup(React.createElement(PlanEvidence, { items: unknownItems }));
  assert.ok(output.includes('not_assessed_by_legacy_engine'));
});
finish();
