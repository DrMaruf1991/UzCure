/* EVIDENCE GAPS ARE SHOWN FIRST ON THE DOCTOR'S REVIEW, EACH WITH ITS DECISION
   STATE (owner order 2026-10-09; port of 3ef0f599). When an external evidence
   source is refused or unreadable the engine still generates the plan and
   records each gap on result.evidence_gaps, with a finding the doctor must
   decide before approval. The review layer lists the gaps above the review
   queue, with the server's sentence in the reader's language, the affected
   items and whether the decision is recorded; it never computes readiness.
   Real component rendered in Node, four languages, no network.
   Run: node scripts/test-evidence-gaps-review.cjs */
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const React = require('react');
const { renderToStaticMarkup } = require('react-dom/server');
const { createLoader, dictionaries, runner, root } = require('./support/tsx-harness.cjs');
const { check, finish } = runner('evidence gaps shown first with their decision state');

let gaps = null;
let loadError = null;
try { gaps = createLoader().load('src/components/uz/plan-evidence-gaps.tsx'); } catch (error) { loadError = error; }
const need = () => { if (!gaps) throw loadError || new Error('plan-evidence-gaps.tsx not loadable'); return gaps; };

const result = {
  evidence_gaps: [
    { gap_id: 'gap-1', domain: 'medication_interactions', source: 'external_drug_db', reason: 'refused', affected_items: ['warfarin', 'aspirin'], finding_id: 'f-gap-1' },
    { gap_id: 'gap-2', domain: 'exercise_evidence', source: 'external_guidelines', reason: 'unavailable', affected_items: [], finding_id: 'f-gap-2' },
    { domain: 'no id', source: 'x', reason: 'refused' },
    'not a row',
  ],
  findings: [
    { finding_id: 'f-gap-1', detail: 'Внешние данные о взаимодействиях не получены.', detail_language: 'ru' },
    { finding_id: 'f-gap-2', detail: 'Exercise guideline evidence was not retrieved.', detail_language: 'en' },
  ],
};
const review = { decision_queue: [
  { finding_ids: ['f-gap-1'], current_decision: { dispositions: { 'f-gap-1': 'acknowledged' } } },
  { finding_ids: ['f-gap-2'], current_decision: null },
] };
const render = (lang, props = {}) => renderToStaticMarkup(React.createElement(need().PlanEvidenceGaps, { lang, result, review, onOpen: () => undefined, ...props }));

check('the server rows are read; a row without an id is dropped, never guessed', () => {
  const rows = need().evidenceGapRows(result);
  assert.deepEqual(rows.map(row => row.gap_id), ['gap-1', 'gap-2']);
  assert.deepEqual(rows[0].affected_items, ['warfarin', 'aspirin']);
  assert.equal(rows[0].finding_id, 'f-gap-1');
});
check('no gaps renders nothing', () => {
  assert.equal(render('en', { result: { evidence_gaps: [] } }), '');
  assert.equal(render('en', { result: {} }), '');
});
check('each gap states whether its decision is recorded, from the server queue', () => {
  const html = render('en');
  assert.match(html, /data-gap-count="2"/);
  assert.match(html, /data-evidence-gap="gap-1"[^>]*data-gap-decided="true"/);
  assert.match(html, /data-evidence-gap="gap-2"[^>]*data-gap-decided="false"/);
  assert.match(html, /warfarin, aspirin/);
  assert.match(html, /lang="ru"[^>]*>Внешние данные о взаимодействиях не получены\./);
});
const titles = new Map();
for (const lang of ['en', 'ru', 'uz', 'uz-Cyrl']) {
  check(`${lang}: the gap list is worded in the reader's language`, () => {
    const html = render(lang);
    const title = /id="plan-evidence-gaps-title">([^<]+)</.exec(html)?.[1];
    assert.ok(title, 'title rendered');
    titles.set(lang, title);
    if (lang !== 'en') assert.doesNotMatch(title, /Evidence gaps/);
    assert.ok(dictionaries[lang]['finding.EXTERNAL_EVIDENCE_GAP'], 'finding.EXTERNAL_EVIDENCE_GAP');
  });
}
check('the four titles are four different texts', () => assert.equal(new Set(titles.values()).size, 4));
/* UI-R1 (be877815) superseded "gaps first": a gap a review task decides is
   drawn inside that task's one record (plan-review-tasks FindingTask), and the
   standalone gap list draws only the gaps no task decides (decidedInTasks). */
check('a gap is drawn once: inside its task record, or in the list when no task decides it', () => {
  const workspace = fs.readFileSync(path.join(root, 'src/components/uz/plan-workspace.tsx'), 'utf8');
  const tasks = fs.readFileSync(path.join(root, 'src/components/uz/plan-review-tasks.tsx'), 'utf8');
  assert.match(workspace, /<PlanEvidenceGaps[^>]*decidedInTasks=\{findingIds\}/);
  assert.match(tasks, /data-evidence-gap=\{row\.finding_id\}/);
});
finish();
