/* Owner decision 2026-10-08 ("Remove all"): the SOS failure notices state
   what happened -- the concern was recorded / the care team could not be
   alerted -- and carry no emergency-call instruction. Emergency instructions
   are clinical safety content UzCure does not hardcode
   (docs/UNIVERSAL-EVIDENCE-GENERATION.md). Both keys, all four locales, and
   the English fallbacks patient-today.tsx renders when a key is missing.
   Run: node scripts/test-sos-failure-copy.cjs */
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');

const root = path.resolve(__dirname, '..');
const LOCALES = ['en', 'ru', 'uz', 'uz-Cyrl'];
const KEYS = ['sosRecordedNotAlerted', 'sosAlertFailed'];
const FACTUAL = {
  sosRecordedNotAlerted: {
    en: 'Your concern was recorded, but your care team could not be alerted automatically.',
    ru: 'Ваше обращение записано, но автоматически оповестить вашу команду не удалось.',
    uz: 'Murojaatingiz qayd etildi, ammo parvarish jamoangizni avtomatik ogohlantirib boʻlmadi.',
    'uz-Cyrl': 'Мурожаатингиз қайд этилди, аммо парвариш жамоангизни автоматик огоҳлантириб бўлмади.',
  },
  sosAlertFailed: {
    en: 'We could not alert your care team.',
    ru: 'Не удалось оповестить вашу команду.',
    uz: 'Parvarish jamoangizni ogohlantira olmadik.',
    'uz-Cyrl': 'Парвариш жамоангизни огоҳлантира олмадик.',
  },
};
// An emergency number, or the instruction to call one / an ambulance, in the four languages.
const EMERGENCY_CALL = /(?<!\d)(?:103|112|911|999)(?!\d)|\bcall\b|\bdial\b|emergency services|звон|вызов|скор(?:ая|ую|ой)\s+помощ|qo['ʻ’`]?ng['ʻ’`]?iroq|tez\s+yordam|қўнғироқ|тез\s+ёрдам|чақир/i;

let failed = 0;
const check = (name, fn) => {
  try { fn(); console.log(`ok - ${name}`); } catch (error) { failed += 1; console.log(`not ok - ${name}\n  ${error.message.split('\n').join('\n  ')}`); }
};

for (const lang of LOCALES) {
  const dict = JSON.parse(fs.readFileSync(path.join(root, 'src/locales', `${lang}.json`), 'utf8'));
  for (const key of KEYS) {
    check(`${lang}: ${key} states what happened and nothing else`, () => {
      assert.equal(dict[key], FACTUAL[key][lang]);
      assert.doesNotMatch(dict[key], EMERGENCY_CALL);
    });
  }
}

const today = fs.readFileSync(path.join(root, 'src/components/uz/patient-today.tsx'), 'utf8');
for (const key of KEYS) {
  check(`patient-today.tsx: every ${key} fallback is the factual English sentence`, () => {
    const fallbacks = [...today.matchAll(new RegExp(`t\\('${key}',\\s*'([^']*)'\\)`, 'g'))].map(m => m[1]);
    assert.ok(fallbacks.length > 0, `no t('${key}', ...) call found`);
    for (const fallback of fallbacks) assert.equal(fallback, FACTUAL[key].en);
  });
}

check('the detector sees every form it removed', () => {
  for (const text of [
    'Call emergency services if this is urgent.',
    'Если ситуация срочная, вызовите скорую помощь.',
    'Holat shoshilinch boʻlsa, tez yordam chaqiring.',
    'Ҳолат шошилинч бўлса, тез ёрдам чақиринг.',
  ]) assert.match(text, EMERGENCY_CALL, text);
});

if (failed) { console.log(`\n${failed} failed`); process.exit(1); }
console.log('\nall passed');
