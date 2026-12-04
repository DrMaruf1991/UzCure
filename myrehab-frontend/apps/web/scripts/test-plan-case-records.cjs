/* THE RELEASE'S CASE RECORDS REACH THE DOCTOR (engine 2026-10-11:
   medication-review/1, patient_sex_by_source, need-closure/1,
   current_function_schedule, case_restrictions, DrugInteraction
   patient_fact_ids/evidence_ids, SafetyAlert.binds_every_exercise). The web
   rendered none of them before (ROOT-LEDGER status note for E3). Each is drawn
   from ids and states only, worded by the case's own quotes and this screen's
   four-language sentences; an unknown state is never shown as a code.
   Run: node scripts/test-plan-case-records.cjs */
const assert = require('node:assert/strict');
const React = require('react');
const { renderToStaticMarkup } = require('react-dom/server');
const { createLoader, i18nOverride, html$, runner } = require('./support/tsx-harness.cjs');
const { check, finish } = runner('the server case records are drawn, in four languages');
const state = { lang: 'en' };
const loader = createLoader({ '@/lib/i18n': i18nOverride(state) });
const records = loader.load('src/components/uz/plan-case-records.tsx');
const { PLAN_CASE_RECORDS_COPY } = loader.load('src/lib/plan-case-records-copy.ts');
const facts = [
  { fact_id: 'f1', source_quote: 'Warfarin 3 mg daily' }, { fact_id: 'f2', source_quote: 'Ibuprofen 400 mg as needed' },
  { fact_id: 'f3', source_quote: 'Walks 10 m with a frame' }, { fact_id: 'f4', source_quote: 'No hip flexion beyond 90 degrees' },
];
const result = {
  case_facts: facts,
  __meta: {
    artifact: {
      medication_review: { contract: 'medication-review/1', medicines: [
        { fact_id: 'f1', state: 'scheduled', label: { interactions: { outcomes: ['found'], evidence_ids: ['DL-1', 'DL-2'] } } },
        { fact_id: 'f2', state: 'not_addressed', label: { interactions: { outcomes: ['no_lookup_recorded'], evidence_ids: [] } } },
      ], pairs: [{ fact_ids: ['f1', 'f2'], state: 'not_assessed', claim_paths: [], verified: null, evidence_ids: [] }] },
      patient_sex_by_source: { submitted_fields: { sex: 'female', quote: 'patient_gender: female' }, case_history: { sex: 'male', quote: 'a 60-year-old man' } },
    },
    safety: {
      need_closure: { contract: 'need-closure/1', sections: [], facts: [{ fact_id: 'f3', state: 'not_addressed', need_ids: [] }, { fact_id: 'f1', state: 'served', need_ids: ['n1'] }], unknown_fact_refs: [] },
      current_function_schedule: [{ need_id: 'walk', fact_ids: ['f3'], first_phase: 2, first_day: 15, state: 'deferred' }],
      case_restrictions: [{ kind: 'hip_precautions', fact_ids: ['f4'], state: 'not_bound', alert_path: null }],
    },
  },
};
const HINT = {
  en: 'Medicines recorded from the case history: where the plan addresses each one and which label sections were read. This list can miss a medicine the history names; check the history before approval.',
  ru: 'Лекарства, извлечённые из истории болезни: где план учитывает каждое из них и какие разделы инструкций прочитаны. В списке может не быть лекарства, названного в истории; сверьте с историей перед утверждением.',
  uz: 'Kasallik tarixidan olingan dorilar: reja har birini qayerda hisobga olgani va yoʻriqnomaning qaysi boʻlimlari oʻqilgani. Roʻyxatda tarixda nomlangan dori boʻlmasligi mumkin; tasdiqlashdan oldin tarix bilan solishtiring.',
  'uz-Cyrl': 'Касаллик тарихидан олинган дорилар: режа ҳар бирини қаерда ҳисобга олгани ва йўриқноманинг қайси бўлимлари ўқилгани. Рўйхатда тарихда номланган дори бўлмаслиги мумкин; тасдиқлашдан олдин тарих билан солиштиринг.',
};
const draw = (Component, props = { result }) => renderToStaticMarkup(React.createElement(Component, props));
for (const lang of ['en', 'ru', 'uz', 'uz-Cyrl']) {
  state.lang = lang;
  const copy = PLAN_CASE_RECORDS_COPY[lang];
  check(`${lang}: medication review names each medicine by the case's words, its state and the label sections read`, () => {
    const html = draw(records.MedicationReviewRecord);
    assert.ok(html.includes(html$('Warfarin 3 mg daily')) && html.includes(html$('Ibuprofen 400 mg as needed')));
    assert.ok(html.includes(html$(copy.medState.scheduled)) && html.includes(html$(copy.medState.not_addressed)));
    assert.ok(html.includes(html$(copy.labelSections(2))) && html.includes(html$(copy.labelNone)));
    assert.ok(html.includes(html$(copy.pairState.not_assessed)));
    assert.doesNotMatch(html, />[^<]*(?:not_addressed|not_assessed|no_lookup_recorded)[^<]*</, 'no state code shown');
  });
  check(`${lang}: the medicines hint says the list can be incomplete`, () => {
    assert.equal(copy.medicinesHint, HINT[lang]);
    assert.ok(draw(records.MedicationReviewRecord).includes(html$(HINT[lang])));
  });
  check(`${lang}: sexes that disagree across sources are stated with the conflict`, () => {
    const html = draw(records.SexBySourceRecord);
    assert.match(html, /data-sex-disagree=""/);
    assert.ok(html.includes(html$(copy.sex.female)) && html.includes(html$(copy.sex.male)));
  });
  check(`${lang}: a documented problem the plan does not serve is named; a served one is not listed`, () => {
    const html = draw(records.NeedClosureRecord);
    assert.match(html, /data-need-closure-open="1"/);
    assert.ok(html.includes(html$('Walks 10 m with a frame')));
    assert.ok(!html.includes(html$('Warfarin 3 mg daily')));
  });
  check(`${lang}: a deferred current function says its phase and day`, () => {
    const html = draw(records.CurrentFunctionScheduleRecord);
    assert.ok(html.includes(html$(copy.scheduleRow.replace('{phase}', '2').replace('{day}', '15'))));
    assert.ok(html.includes(html$(copy.scheduleState.deferred)));
  });
  check(`${lang}: a case-wide restriction no alert carries is flagged`, () => {
    const html = draw(records.CaseRestrictionsRecord);
    assert.ok(html.includes(html$('No hip flexion beyond 90 degrees')));
    assert.ok(html.includes(html$(copy.restrictionNotBound)));
  });
  check(`${lang}: an interaction names the facts it binds and counts its evidence; a binding alert says so`, () => {
    const html = draw(records.InteractionBindings, { result, row: { patient_fact_ids: ['f1', 'f2'], evidence_ids: ['DL-1'] } });
    assert.ok(html.includes(html$('Warfarin 3 mg daily')) && html.includes(html$(copy.evidenceN(1))));
    assert.match(draw(records.EveryExerciseTag, { alert: { binds_every_exercise: true } }), /data-binds-every-exercise=""/);
    assert.equal(draw(records.EveryExerciseTag, { alert: { binds_every_exercise: false } }), '');
  });
}
check('a read without these records draws nothing', () => {
  for (const Component of [records.MedicationReviewRecord, records.SexBySourceRecord, records.NeedClosureRecord, records.CurrentFunctionScheduleRecord, records.CaseRestrictionsRecord]) {
    assert.equal(draw(Component, { result: { case_facts: facts } }), '');
  }
});
finish();
