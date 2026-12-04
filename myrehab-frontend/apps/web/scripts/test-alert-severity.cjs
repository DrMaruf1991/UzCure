/* Every safety alert and every acute or emergency finding renders RED (owner
   rule 2026-10-05), an UNCERTAIN acute concern and a drug interaction included.
   Real components rendered in Node (scripts/support/tsx-harness.cjs) in all
   four languages; no network, no build. Run: node scripts/test-alert-severity.cjs */
const assert = require('node:assert/strict');
const React = require('react');
const { renderToStaticMarkup } = require('react-dom/server');
const { createLoader, i18nOverride, dictionaries, runner } = require('./support/tsx-harness.cjs');

const state = { lang: 'en' };
/* The plan screen opens the tab its address names (#safety, #meds, #review). */
const location = { hash: '#overview', pathname: '/', search: '' };
const loader = createLoader({
  '@/lib/i18n': i18nOverride(state),
  'next/navigation': { useRouter: () => ({ push() {}, replace() {}, refresh() {} }), useSearchParams: () => new URLSearchParams(), usePathname: () => '/' },
}, { window: { location, matchMedia: () => ({ matches: false }) } });
const fixtures = loader.load('e2e/fixtures/rehab-generation.ts');
const { PlanWorkspace } = loader.load('src/components/uz/plan-workspace.tsx');
const { PlanSafetyReview } = loader.load('src/components/uz/plan-safety-review.tsx');
const severity = loader.load('src/lib/alert-severity.ts');
const { check, finish } = runner('alert severity renders red');

const uncertainConcern = { rule_id: 'possible_dvt', state: 'UNCERTAIN', currency: 'UNCLEAR', concern: 'Calf swelling, cause not established', required_action: 'Assess for DVT', supporting_evidence: [{ source_quote: 'left calf swollen' }] };
const reviewResult = (review) => ({ __meta: { artifact: { safety_review: review } } });
const renderReview = (record, taskSeverity = 'critical') => {
  const review = structuredClone(require('../contracts/plan-review/1.2.0/fixtures/jobs/acute_review_open.json').review);
  review.decision_queue.find(task => task.kind === 'acute_review').severity = taskSeverity;
  return renderToStaticMarkup(React.createElement(PlanSafetyReview, { result: reviewResult(record), review, editable: false, busy: false, onDecide: async () => true }));
};
const workspace = (overrides, tab = 'safety') => { location.hash = `#${tab}`; return renderToStaticMarkup(React.createElement(PlanWorkspace, { result: { ...fixtures.PLAN_RESULT, ...overrides }, canEdit: false })); };
const attr = (html, name) => [...html.matchAll(new RegExp(`${name}="([^"]*)"`, 'g'))].map((m) => m[1]);

