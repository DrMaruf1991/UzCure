/* Synthetic regression cases: no provider calls or patient records. */
const assert = require('node:assert/strict');
const React = require('react');
const { renderToStaticMarkup } = require('react-dom/server');
const { createLoader, i18nOverride, dictionaries, html$, runner } = require('./support/tsx-harness.cjs');
const { check, finish } = runner('review usability roots');
const state = { lang: 'en', editing: false };
let exportClick; let downloaded = null;
class CaptureURL extends URL { static createObjectURL(blob) { downloaded = JSON.parse(blob.parts.join('')); return 'blob:synthetic'; } static revokeObjectURL() {} }
/* The plan screen opens the tab its address names (#overview, #rehab, #safety, #meds, #review). */
const PLAN_LOCATION = { hash: '#review', pathname: '/', search: '' };
/* Every tab of the plan screen, in order: content assertions read the whole plan. */
const everyTab = (draw) => draw();
const loader = createLoader({
  react: real => ({ ...real, useState(initial) { return real.useState(() => { const value = typeof initial === 'function' ? initial() : initial; return state.editing && value instanceof Set ? new Set(['synthetic-open-editor']) : value; }); } }),
  '@/lib/i18n': i18nOverride(state),
  'next/navigation': { useRouter: () => ({}), useSearchParams: () => new URLSearchParams(), usePathname: () => '/' },
  '@/components/uz/primitives': real => ({ ...real, Button: props => { if (props['aria-label'] === dictionaries[state.lang].planSaveCopy) exportClick = props.onClick; return React.createElement(real.Button, props); } }),
}, { window: { location: PLAN_LOCATION }, URL: CaptureURL, Blob: class { constructor(parts) { this.parts = parts; } }, document: { createElement: () => ({ click() {} }) } });
const { PlanWorkspace } = loader.load('src/components/uz/plan-workspace.tsx');
const fixture = require('../contracts/plan-review/1.2.0/fixtures/jobs/decisions_only.json');
function render(overrides = {}) { return everyTab(() => renderToStaticMarkup(React.createElement(PlanWorkspace, { result: fixture.result, review: fixture.review, jobId: fixture.job_id, revision: fixture.edit_count, canEdit: true, lifecycleStatus: 'succeeded', documentLangCode: 'en', ...overrides }))); }
for (const lang of ['en', 'ru', 'uz', 'uz-Cyrl']) {
  check(`${lang}: authored timeline refusal paths are recognized, unknown fields stay unknown`, () => {
    const { refusalDetailLines } = loader.load('src/lib/plan-refusal-details.ts');
    const { REFUSAL_DETAIL_COPY, localizedRefusalCopy } = loader.load('src/lib/plan-refusal-copy.ts');
    const unknown = localizedRefusalCopy(REFUSAL_DETAIL_COPY.unknownField, lang);
    const lines = refusalDetailLines({ paths: ['plan_metadata.total_duration_weeks', 'plan_metadata.total_duration_days', 'phases.0.duration'] }, lang).join(' ');
    assert.ok(!lines.includes(unknown), lines);
    assert.ok(refusalDetailLines({ path: 'unknown_field' }, lang).join(' ').includes(unknown));
  });
  check(`${lang}: exercise editing controls name the full exercise`, () => {
    state.lang = lang;
    const html = render();
    /* UI-R3: a row's edit, move and remove live in one actions menu whose
       button names the full exercise; "Edit exercise" is its first item. */
    const { PLAN_REVIEW_TASKS_COPY } = loader.load('src/lib/plan-review-tasks-copy.ts');
    const name = fixture.result.phases[0].exercises[0].name;
    assert.ok(html.includes(`aria-label="${html$(`${PLAN_REVIEW_TASKS_COPY[lang].actions}: ${name}`)}"`), 'the actions menu names the exercise');
    const expected = { en: 'Edit exercise', ru: 'Изменить упражнение', uz: 'Mashqni tahrirlash', 'uz-Cyrl': 'Машқни таҳрирлаш' };
    assert.equal(dictionaries[lang].planEditExercise, expected[lang]);
    assert.ok(dictionaries[lang].planSaveExercise);
  });
}
check('a finding task record names its own subject and place (UI-R1: one record, no second queue)', () => {
  state.lang = 'en';
  const result = structuredClone(fixture.result);
  result.findings[0].subject = 'Conflicting discharge dates';
  const html = render({ result });
  const task = fixture.review.decision_queue.find(item => item.finding_ids.includes(result.findings[0].finding_id));
  const record = html.split(`data-review-task="${task.id}"`)[1]?.split('</li>')[0] ?? '';
  assert.ok(record.includes('Conflicting discharge dates'), 'the subject is in the task record');
});
check('save-copy button blocks an open unsaved editor', () => {
  state.editing = true;
  const html = render();
  state.editing = false;
  const button = html.match(/<button[^>]*aria-label="Save a copy"[^>]*>/)?.[0];
  assert.match(button || '', /\sdisabled(?:=|\s|>)/);
  downloaded = null; exportClick(); assert.equal(downloaded, null, 'callback also guards open edits');
});
check('actual Save a copy action exports the saved job envelope', () => {
  state.lang = 'en'; state.editing = false; downloaded = null;
  render({ revision: 7 }); exportClick();
  assert.equal(downloaded.job_id, fixture.job_id); assert.equal(downloaded.revision, 7);
  assert.equal(downloaded.approval_status, 'not_approved');
  assert.equal(downloaded.plan.__meta, undefined);
  assert.equal(downloaded.plan.safety_alerts[0].finding_id, fixture.result.safety_alerts[0].finding_id);
});
check('export carries explicit revision, lifecycle, language and safe clinical provenance', () => {
  const { planCopyEnvelope } = loader.load('src/lib/plan-copy.ts');
  const result = { phases: [], claim_provenance: [{ claim: 'synthetic' }], __meta: { secret: 'operator' } };
  const base = { result, jobId: 'synthetic', revision: 3, lifecycleStatus: 'succeeded', language: 'en', exportedAt: '2026-10-07T00:00:00Z' };
  const copy = planCopyEnvelope(base);
  assert.equal(copy.schema_version, 'uzcure-plan-copy/1.0.0');
  assert.equal(copy.job_id, 'synthetic'); assert.equal(copy.revision, 3);
  assert.equal(copy.approval_status, 'not_approved'); assert.equal(copy.clinical_language, 'en');
  assert.equal(copy.delivery_notice, 'Draft — not for patient delivery.');
  assert.equal(copy.plan.__meta, undefined); assert.deepEqual(copy.plan.claim_provenance, result.claim_provenance);
  assert.equal(planCopyEnvelope({ ...base, lifecycleStatus: 'approved' }).approval_status, 'approved');
  assert.notEqual(planCopyEnvelope({ ...base, lifecycleStatus: 'superseded' }).approval_status, 'approved');
  assert.equal(planCopyEnvelope({ ...base, lifecycleStatus: null }).approval_status, 'unknown');
  assert.equal(planCopyEnvelope({ ...base, revision: null }).revision, null);
});
/* uniqueFindingLocations was deleted with the client findings list (UI-R1,
   be877815); test-plan-review-navigation.mjs guards that deletion. */
