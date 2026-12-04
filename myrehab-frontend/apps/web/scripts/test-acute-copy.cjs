/* FE-6 / OM-91: the composer's acute notice said generation "holds if
   rehabilitation is not appropriate", and the stored hold reason told the
   doctor to "resolve the acute problem in the record first". Neither is the
   rule: an acute concern is generated broadly and warned precisely — the
   result names the concern and nothing reaches the patient until the doctor
   records that activation is permitted (ACUTE_ACTIVATION_REVIEW).

   `prog.held.acuteRiskUnresolved` stays reachable ON PURPOSE: it is the
   server's own message_key (candidate_runner.py `acute_risk_unresolved`), the
   deployed API's failure_policy still holds on it, and stored jobs carry it.
   Its words now describe what that run did and what generating again does.
   Run: node scripts/test-acute-copy.cjs */
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const { createLoader, dictionaries, root, runner } = require('./support/tsx-harness.cjs');

const outcome = createLoader().load('src/components/uz/progression-outcome.ts');
const { check, finish } = runner('acute copy states the review, not a hold');
const composer = fs.readFileSync(path.join(root, 'src/components/doctor-plans-gate.tsx'), 'utf8');
const RETIRED = {
  intakeAcuteBody: {
    en: 'The patient record carries an unresolved acute alert. Generation runs the safety check first and holds if rehabilitation is not appropriate.',
  },
  hold: {
    en: 'An acute risk this case raises was not resolved, so no rehabilitation plan was written. Resolve the acute problem in the record first.',
    ru: 'Острый риск, возникающий в этом случае, не был устранён, поэтому план реабилитации не был написан. Сначала устраните острую проблему в записи.',
    uz: 'Bu holatdagi oʻtkir xavf bartaraf etilmagani uchun reabilitatsiya rejasi yozilmadi. Avval yozuvdagi oʻtkir muammoni hal qiling.',
    'uz-Cyrl': 'Бу ҳолатдаги ўткир хавф бартараф этилмагани учун реабилитация режаси ёзилмади. Аввал ёзувдаги ўткир муаммони ҳал қилинг.',
  },
};

check('the composer\'s acute notice reads the review sentence, not the retired hold sentence', () => {
  assert.match(composer, /t\('intakeAcuteReviewBody'/);
  assert.doesNotMatch(composer, /intakeAcuteBody'/);
  assert.ok(!composer.includes(RETIRED.intakeAcuteBody.en));
});
check('a stored acute_risk_unresolved hold is still worded under the server\'s own key', () => {
  assert.equal(outcome.stopReasonCopy('failed', 'CANDIDATE_HELD:acute_risk_unresolved').key, 'prog.held.acuteRiskUnresolved');
  assert.equal(outcome.heldReasonFromEscalation({ status: 'needs_clinician_input', escalation_reasons: [{ code: 'acute_risk_unresolved' }] }).key, 'prog.held.acuteRiskUnresolved');
});
for (const lang of Object.keys(dictionaries)) {
  const copy = dictionaries[lang];
  check(`${lang}: the composer sentence exists and the retired one is gone`, () => {
    assert.ok(copy.intakeAcuteReviewBody);
    assert.equal(copy.intakeAcuteBody, undefined);
  });
  check(`${lang}: the hold sentence is no longer "resolve it first"`, () => {
    assert.ok(copy['prog.held.acuteRiskUnresolved']);
    assert.notEqual(copy['prog.held.acuteRiskUnresolved'], RETIRED.hold[lang]);
  });
  check(`${lang}: both name the activation decision in the words the acute review uses`, () => {
    const decision = { en: 'activation is permitted', ru: 'начало разрешено', uz: 'boshlashga ruxsat berilganini', 'uz-Cyrl': 'бошлашга рухсат берилганини' }[lang];
    assert.ok(copy.intakeAcuteReviewBody.includes(decision), copy.intakeAcuteReviewBody);
    assert.ok(copy['prog.held.acuteRiskUnresolved'].includes(decision), copy['prog.held.acuteRiskUnresolved']);
  });
}
check('en: neither sentence claims generation holds', () => {
  assert.doesNotMatch(dictionaries.en.intakeAcuteReviewBody, /\bholds?\b/i);
  assert.doesNotMatch(dictionaries.en['prog.held.acuteRiskUnresolved'], /\bfirst\b/i);
});

finish();
