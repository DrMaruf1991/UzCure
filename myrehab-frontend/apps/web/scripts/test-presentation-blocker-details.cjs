/* THE APPROVAL GATE NAMES THE LANGUAGE VERSION THAT BLOCKS IT, AND WHY.

   THE DEFECT THIS GUARDS (independent audit ASTRA-06, 2026-10-09). A
   PRESENTATION_NOT_READY refusal carries PresentationDetails{language, state}
   (rec-engine api/review_schemas.py: language en|ru|uz|uz-cyrl; state
   MISSING|UNVERIFIED|BUDGET_EXHAUSTED|STALE|INVALID, the set
   presentation_authority.presentation_blocker emits). readRefusalDetails
   dropped both, so the gate only said "the requested plan translation is not
   ready" - wrong when the doctor reads a READY English plan and the blocker is
   the Uzbek Cyrillic version.

   Asserts, against the real modules, in en, ru, uz and uz-Cyrl:
   - every engine language x state pair is kept; any other value (an unknown
     language or state, READY, another case, prose, a number) is dropped, and
     no other field is let through;
   - the statement for English READY + uz-cyrl UNVERIFIED names Uzbek
     Cyrillic and "not verified" in the reader's language, and does not say
     the requested translation is missing;
   - without valid details the generic reason is kept;
   - the approval gate and the refusal text both use that one statement.
   Run: node scripts/test-presentation-blocker-details.cjs */
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const { createLoader, runner } = require('./support/tsx-harness.cjs');

const loader = createLoader();
const detailsModule = loader.load('src/lib/plan-refusal-details.ts');
const { readRefusalDetails } = detailsModule;
const { PLAN_REFUSAL_COPY } = loader.load('src/lib/plan-refusal-copy.ts');
const { check, finish } = runner('the approval gate names the blocking language version');

const LANGUAGES = ['en', 'ru', 'uz', 'uz-cyrl'];
const STATES = ['MISSING', 'UNVERIFIED', 'BUDGET_EXHAUSTED', 'STALE', 'INVALID'];
const READERS = ['en', 'ru', 'uz', 'uz-Cyrl'];
const READER_INDEX = { en: 0, ru: 1, uz: 2, 'uz-Cyrl': 3 };
/* What each reader must read for the Uzbek Cyrillic version and "not verified". */
const UZ_CYRL_NAME = { en: 'Uzbek (Cyrillic)', ru: 'узбекский (кириллица)', uz: 'oʻzbek (kirill)', 'uz-Cyrl': 'ўзбек (кирилл)' };
const NOT_VERIFIED = { en: 'not verified', ru: 'не проверена', uz: 'tekshirilmagan', 'uz-Cyrl': 'текширилмаган' };
const REVIEW_LABEL = { en: "doctor's review", ru: 'раздела для врача', uz: 'Shifokor uchun koʻrik', 'uz-Cyrl': 'Шифокор учун кўрик' };

check('ASTRA-06: {language:"uz-cyrl", state:"UNVERIFIED"} is kept', () => {
  assert.deepEqual({ ...readRefusalDetails({ language: 'uz-cyrl', state: 'UNVERIFIED' }) }, { language: 'uz-cyrl', state: 'UNVERIFIED' });
});
check('every language x state the engine emits is kept', () => {
  for (const language of LANGUAGES) for (const state of STATES) {
    assert.deepEqual({ ...readRefusalDetails({ language, state }) }, { language, state }, `${language}/${state}`);
  }
});
check('anything outside the engine enums is dropped, never passed on', () => {
  for (const language of ['fr', 'EN', 'uz-Cyrl', 'uz_cyrl', '', 3, null, 'The Uzbek translation']) {
    assert.equal(readRefusalDetails({ language, state: 'MISSING' })?.language, undefined, String(language));
  }
  for (const state of ['READY', 'unverified', 'EXPIRED', '', 7, null, 'The translation is not ready']) {
    assert.equal(readRefusalDetails({ language: 'ru', state })?.state, undefined, String(state));
  }
  assert.equal(readRefusalDetails({ language: 'fr', state: 'READY' }), undefined);
  assert.deepEqual(Object.keys(readRefusalDetails({ language: 'ru', state: 'STALE', message: 'raw prose', patient: 'x' })).sort(), ['language', 'state']);
});