check('drug-label coverage links only to evidence, never a medication row', () => {
  const { resolvePlanFindingTarget } = loader.load('src/lib/plan-finding-target.ts');
  const { findingLocation } = loader.load('src/components/uz/plan-review/model.ts');
  for (const lang of ['en', 'ru', 'uz', 'uz-Cyrl']) {
    const target = resolvePlanFindingTarget('drug_label_coverage:query id:any:0', { claim_provenance: [] });
    assert.equal(target?.sectionId, 'claims'); assert.equal(target.itemPath, null);
    assert.equal(findingLocation(key => dictionaries[lang][key], 'drug_label_coverage:query id:any:0').named, dictionaries[lang].planEvidenceTitle);
    for (const code of ['DRUG_LABEL_NOT_IN_EVIDENCE_PACK', 'DRUG_LABEL_SECTION_UNAVAILABLE']) assert.ok(dictionaries[lang][`finding.${code}`]);
  }
});
check('acute integrity conflict is visible without erasing clinical reason or server task', () => {
  const { PlanSafetyReview } = loader.load('src/components/uz/plan-safety-review.tsx');
  const job = require('../contracts/plan-review/1.2.0/fixtures/jobs/acute_review_open.json');
  const result = structuredClone(job.result);
  result.__meta.artifact.safety_review.integrity_codes = ['ACUTE_FINDING_CONFLICTS_WITH_STATUS'];
  result.__meta.artifact.safety_review.reason = 'Synthetic original reason';
  for (const lang of ['en', 'ru', 'uz', 'uz-Cyrl']) {
    state.lang = lang;
    const html = renderToStaticMarkup(React.createElement(PlanSafetyReview, { result, review: job.review, editable: true, busy: false, onDecide: async () => false }));
    assert.ok(html.includes(dictionaries[lang].planAcuteFindingConflict));
    assert.ok(html.includes('Synthetic original reason'));
    assert.ok(html.includes('data-acute-decision-form'));
  }
});
check('submission deadline expiry has an explicit localized terminal explanation', () => {
  const { planFailureCopy, planFailureClass } = loader.load('src/lib/plan-failures.ts');
  const copy = planFailureCopy('GENERATION_DEADLINE_EXPIRED');
  assert.equal(copy.key, 'prog.failure.submissionDeadline'); assert.equal(copy.remedy, true);
  assert.equal(planFailureClass(null, 'GENERATION_DEADLINE_EXPIRED'), 'validation');
  for (const lang of ['en', 'ru', 'uz', 'uz-Cyrl']) assert.ok(dictionaries[lang][copy.key]);
});
check('registry-need headline covers a missing decision without inventing a rejected choice', () => {
  const expected = { en: 'The exercise need has a missing or invalid selection decision. Review it before approval.', ru: 'Решение по выбору для этой потребности в упражнении отсутствует или некорректно. Проверьте его перед утверждением.', uz: 'Mashq ehtiyoji boʻyicha tanlov qarori yoʻq yoki notoʻgʻri. Tasdiqlashdan oldin uni tekshiring.', 'uz-Cyrl': 'Машқ эҳтиёжи бўйича танлов қарори йўқ ёки нотўғри. Тасдиқлашдан олдин уни текширинг.' };
  for (const lang of Object.keys(expected)) assert.equal(dictionaries[lang]['finding.REGISTRY_NEED_DECISION_INVALID'], expected[lang]);
});
check('translated views cannot submit edits and master edits quote the content revision', () => {
  const { presentationAllowsEdit, masterEditFields } = loader.load('src/lib/plan-presentation.ts');
  const info = { contract_version: 'clinical_master/1', scope: 'plan_body', master_revision: 'a'.repeat(64), presentation_revision: 'b'.repeat(64), requested_language: 'ru', displayed_language: 'ru', requested_state: 'READY', authority: 'generated', editable: false, available_languages: ['en', 'ru'] };
  const result = { ...fixture.result, __meta: { ...fixture.result.__meta, presentation: info } };
  assert.equal(presentationAllowsEdit(result), false);
  info.displayed_language = 'en'; info.editable = true;
  assert.equal(presentationAllowsEdit(result), true);
  assert.deepEqual(JSON.parse(JSON.stringify(masterEditFields(result))), { edited_language: 'en', expected_master_revision: 'a'.repeat(64) });
  info.contract_version = 'future/2';
  assert.equal(presentationAllowsEdit(result), false);
});
/* Explicit verified English is a public choice; an unavailable requested
   language still never receives a substituted English body. */
