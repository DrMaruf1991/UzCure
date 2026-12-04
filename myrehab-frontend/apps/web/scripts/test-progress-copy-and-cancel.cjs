/* FE-8 / OM-96 / OM-97, the parts fixed here:
   (1) one click on Cancel stopped a running generation: DELETE was sent from
       the button itself (plan-generation-progress.tsx). Cancel now asks first,
       in the shared ConfirmDialog, and only the confirmation sends DELETE.
   (2) the clinical stage names lived in a four-language copy table inside
       clinical-progress-stages.ts:28-41 (and its caption and "not performed"),
       outside the locale files the four-language certification reads. They
       are locale keys now: prog.stage.<id>, prog.stage.caption, prog.stage.skipped.
   Run: node scripts/test-progress-copy-and-cancel.cjs */
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const { createLoader, dictionaries, root, runner } = require('./support/tsx-harness.cjs');

const stages = createLoader().load('src/components/uz/clinical-progress-stages.ts');
const { check, finish } = runner('progress copy lives in the locales; Cancel asks first');
const stageSource = fs.readFileSync(path.join(root, 'src/components/uz/clinical-progress-stages.ts'), 'utf8');
const progress = fs.readFileSync(path.join(root, 'src/components/uz/plan-generation-progress.tsx'), 'utf8');
const IDS = ['prepare_case', 'assess_patient_context', 'check_readiness', 'retrieve_evidence', 'match_exercises', 'author_grounded_rehabilitation_plan', 'validate_prescriptions', 'verify_complete_artifact', 'repair_rejected_artifact_paths', 'recheck_repaired_artifact_paths', 'bind_demonstrations', 'prepare_review'];

check('the stage module carries no copy table: no sentence in any language', () => {
  assert.doesNotMatch(stageSource, /[А-Яа-яЎўҚқҒғҲҳ]/, 'no Cyrillic copy');
  assert.doesNotMatch(stageSource, /Klinik|Bemor|tekshirish|bajarilmadi/, 'no Uzbek Latin copy');
  assert.doesNotMatch(stageSource, /LANG_INDEX/);
});
for (const lang of Object.keys(dictionaries)) {
  const words = dictionaries[lang];
  const t = (key, fallback) => words[key] ?? fallback;
  check(`${lang}: every named stage, the caption and "not performed" are worded from the locale file`, () => {
    for (const id of IDS) {
      assert.ok(stages.clinicalStageNamed(id), id);
      assert.ok(words[`prog.stage.${id}`], `prog.stage.${id}`);
      assert.equal(stages.clinicalStageLabel({ id }, t), words[`prog.stage.${id}`]);
    }
    assert.equal(stages.clinicalStageCaption(t), words['prog.stage.caption']);
    assert.equal(stages.clinicalStageSkipped(t), words['prog.stage.skipped']);
  });
  check(`${lang}: the Cancel confirmation is worded`, () => {
    for (const key of ['prog.cancelConfirmTitle', 'prog.cancelConfirmBody', 'prog.cancelConfirm']) assert.ok(words[key], key);
  });
}
check('a stage this build does not name keeps the server\'s own label', () => {
  assert.equal(stages.clinicalStageLabel({ id: 'a_future_stage', label_default: 'Server label' }, () => 'x'), 'Server label');
  assert.equal(stages.clinicalStageLabel({ id: 'a_future_stage' }, () => 'x'), 'a future stage');
});
check('Cancel opens the confirmation; only the confirmation sends DELETE', () => {
  assert.doesNotMatch(progress, /onClick=\{\(\) => void cancel\(\)\}/);
  assert.match(progress, /onClick=\{\(\) => setConfirmingCancel\(true\)\}/);
  assert.match(progress, /<ConfirmDialog[\s\S]*?onConfirm=\{\(\) => \{\s*setConfirmingCancel\(false\);\s*void cancel\(\);/);
});

finish();
