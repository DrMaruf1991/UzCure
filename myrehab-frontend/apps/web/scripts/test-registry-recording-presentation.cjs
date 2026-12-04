const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const React = require('react');
const { renderToStaticMarkup } = require('react-dom/server');
const { createLoader, dictionaries, runner, i18nOverride, html$, root } = require('./support/tsx-harness.cjs');
const { check, finish } = runner('registry recording real fixture presentation');
const state = { lang: 'en' };
/* The plan screen opens the tab its address names (#overview, #rehab, #safety, #meds, #review). */
const PLAN_LOCATION = { hash: '#review', pathname: '/', search: '' };
/* Every tab of the plan screen, in order: content assertions read the whole plan. */
// One document already contains the rows and the shared safety disclosure.
const everyTab = (draw) => draw();
const loader = createLoader({
  '@/lib/i18n': i18nOverride(state),
  'next/navigation': { useRouter: () => ({ push() {}, replace() {}, refresh() {} }), useSearchParams: () => new URLSearchParams(), usePathname: () => '/' },
}, { window: { location: PLAN_LOCATION, matchMedia: () => ({ matches: false }) } });
const { PlanWorkspace } = loader.load('src/components/uz/plan-workspace.tsx');
const { registrySafetyRecordingByPath } = loader.load('src/lib/registry-safety-recording.ts');
const { doctorFindingDetail } = loader.load('src/components/uz/plan-review/model.ts');
const { createPlanConditionMeter } = loader.load('src/lib/plan-condition.ts');
const fixture = name => JSON.parse(fs.readFileSync(path.join(root, 'contracts/plan-review/1.2.0/fixtures/jobs', `${name}.json`), 'utf8'));
const render = job => everyTab(() => renderToStaticMarkup(React.createElement(PlanWorkspace, { result: job.result, review: job.review, revision: job.edit_count, canEdit: false, documentLangCode: job.output_language })));
for (const [lang, suffix] of [['en', 'en'], ['ru', 'ru'], ['uz', 'uz'], ['uz-Cyrl', 'uz_cyrl']]) {
  state.lang = lang;
  const job = fixture(`registry_safety_all_kinds_${suffix}`);
  check(`${lang}: actual GET records bind all three registry unknown states to the matching exercises`, () => {
    const map = registrySafetyRecordingByPath(job.result, job.review);
    assert.deepEqual(JSON.parse(JSON.stringify([...map.values()].map(row => row.fields))), [['contraindications', 'precautions'], ['contraindications'], ['precautions']]);
  });
  check(`${lang}: actual workspace shows not-recorded on each row and safety list, without duplicating server detail`, () => {
    const html = render(job);
    assert.equal((html.match(/data-recording-state="not_recorded"/g) ?? []).length, 8);
    /* Each row marks its unknown fields; the safety list states each record once. */
    assert.equal((html.match(/data-registry-safety-row=/g) ?? []).length, 4);
    assert.equal((html.match(/data-registry-safety-record=""/g) ?? []).length, 3);
    assert.ok(html.includes(html$(dictionaries[lang].planRegistryNotRecorded)));
    for (const row of job.result.findings) {
      assert.ok(html.includes(html$(dictionaries[lang][row.message_key])));
      assert.ok(!html.includes(html$(row.detail)), 'locale headline and server explanation must not duplicate');
      /* plan-review/1.2.0 (UI-R9): the finding is an editable note, marked on its own exercise row (server-placed path), never a panel row. */
      const at = row.exercise?.path ?? row.claim_path;
      const exerciseRow = html.split(`data-exercise-path="${at}"`)[1]?.split('data-exercise-path=')[0] ?? '';
      assert.ok(exerciseRow.includes('data-plan-field-marker="note"'), `${row.finding_id} is marked on its exercise row`);
    }
  });
  check(`${lang}: localized registry detail replacement is declared to the real content meter`, () => {
    const html = render(job);
    const worded = new Set(job.result.findings.flatMap((row, index) => !doctorFindingDetail(row.detail, row.code) ? [`findings.${index}.detail`] : []));
    assert.equal(worded.size, 3);
    const condition = createPlanConditionMeter(job.result).measure(html.replace(/<[^>]+>/g, ' '), worded, []);
    assert.equal(condition.lost.filter(row => row.path.startsWith('findings.')).length, 0);
  });
}
state.lang = 'en';
for (const [name, fields] of [['both', 2], ['contraindications', 1], ['precautions', 1]]) {
  check(`single-exercise ${name} fixture preserves the exact missing-field count`, () => {
    const job = fixture(`registry_safety_${name}_not_recorded`);
    const html = render(job);
    assert.equal((html.match(/data-recording-state="not_recorded"/g) ?? []).length, fields * 2);
  });
}
check('absence, recorded, recorded_none and unknown states never become inferred missing metadata', () => {
  const job = fixture('registry_safety_all_kinds_en');
  for (const state of [undefined, 'recorded', 'recorded_none', 'future_state']) {
    for (const binding of job.result.__meta.safety.media_bindings) binding.safety_metadata_recording = { contraindications: state, precautions: state };
    assert.equal(registrySafetyRecordingByPath(job.result, job.review).size, 0);
  }
});
check('mismatched registry identity, nonexistent exercise and duplicate binding paths never misattribute recording state', () => {
  for (const mutate of [
    job => { job.result.__meta.safety.media_bindings[0].registry_id = 'wrong-registry'; },
    job => { job.result.__meta.safety.media_bindings[0].claim_path = 'phases.0.exercises.99'; },
    job => { job.result.__meta.safety.media_bindings.push(structuredClone(job.result.__meta.safety.media_bindings[0])); },
  ]) {
    const job = fixture('registry_safety_all_kinds_en'); mutate(job);
    assert.equal(registrySafetyRecordingByPath(job.result, job.review).has('phases.0.exercises.0'), false);
  }
});
check('doctor-authored safety prose remains visible beside missing registry metadata', () => {
  const job = fixture('registry_safety_all_kinds_en');
  job.result.phases[0].exercises[0].contraindications = 'Doctor contraindication sentinel';
  job.result.phases[0].exercises[0].precautions = 'Doctor precaution sentinel';
  const html = render(job);
  /* UI-R3: the closed row states that the exercise carries a contraindication
     and guidance (opened under the row); the prose itself is the guidance's. */
  const row = html.split('data-exercise-path="phases.0.exercises.0"')[1]?.split('data-exercise-path=')[0] ?? '';
  assert.match(row, /data-guide-count="contraindications"/);
  assert.match(row, /data-guide-count="guidance"/);
  assert.equal((html.match(/data-recording-state="not_recorded"/g) ?? []).length, 8, 'the doctor text never hides the unknown registry metadata');
});
check('unrelated clinical details are never suppressed by the recording presentation', () => {
  assert.equal(doctorFindingDetail('Clinical detail sentinel', 'OTHER_CODE'), 'Clinical detail sentinel');
});
finish();
