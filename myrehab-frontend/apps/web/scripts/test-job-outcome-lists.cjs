/* S2 (web half) and UI-R6.
   S2: every web list that shows a generation job names it by the persisted
   outcome (engine 79d4fce): a stopped_technical draft is never painted as a
   draft plan awaiting approval (staging 61560468 and bbc6df55,
   staging-probes/S2-web/before.txt), and it is never "the latest plan".
   UI-R6: the plan screen names the patient from the patient record (the
   doctor's roster), never from model-written plan_metadata.patient_name
   ("Not provided" on 4/4 staging plans; staging-probes/UI-R6-web/before.txt).
   Run: node scripts/test-job-outcome-lists.cjs */
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const React = require('react');
const { renderToStaticMarkup } = require('react-dom/server');
const { createLoader, i18nOverride, dictionaries, html$, runner, root } = require('./support/tsx-harness.cjs');
const { check, finish } = runner('lists read the persisted outcome; the patient is the record\'s');
const state = { lang: 'en' };
const loader = createLoader({
  '@/lib/i18n': i18nOverride(state),
  'next/navigation': { useRouter: () => ({ push() {}, replace() {}, refresh() {} }), useSearchParams: () => new URLSearchParams(), usePathname: () => '/' },
}, { window: { location: { hash: '#overview', pathname: '/', search: '' }, matchMedia: () => ({ matches: false }) } });
const { jobLifecycleKey, jobHasPlan } = loader.load('src/lib/job-outcome.ts');

check('the persisted outcome names a settled job; the status names the rest', () => {
  assert.equal(jobLifecycleKey({ status: 'succeeded', outcome: 'stopped_technical' }), 'planOutcome_stopped_technical');
  assert.equal(jobLifecycleKey({ status: 'succeeded', outcome: 'draft_incomplete' }), 'planOutcome_draft_incomplete');
  assert.equal(jobLifecycleKey({ status: 'succeeded', outcome: 'completed_four_language' }), 'planLifecycle_succeeded');
  assert.equal(jobLifecycleKey({ status: 'approved', outcome: 'completed_four_language' }), 'planLifecycle_approved');
  assert.equal(jobLifecycleKey({ status: 'running', outcome: null }), 'planLifecycle_running');
  assert.equal(jobLifecycleKey({ status: 'succeeded', outcome: 'technical_stop' }), 'planLifecycle_succeeded', 'a retired value is not read');
});
check('a technical stop holds no plan', () => {
  assert.equal(jobHasPlan({ status: 'succeeded', outcome: 'stopped_technical' }), false);
  assert.equal(jobHasPlan({ status: 'succeeded', outcome: 'draft_incomplete' }), true);
  assert.equal(jobHasPlan({ status: 'failed', outcome: null }), false);
});
for (const lang of Object.keys(dictionaries)) {
  check(`${lang}: the outcome labels are worded and distinct from a draft awaiting approval`, () => {
    for (const key of ['planOutcome_stopped_technical', 'planOutcome_draft_incomplete']) {
      assert.ok(dictionaries[lang][key], key);
      assert.notEqual(dictionaries[lang][key], dictionaries[lang].planLifecycle_succeeded);
      if (lang !== 'en') assert.notEqual(dictionaries[lang][key], dictionaries.en[key]);
    }
  });
}
check('patient chart and inbox read the persisted outcome through the one function', () => {
  const chart = fs.readFileSync(path.join(root, 'src/components/patient-chart-gate.tsx'), 'utf8');
  assert.match(chart, /from ['"]@\/components\/uz\/patient360\/workspace-tabs['"]/);
  assert.match(chart, /<RehabilitationTab\b[^>]*jobs=\{jobs\}/);
  for (const file of ['src/components/uz/patient360/workspace-tabs.tsx', 'src/components/doctor-inbox-gate.tsx']) {
    assert.match(fs.readFileSync(path.join(root, file), 'utf8'), /jobLifecycleKey\(/, file);
  }
});

const { PlanWorkspace } = loader.load('src/components/uz/plan-workspace.tsx');
const job = JSON.parse(fs.readFileSync(path.join(root, 'e2e/fixtures/release-b-2026-10-11/hip.json'), 'utf8'));
const modelWritten = { ...job.result, plan_metadata: { ...job.result.plan_metadata, patient_name: 'Model Written Name' } };
for (const lang of Object.keys(dictionaries)) {
  state.lang = lang;
  check(`${lang}: the plan names the patient from the record, never plan_metadata`, () => {
    const named = renderToStaticMarkup(React.createElement(PlanWorkspace, { result: modelWritten, review: job.review, revision: 0, patientId: job.patient_id, patientName: 'Record Name' }));
    assert.match(named, /data-plan-patient-source="record"/);
    assert.ok(named.includes('Record Name'));
    assert.ok(!named.includes('Model Written Name'));
    const unknown = renderToStaticMarkup(React.createElement(PlanWorkspace, { result: modelWritten, review: job.review, revision: 0, patientId: job.patient_id }));
    assert.match(unknown, /data-plan-patient-source="record-id"/);
    assert.ok(!unknown.includes('Model Written Name'));
    assert.ok(unknown.includes(html$(String(job.patient_id))));
  });
}
check('the gate reads the roster for every job and hands the record name to the plan screen', () => {
  const gate = fs.readFileSync(path.join(root, 'src/components/doctor-plan-review-gate.tsx'), 'utf8');
  assert.match(gate, /const patientIdForName = job \? job\.patient_id \?\? null : null;/);
  assert.match(gate, /patientName=\{patientName\}/);
  assert.doesNotMatch(gate, /planMeta\.patient_name/);
});
finish();
