/* ROOT 4.1 (plan-review/1.2.0, engine 03a0812): THE SERVER PLACES EVERY ROW.
   `findings[i].row = {occurrence_id, path, delivered}` is the row's CURRENT
   path in the plan the screen receives; a queue target is a current path too.
   The client never shifts a path by withheld rows (e1498120 did, through
   lib/finding-path.ts deliveredPath and plan-finding-target.ts
   displayedFindingPath: a target the server had already placed moved again,
   and a finding on a row the doctor reordered linked to its authored index).
   An edit keeps every row's occurrence_id.
   Run: node scripts/test-row-identity.cjs
   Fail-before: run the same file from the e1498120 tree. */
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const React = require('react');
const { renderToStaticMarkup } = require('react-dom/server');
const { createLoader, i18nOverride, runner, root } = require('./support/tsx-harness.cjs');

const LOCATION = { hash: '#review', pathname: '/', search: '' };
const loader = createLoader({
  '@/lib/i18n': i18nOverride({ lang: 'en' }),
  'next/navigation': { useRouter: () => ({ push() {}, replace() {}, refresh() {} }), useSearchParams: () => new URLSearchParams(), usePathname: () => '/' },
}, { window: { location: LOCATION, matchMedia: () => ({ matches: false }) } });
const { PLAN_RESULT } = loader.load('e2e/fixtures/rehab-generation.ts');
const { PlanWorkspace } = loader.load('src/components/uz/plan-workspace.tsx');
const { check, finish } = runner('the server places every plan row; the screen never shifts a path');

const result = structuredClone(PLAN_RESULT);
result.medication_schedule = [
  { medication: 'Synthetic medicine A', dose: '1 tablet', time: 'morning', occurrence_id: 'med-a' },
  { medication: 'Synthetic medicine B', dose: '1 tablet', time: 'evening', occurrence_id: 'med-b' },
];
/* The authored plan had three medicines; the first was withheld, and the
   doctor's edit then moved the authored third to the top. The server says
   where each row is now. */
result.__meta.safety.withheld_paths = ['medication_schedule.0'];
result.__meta.safety.gates = [{ gate: 'content_authority', withheld_content_paths: ['medication_schedule.0'] }];
result.findings = [
  { finding_id: 'moved', claim_path: 'medication_schedule.2.dose', row: { occurrence_id: 'med-a', path: 'medication_schedule.0', delivered: true } },
  { finding_id: 'gone', claim_path: 'medication_schedule.0.dose', row: { occurrence_id: 'med-x', path: null, delivered: false } },
  { finding_id: 'unproven', claim_path: 'medication_schedule.1', row: { occurrence_id: null, path: null, delivered: null } },
].map((row) => ({ ...row, code: 'VERIFICATION_DISSENT', detail: 'Synthetic placement check', gate: 'safety_decision', subject: '' }));
const review = structuredClone(JSON.parse(fs.readFileSync(path.join(root, 'contracts/plan-review/1.2.0/fixtures/jobs/decisions_only.json'), 'utf8')).review);
const task = (id, targets, findingIds, kind = 'finding_group') => ({ id, kind, gate: 'safety_decision', code: 'VERIFICATION_DISSENT', severity: 'attention', outcome: 'DOCTOR_ATTENTION', blocks_approval: true, blocking_reason: 'FINDING_DISPOSITION_MISSING', targets, finding_ids: findingIds, allowed_actions: ['acknowledged', 'amended', 'stopped'], current_decision: null, revision: 0, details: {} });
review.decision_queue = [
  task('finding_group:MOVED', ['medication_schedule.0'], ['moved']),
  task('finding_group:GONE', [], ['gone']),
  task('finding_group:UNPROVEN', [], ['unproven']),
  /* A target the server already placed: medication_schedule.1 is the second row ON SCREEN. */
  task('critical_interaction:TARGET', ['medication_schedule.1'], [], 'critical_interaction'),
];
review.counts = { ...review.counts, total: review.decision_queue.length };
review.revision = 0;
review.readiness.revision = 0;

const html = renderToStaticMarkup(React.createElement(PlanWorkspace, { result, review, revision: 0, canEdit: false, documentLangCode: 'en' }));
const record = (id) => html.split(`data-review-task="${id}"`)[1]?.split('</li>')[0] ?? '';

check('a finding links to the row where the server says it is now (row.path), with its field', () => {
  assert.match(record('finding_group:MOVED'), /data-review-task-show="medication_schedule\.0\.dose"/);
  assert.doesNotMatch(record('finding_group:MOVED'), /data-review-task-show="medication_schedule\.[12]/);
});
check('a queue target is the current path: it is never shifted again by withheld rows', () => {
  /* The link is named by the place it opens: the second medicine on screen. */
  const body = record('critical_interaction:TARGET');
  assert.match(body, /data-review-task-show="medication_schedule\.1"[^>]*>[^<]*· 2</);
});
check('a row the server says is not delivered is named removed, with no link to a neighbour', () => {
  const body = record('finding_group:GONE');
  assert.match(body, /an item removed from the plan/);
  assert.doesNotMatch(body, /data-review-task-show=/);
});
check('a row nothing proves (delivered null) is named, never linked to a guessed index', () => {
  const body = record('finding_group:UNPROVEN');
  assert.doesNotMatch(body, /data-review-task-show=/);
  assert.match(body, /data-review-task-where=/);
});
check('no source file shifts a plan path by withheld rows', () => {
  const offenders = [];
  const walk = (dir) => {
    for (const entry of fs.readdirSync(dir)) {
      const full = path.join(dir, entry);
      if (fs.statSync(full).isDirectory()) walk(full);
      else if (/\.tsx?$/.test(entry)) {
        const text = fs.readFileSync(full, 'utf8');
        if (/deliveredPath|displayedFindingPath|withheldUnits/.test(text)) offenders.push(path.relative(root, full));
      }
    }
  };
  walk(path.join(root, 'src'));
  assert.deepEqual(offenders, []);
});
check('an edited row keeps its occurrence_id (the editor spreads the row it received)', () => {
  const { fromValues } = loader.load('src/components/uz/plan-section-editor.tsx');
  const fields = [{ key: 'medication', label: 'Medication', kind: 'text' }, { key: 'dose', label: 'Dose', kind: 'text' }];
  const saved = fromValues({ medication: 'Synthetic medicine A', dose: '2 tablets' }, fields, result.medication_schedule[0], false);
  assert.equal(saved.occurrence_id, 'med-a');
  assert.equal(saved.dose, '2 tablets');
});
finish();
