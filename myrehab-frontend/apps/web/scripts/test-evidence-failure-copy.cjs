/* N1: CANDIDATE_TECHNICAL_FAILURE:EVIDENCE_NOT_FOUND was always worded "No
   published evidence matched this case's evidence questions". The engine
   raises the same code when OTHER questions returned evidence and only the
   required ones came back empty (candidate_pipeline._evidence_not_found:
   "although other questions returned evidence"), so the doctor was told
   nothing matched about a case where some evidence did. The record carries no
   structured count (only English prose, never parsed), so the sentence is the
   one that is true in every branch: evidence was not found for ALL of the
   required questions. Run: node scripts/test-evidence-failure-copy.cjs */
const assert = require('node:assert/strict');
const { createLoader, dictionaries, runner } = require('./support/tsx-harness.cjs');

const outcome = createLoader().load('src/components/uz/progression-outcome.ts');
const { check, finish } = runner('evidence failure keeps partial coverage');

check('the code is worded by the partial-coverage sentence', () => {
  const copy = outcome.stopReasonCopy('failed', 'CANDIDATE_TECHNICAL_FAILURE:EVIDENCE_NOT_FOUND');
  assert.equal(copy.key, 'prog.failure.evidenceIncomplete');
  const resolved = outcome.resolveOutcome({ status: 'failed', error_code: 'CANDIDATE_TECHNICAL_FAILURE:EVIDENCE_NOT_FOUND', failure_class: 'validation' });
  assert.equal(resolved.reason.key, 'prog.failure.evidenceIncomplete');
});
for (const lang of Object.keys(dictionaries)) {
  const copy = dictionaries[lang];
  check(`${lang}: the sentence exists, says "not for all", and the "nothing matched" one is retired`, () => {
    const text = copy['prog.failure.evidenceIncomplete'];
    assert.ok(text);
    const notAll = { en: 'not found for all', ru: 'не по всем', uz: 'hammasi uchun ham', 'uz-Cyrl': 'ҳаммаси учун ҳам' }[lang];
    assert.ok(text.includes(notAll), text);
    assert.equal(copy['prog.failure.evidenceNotFound'], undefined);
  });
}

finish();