check('a non-English request whose language is missing is the localized not-ready state, never the master', () => {
  const info = { contract_version: 'clinical_master/1', scope: 'plan_body', master_revision: 'a'.repeat(64), presentation_revision: 'b'.repeat(64), requested_language: 'ru', displayed_language: 'en', requested_state: 'MISSING', authority: 'generated', editable: true, available_languages: ['en'] };
  for (const lang of ['en', 'ru', 'uz', 'uz-Cyrl']) {
    state.lang = lang;
    const html = render({ result: { ...fixture.result, __meta: { ...fixture.result.__meta, presentation: info } } });
    assert.match(html, /data-plan-not-ready="ru"/, lang);
    assert.ok(html.includes(html$(dictionaries[lang].planNotReadyState_MISSING)), `${lang}: the state is said`);
    assert.doesNotMatch(html, /data-plan-layout="document"/, `${lang}: no plan body`);
    /* Owner order 2026-10-11: no helper text explaining the UI; the edit-language notice is gone. */
    assert.ok(!html.includes(dictionaries[lang].planMasterEditNotice));
  }
});
check('a view asked in a language that is not ready names that view and shows no English body', () => {
  // The generation's requested locale is READY (ru), but the doctor asked for
  // uz-cyrl, which is not; an engine before LANG-2 served the English master.
  const info = { contract_version: 'clinical_master/1', scope: 'plan_body', master_revision: 'a'.repeat(64), presentation_revision: 'b'.repeat(64), requested_language: 'ru', displayed_language: 'en', requested_state: 'READY', requested_view_language: 'uz-cyrl', view_state: 'MISSING', fallback: { requested_language: 'uz-cyrl', displayed_language: 'en', state: 'MISSING', reason: 'not_attempted' }, authority: 'generated', editable: true, available_languages: ['en', 'ru'] };
  for (const lang of ['en', 'ru', 'uz', 'uz-Cyrl']) {
    state.lang = lang;
    const html = render({ requestedPresentationLanguage: 'uz-cyrl', result: { ...fixture.result, __meta: { ...fixture.result.__meta, presentation: info } } });
    assert.match(html, /data-plan-not-ready="uz-cyrl"/, `${lang}: the asked view is named`);
    // OWNER-REQUIREMENTS 1: a ru plan offers its three languages; English is never offered for it.
    for (const code of ['ru', 'uz', 'uz-cyrl']) assert.ok(html.includes(`data-presentation-language="${code}"`), `${lang}: ${code} choice remains visible`);
    assert.ok(!html.includes('data-presentation-language="en"'), `${lang}: English is not offered for a Russian plan`);
    assert.match(html, /data-presentation-language="ru"/, `${lang}: the ready language may be read`);
    assert.ok(!html.includes(dictionaries[lang].planPresentationScope), `${lang}: never presented as the asked translation`);
  }
});
check('masterless edit language selection is explicit and localized in all four interfaces', () => {
  const result = structuredClone(fixture.result);
  delete result.__meta.presentation;
  for (const lang of ['en', 'ru', 'uz', 'uz-Cyrl']) {
    state.lang = lang;
    const html = render({ result });
    assert.match(html, /data-initial-edit-language/);
    assert.ok(html.includes(dictionaries[lang].planInitialEditLanguage));
    assert.match(html, /<option value="" selected="">/);
    for (const code of ['en', 'ru', 'uz', 'uz-cyrl']) assert.ok(html.includes(`value="${code}"`));
  }
});
finish();
