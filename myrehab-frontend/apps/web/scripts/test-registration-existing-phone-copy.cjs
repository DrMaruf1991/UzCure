/* A doctor registering a patient whose phone is already enrolled in the clinic
   gets told so (409 PATIENT_ALREADY_REGISTERED), not a bare status code.
   Run: node scripts/test-registration-existing-phone-copy.cjs */
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');

const root = path.resolve(__dirname, '..');
let failed = 0;
const check = (name, fn) => {
  try { fn(); console.log(`ok - ${name}`); } catch (error) { failed += 1; console.log(`not ok - ${name}\n  ${error.message}`); }
};

for (const lang of ['en', 'ru', 'uz', 'uz-Cyrl']) {
  check(`${lang}: composerRegAlreadyRegistered is present`, () => {
    const dict = JSON.parse(fs.readFileSync(path.join(root, 'src/locales', `${lang}.json`), 'utf8'));
    assert.ok(String(dict.composerRegAlreadyRegistered || '').length > 20);
  });
}
check('the register form branches on PATIENT_ALREADY_REGISTERED', () => {
  const src = fs.readFileSync(path.join(root, 'src/components/uz/composer-register-patient.tsx'), 'utf8');
  assert.match(src, /=== "PATIENT_ALREADY_REGISTERED"/);
  assert.match(src, /composerRegAlreadyRegistered/);
});
process.exit(failed ? 1 : 0);
