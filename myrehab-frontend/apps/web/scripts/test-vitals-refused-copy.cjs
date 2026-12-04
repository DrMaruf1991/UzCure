/* A vitals reading the server refuses (422) says so, instead of the generic
   save-failed line. Run: node scripts/test-vitals-refused-copy.cjs */
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');

const root = path.resolve(__dirname, '..');
let failed = 0;
const check = (name, fn) => {
  try { fn(); console.log(`ok - ${name}`); } catch (error) { failed += 1; console.log(`not ok - ${name}\n  ${error.message}`); }
};

const EXPECT = {
  en: 'Some values cannot be right. Check the numbers and save again.',
  ru: 'Некоторые значения не могут быть верными. Проверьте числа и сохраните снова.',
  uz: 'Baʼzi qiymatlar toʻgʻri boʻlishi mumkin emas. Raqamlarni tekshirib, qayta saqlang.',
  'uz-Cyrl': 'Баъзи қийматлар тўғри бўлиши мумкин эмас. Рақамларни текшириб, қайта сақланг.',
};
for (const [lang, text] of Object.entries(EXPECT)) {
  check(`${lang}: measurementInvalid`, () => {
    const dict = JSON.parse(fs.readFileSync(path.join(root, 'src/locales', `${lang}.json`), 'utf8'));
    assert.equal(dict.measurementInvalid, text);
  });
}
check('VitalsLog shows measurementInvalid only for a 422', () => {
  const src = fs.readFileSync(path.join(root, 'src/components/uz/patient-today.tsx'), 'utf8');
  assert.match(src, /response\.status === 422/);
  assert.match(src, /measurementInvalid/);
});
process.exit(failed ? 1 : 0);
