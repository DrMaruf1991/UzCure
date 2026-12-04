/* NO TECHNICAL STOP IS SHOWN AS A VERDICT ABOUT THE PATIENT.
   The engine's doctor drafts for a cause in the service (an unusable model
   answer, a limit, a fault, an outage, a source-permission hold) were stamped
   `insufficient_information`, which every verdict table here worded as
   "Insufficient information" - a claim about the patient (staging job
   05d9d0e9, 2026-10-09). The engine now states `technical_interruption`
   (Verdict.server_owned). This pins:
   (1) src/lib/plan-verdicts.ts lists exactly the served vocabulary
       (JobStatusResponse.verdict in the pinned contract snapshot);
   (2) the technical verdict has its own words in four languages, never the
       patient-information words;
   (3) the actual plan workspace shows those words for a technical draft and
       treats it as withheld, in four languages.
   Every verdict table is typed Record<PlanVerdict, ...>, so a missing entry
   fails typecheck. Run: node scripts/test-plan-verdict-vocabulary.cjs */
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const React = require('react');
const { renderToStaticMarkup } = require('react-dom/server');
const { createLoader, i18nOverride, dictionaries, html$, runner, root } = require('./support/tsx-harness.cjs');

const state = { lang: 'en' };
const loader = createLoader({
  '@/lib/i18n': i18nOverride(state),
  'next/navigation': { useRouter: () => ({ push() {}, replace() {}, refresh() {} }), useSearchParams: () => new URLSearchParams(), usePathname: () => '/' },
}, { window: { location: { hash: '#all', pathname: '/', search: '' }, matchMedia: () => ({ matches: false }) } });
const { check, finish } = runner('no technical stop is a verdict about the patient');
const { PLAN_VERDICTS, ABSTAINING_VERDICTS, PATIENT_VERDICTS } = loader.load('src/lib/plan-verdicts.ts');
const { VERDICT_TILE } = loader.load('src/components/uz/plan-review/model.ts');

function servedVerdicts() {
  const schema = JSON.parse(fs.readFileSync(path.join(root, 'contracts/plan-review/1.2.0/plan-review.schema.json'), 'utf8'));
  const found = [];
  (function visit(node, key) {
    if (!node || typeof node !== 'object') return;
    if (key === 'verdict') {
      for (const option of [node, ...(node.anyOf || [])]) if (Array.isArray(option.enum) && option.enum.includes('proceed')) found.push(option.enum);
    }
    for (const [childKey, child] of Object.entries(node)) visit(child, childKey);
  })(schema, '');
  assert.ok(found.length, 'the contract serves a verdict vocabulary');
  return found;
}

check('the web vocabulary is exactly the served verdict vocabulary', () => {
  for (const served of servedVerdicts()) assert.deepEqual([...served].sort(), [...PLAN_VERDICTS].sort());
});
check('a technical stop is withheld (no plan body) and is not a patient verdict', () => {
  assert.ok(ABSTAINING_VERDICTS.has('technical_interruption'));
  assert.ok(!PATIENT_VERDICTS.has('technical_interruption'));
  assert.equal(VERDICT_TILE.technical_interruption.key, 'planVerdictTechnical');
});
for (const lang of Object.keys(dictionaries)) {
  const words = dictionaries[lang];
  check(`${lang}: the technical verdict has its own words, never the patient-information words`, () => {
    assert.ok(words.planVerdictTechnical);
    for (const key of ['planVerdictInsufficient', 'planVerdictContra', 'planAbstainEvidence', 'planVerdictNoEvidence']) {
      assert.notEqual(words.planVerdictTechnical, words[key], key);
    }
  });
}

const fixtures = loader.load('e2e/fixtures/rehab-generation.ts');
const { PlanWorkspace } = loader.load('src/components/uz/plan-workspace.tsx');
const contract = require('../contracts/plan-review/1.2.0/fixtures/jobs/blocker_draft_has_no_plan.json').review;
const draft = {
  ...fixtures.PLAN_RESULT,
  verdict: 'technical_interruption',
  decision: 'caution',
  abstention_reason: 'Generation was held because an evidence source this plan requires is not yet authorized.',
  phases: [],
  is_actionable: false,
  escalation_level: 'escalated',
  escalation_reasons: [{ code: 'generation_draft_awaiting_doctor', count: 1, alert_severity: 'critical' }],
  findings: [{ finding_id: 'd1', code: 'GENERATION_DRAFT_SOURCE_PERMISSION', detail: 'x', detail_language: 'en' }],
};
for (const lang of Object.keys(dictionaries)) {
  state.lang = lang;
  const words = dictionaries[lang];
  const html = renderToStaticMarkup(React.createElement(PlanWorkspace, {
    result: draft, review: contract, canEdit: true, jobId: 'job1', patientId: 42, revision: 0, escalationCodes: draft.escalation_reasons,
  }));
  check(`${lang}: the workspace names a technical draft as technical, never as insufficient information`, () => {
    assert.ok(html.includes(html$(words.planVerdictTechnical)), 'technical verdict words shown');
    assert.ok(!html.includes(html$(words.planVerdictInsufficient)), 'no patient-information verdict');
    assert.ok(html.includes(html$(draft.abstention_reason)), 'the stated reason is shown');
  });
}
state.lang = 'en';
finish();
