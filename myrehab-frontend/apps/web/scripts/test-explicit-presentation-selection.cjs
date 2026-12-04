const assert = require('node:assert/strict');
const { createLoader, runner } = require('./support/tsx-harness.cjs');
const owner = createLoader().load('src/lib/plan-presentation.ts');
const { check, finish } = runner('explicit public presentation selection preserves language and authority');
const languages = ['en', 'ru', 'uz', 'uz-cyrl'];
function presentation(input, output, state = 'READY') {
  return { contract_version: 'clinical_master/1', scope: 'plan_body', master_revision: 'a'.repeat(64),
    presentation_revision: 'b'.repeat(64), requested_language: input, displayed_language: output,
    requested_view_language: output, requested_state: 'READY', view_state: state, authority: 'generated',
    editable: state === 'READY', available_languages: state === 'READY' ? languages : languages.filter(x => x !== output),
    locale_states: Object.fromEntries(languages.map(x => [x, x === output ? state : 'READY'])),
    fallback: null, not_ready: state === 'READY' ? null : { state: 'NOT_READY', language: output, view_state: state, reason: null } };
}
for (const input of languages) for (const output of languages) {
  check(`${input} explicitly selects verified ${output}`, () => {
    assert.equal(owner.presentationNotReady(presentation(input, output), output), null);
  });
  for (const state of ['MISSING','UNVERIFIED','STALE','INVALID']) check(`${input} -> ${output} ${state} withholds`, () => {
    assert.equal(owner.presentationNotReady(presentation(input, output, state), output)?.language, output);
  });
  check(`${input} -> ${output} rejects response language substitution even when metadata claims another intent`, () => {
    const wrong=languages.find(x=>x!==output);
    assert.ok(owner.presentationNotReady(presentation(input, wrong), output));
  });
}
for (const lang of languages) check(`${lang} default is the initial language; silent English fallback is withheld`, () => {
  assert.equal(owner.presentationNotReady(presentation(lang, lang), null), null);
  if (lang!=='en') assert.ok(owner.presentationNotReady(presentation(lang, 'en'), null));
});
check('route aliases normalize without choosing a new language', () => {
  assert.equal(owner.normalizePlanLanguage('uz-Latn'),'uz');
  assert.equal(owner.normalizePlanLanguage('uz-Cyrl'),'uz-cyrl');
  assert.equal(owner.normalizePlanLanguage('invalid'),null);
});
check('malformed declared master and nullable invalid refusal withhold without fabricated hashes', () => {
  for (const raw of [{}, { master_revision:null, presentation_revision:null, view_state:'INVALID', editable:false,
    available_languages:[], not_ready:{ state:'NOT_READY', language:'en', view_state:'INVALID', reason:null } }]) {
    assert.equal(owner.presentationReadProblem({__meta:{presentation:raw}},'en')?.viewState,'INVALID');
  }
});
check('a selected unverified row cannot leak by omitting not_ready', () => {
  const raw=presentation('ru','en','UNVERIFIED'); raw.not_ready=null;
  assert.ok(owner.presentationNotReady(raw,'en'));
});
check('doctor own pending draft remains correctable but is not substituted for another view', () => {
  const raw={...presentation('en','ru','STALE'),authority:'doctor_edit',editable:true,not_ready:null,
    available_languages:[],pending_localized_edit:{language:'ru',paths:['summary']}};
  assert.equal(owner.presentationNotReady(raw,'ru'),null);
  assert.equal(owner.presentationNotReady(raw,null),null);
  assert.ok(owner.presentationNotReady(raw,'en'));
});
for (const wrong of ['ru', 'invalid', null]) check(`contradictory result language ${wrong} withholds a metadata-ready English view`, () => {
  assert.ok(owner.presentationReadProblem({ output_language: wrong, __meta: { presentation: presentation('ru', 'en') } }, 'en'));
});
check('outer job output must agree with the selected presentation', () => {
  const result = { output_language: 'en', __meta: { presentation: presentation('ru', 'en') } };
  assert.ok(owner.presentationReadProblem(result, 'en', 'ru'));
  assert.equal(owner.presentationReadProblem(result, 'en', 'en'), null);
});
finish();