for (const lang of Object.keys(dictionaries)) {
  state.lang = lang;
  check(`${lang}: a contract-declared critical acute concern stays red when legacy alert_severity is absent`, () => {
    const html = renderReview({ state: 'DOCTOR_ATTENTION', reason: 'Calf swelling', concerns: [uncertainConcern] });
    assert.deepEqual(attr(html, 'data-alert-severity'), ['critical']);
    assert.match(html, /border-danger/);
    assert.doesNotMatch(html, /border-warning/);
  });
  check(`${lang}: the server task severity critical is red; attention stays amber`, () => {
    const red = renderReview({ state: 'DOCTOR_ATTENTION', reason: 'x', concerns: [], current_acute_status: 'UNCERTAIN', alert_severity: 'critical' });
    assert.deepEqual(attr(red, 'data-alert-severity'), ['critical']);
    assert.match(red, /border-danger/);
    const amber = renderReview({ state: 'DOCTOR_ATTENTION', reason: 'Conflicting dates', concerns: [], contradictions: ['Two onset dates'], alert_severity: 'attention' }, 'attention');
    assert.deepEqual(attr(amber, 'data-alert-severity'), ['attention']);
    assert.match(amber, /border-warning/);
  });
  check(`${lang}: an acute activation review stays red`, () => {
    const html = renderReview({ state: 'ACUTE_ACTIVATION_REVIEW', reason: 'Chest pain at rest', concerns: [uncertainConcern] });
    assert.match(html, /data-safety-review="ACUTE_ACTIVATION_REVIEW"/);
    assert.match(html, /border-danger/);
    assert.deepEqual(attr(html, 'data-alert-severity'), ['critical']);
  });
  check(`${lang}: every safety alert row is red`, () => {
    const html = workspace({ safety_alerts: [{ alert: 'Chest pain on exertion', detail: 'Stop the session and call the doctor' }, { alert: 'Fall risk', detail: 'Supervised walking only', alert_severity: 'critical' }] });
    const rows = [...html.matchAll(/<div class="([^"]*)" data-safety-alert="([^"]*)"/g)].map((m) => ({ className: m[1], level: m[2] }));
    assert.deepEqual(rows.map((row) => row.level), ['critical', 'critical']);
    for (const row of rows) {
      assert.match(row.className, /border-danger/);
      assert.doesNotMatch(row.className, /border-warning/);
    }
  });
  check(`${lang}: the server task severity is rendered without a locally invented checklist`, () => {
    const job = require('../contracts/plan-review/1.2.0/fixtures/jobs/all_severities.json');
    location.hash = '#review';
    const html = renderToStaticMarkup(React.createElement(PlanWorkspace, { result: job.result, review: job.review, revision: job.edit_count, canEdit: false }));
    /* One record per server task (UI-R1), its kind and severity the server's;
       attribute order within the record's tag is not part of the contract. */
    const attr = (tag, name) => new RegExp(`${name}="([^"]*)"`).exec(tag)?.[1];
    const tags = [...html.matchAll(/<li[^>]*\sdata-review-task="[^"]*"[^>]*>/g)].map(match => match[0]);
    const rows = tags.map(tag => [attr(tag, 'data-review-task'), attr(tag, 'data-review-task-kind'), attr(tag, 'data-review-task-severity')]);
    assert.deepEqual(rows.map(row => row[0]).sort(), job.review.decision_queue.map(task => task.id).sort());
    for (const [id, kind, severity] of rows) {
      const task = job.review.decision_queue.find(item => item.id === id);
      assert.deepEqual([kind, severity], [task.kind, task.severity]);
      const section = html.split(`data-review-task="${id}"`)[1].split('</li>')[0];
      if (severity === 'critical') assert.match(section, /text-danger/);
      if (severity === 'attention') assert.match(section, /text-warning-soft-foreground/);
    }
    assert.doesNotMatch(html, /data-attention-tick=/);
  });
  check(`${lang}: a Caution and a Block interaction are red, an OK one is not an alert`, () => {
    const html = workspace({ drug_interactions: [
      { title: 'Warfarin and ibuprofen', description: 'Bleeding risk during exercise', severity: 'Caution' },
      { title: 'Drug A and drug B', description: 'Do not combine', severity: 'Block' },
      { title: 'Drug C and drug D', description: 'No conflict', severity: 'OK' },
    ] }, 'meds');
    assert.deepEqual(attr(html, 'data-ddi').sort(), ['danger', 'danger', 'neutral']);
    assert.deepEqual([...html.matchAll(/data-alert-severity="([^"]*)" data-ddi=/g)].map((m) => m[1]).sort(), ['critical', 'critical', 'none']);
    assert.doesNotMatch(html, /data-ddi-severity="warning"/);
    // Red for both, still told apart by the mark.
    const marks = [...html.matchAll(/data-ddi-severity="[^"]*"[\s\S]*?data-icon="([^"]+)"/g)].map((m) => m[1]);
    assert.equal(new Set(marks).size, 3);
  });
}

check('the read is the server\'s field first, then a fail-closed placement', () => {
  assert.equal(severity.safetyAlertSeverity({}), 'critical');
  assert.equal(severity.safetyAlertSeverity({ alert_severity: 'attention' }), 'attention');
  assert.equal(severity.interactionSeverity({ severity: 'Caution' }), 'critical');
  assert.equal(severity.interactionSeverity({ severity: 'something new' }), 'critical');
  assert.equal(severity.interactionSeverity({ severity: 'OK' }), 'none');
  assert.equal(severity.interactionSeverity({ severity: 'OK', alert_severity: 'critical' }), 'critical');
  assert.equal(severity.safetyReviewSeverity({ state: 'DOCTOR_ATTENTION', concerns: [] }), 'attention');
  assert.equal(severity.safetyReviewSeverity({ state: 'DOCTOR_ATTENTION', concerns: [], current_acute_status: 'UNCERTAIN' }), 'critical');
  assert.equal(severity.safetyReviewSeverity({ state: 'NORMAL' }), 'none');
});

/* v2 writes each concern's `urgency` (safety_review.py:208) and localizes it
   (safety_review_localization.py:25); no screen read it, so the urgency the
   first call stated for an acute concern was silently lost. */
for (const lang of Object.keys(dictionaries)) {
  state.lang = lang;
  check(`${lang}: an acute concern's stated urgency is printed under its own label`, () => {
    const html = renderReview({ state: 'ACUTE_ACTIVATION_REVIEW', reason: 'x', concerns: [{ ...uncertainConcern, urgency: 'Same-day assessment before any loading' }] });
    assert.match(html, /data-safety-urgency=""/);
    assert.ok(html.includes('Same-day assessment before any loading'));
    assert.ok(dictionaries[lang].planSafetyUrgency, `${lang} planSafetyUrgency`);
    assert.ok(html.includes(dictionaries[lang].planSafetyUrgency));
  });
}
state.lang = 'en';

finish();