check('one statement composes a refusal (reason + safe details)', () => {
  assert.equal(typeof detailsModule.refusalStatement, 'function', 'refusalStatement is not exported by lib/plan-refusal-details.ts');
});
check('the doctor-review scope is retained; unknown scope values are dropped', () => {
  assert.equal(readRefusalDetails({ language: 'ru', state: 'UNVERIFIED', scope: 'doctor_review' }).scope, 'doctor_review');
  for (const scope of ['plan_body', 'unknown', 'raw prose', 3, null]) {
    assert.equal(readRefusalDetails({ language: 'ru', state: 'UNVERIFIED', scope }).scope, undefined);
  }
});
for (const lang of READERS) {
  check(`${lang}: an unavailable doctor review is named separately from plan-body translations`, () => {
    const scoped = readRefusalDetails({ language: 'uz-cyrl', state: 'UNVERIFIED', scope: 'doctor_review' });
    const text = detailsModule.refusalStatement('PRESENTATION_NOT_READY', scoped, lang);
    const body = detailsModule.refusalStatement('PRESENTATION_NOT_READY', readRefusalDetails({ language: 'uz-cyrl', state: 'UNVERIFIED' }), lang);
    assert.ok(text.includes(REVIEW_LABEL[lang]), text);
    assert.ok(text.includes(UZ_CYRL_NAME[lang]), text);
    assert.ok(text.includes(NOT_VERIFIED[lang]), text);
    assert.notEqual(text, body);
    assert.doesNotMatch(text, /\{(language|state)\}/);
  });
  check(`${lang}: English READY + Uzbek Cyrillic UNVERIFIED names Uzbek Cyrillic and why`, () => {
    const details = readRefusalDetails({ language: 'uz-cyrl', state: 'UNVERIFIED' });
    const text = detailsModule.refusalStatement('PRESENTATION_NOT_READY', details, lang);
    assert.ok(text.includes(UZ_CYRL_NAME[lang]), `${lang}: ${text}`);
    assert.ok(text.includes(NOT_VERIFIED[lang]), `${lang}: ${text}`);
    assert.ok(!text.includes(PLAN_REFUSAL_COPY.PRESENTATION_NOT_READY[READER_INDEX[lang]]), 'it still says the requested translation is not ready');
    assert.doesNotMatch(text, /\{(language|state)\}/);
  });
  check(`${lang}: every state reads differently, and every language is named`, () => {
    const byState = STATES.map((state) => detailsModule.refusalStatement('PRESENTATION_NOT_READY', readRefusalDetails({ language: 'ru', state }), lang));
    assert.equal(new Set(byState).size, STATES.length);
    const byLanguage = LANGUAGES.map((language) => detailsModule.refusalStatement('PRESENTATION_NOT_READY', readRefusalDetails({ language, state: 'MISSING' }), lang));
    assert.equal(new Set(byLanguage).size, LANGUAGES.length);
  });
  check(`${lang}: without valid details the generic reason is kept`, () => {
    const generic = PLAN_REFUSAL_COPY.PRESENTATION_NOT_READY[READER_INDEX[lang]];
    assert.equal(detailsModule.refusalStatement('PRESENTATION_NOT_READY', undefined, lang), generic);
    assert.equal(detailsModule.refusalStatement('PRESENTATION_NOT_READY', readRefusalDetails({ language: 'fr', state: 'READY' }), lang), generic);
  });
}
for (const lang of READERS) {
  check(`${lang}: EDIT_TEXT_WRONG_SCRIPT names the language to write in, the count and the fields`, () => {
    const details = readRefusalDetails({ language: 'ru', paths: ['drug_interactions.0.description', 'drug_interactions.0.title'] });
    const text = detailsModule.refusalStatement('EDIT_TEXT_WRONG_SCRIPT', details, lang);
    const russian = { en: 'Russian', ru: 'русский', uz: 'rus', 'uz-Cyrl': 'рус' }[lang];
    assert.equal(text.split(russian).length - 1 >= 2, true, `${lang}: language named twice (view and write-in): ${text}`);
    assert.doesNotMatch(text, /\{(language|count)\}/);
    assert.ok(text.includes('2'), text);
    assert.ok(!text.includes('Field not recognized') && !/Interfeysga tanish|Интерфейсга таниш|не распознано интерфейсом/.test(text), `fields are labelled: ${text}`);
    assert.ok(text.includes(' › 1'), text);
  });
}
for (const lang of READERS) {
  check(`${lang}: EDIT_TEXT_WRONG_SCRIPT offers "Written in" only to the panel, and "switch the view" only outside it`, () => {
    const details = readRefusalDetails({ language: 'uz', paths: ['drug_interactions.0.title'] });
    const inline = detailsModule.refusalStatement('EDIT_TEXT_WRONG_SCRIPT', details, lang);
    const panel = detailsModule.refusalStatement('EDIT_TEXT_WRONG_SCRIPT', details, lang, 'panel');
    const writtenIn = { en: 'Written in', ru: 'Написано на языке', uz: 'Yozilgan til', 'uz-Cyrl': 'Ёзилган тил' }[lang];
    assert.ok(!inline.includes(writtenIn), inline);
    assert.ok(panel.includes(writtenIn), panel);
    assert.notEqual(inline, panel);
    assert.doesNotMatch(inline + panel, /\{(language|count)\}/);
  });
}
check('the approval gate and the refusal text read the one statement', () => {
  const gate = fs.readFileSync(path.join(__dirname, '../src/components/doctor-plan-review-gate.tsx'), 'utf8');
  assert.match(gate, /label: refusalStatement\(blocker\.reason, readRefusalDetails\(blocker\.details\), lang\)/);
  const refusal = fs.readFileSync(path.join(__dirname, '../src/lib/refusal.tsx'), 'utf8');
  assert.match(refusal, /refusalStatement\(refusal\.reason, refusal\.details, lang, refusal\.context\)/);
});
finish();
