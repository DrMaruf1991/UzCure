const assert = require('node:assert/strict');
const React = require('react');
const { renderToStaticMarkup } = require('react-dom/server');
const { createLoader, i18nOverride, runner } = require('./support/tsx-harness.cjs');
const { check, finish } = runner('patient preview uses the shared prescription');
const row = { exercise_name:'Test movement', sets:3, reps:8, rest_seconds:47, days_per_week:5,
  exercise_description:'Recorded instruction', precautions:'Stop if dizzy', laterality:'Recorded side',
  assistance_level:'Recorded assistance', monitoring:'Recorded monitoring', contraindications:'Recorded contraindication',
  regression:'Recorded regression', intensity:'Recorded intensity', progression:'Recorded progression', stop_if_pain_exceeds:0 };
const preview = { phase:null,later_phases:0,exercises:[row],short_term_goals:[],long_term_goals:[],diet:{},medications:[] };
for (const lang of ['en','ru','uz','uz-Cyrl']) {
  check(`${lang}: authoritative preview fields survive every prescription projection`, () => {
    const loader=createLoader({
      /* The view open (UI-R4: nothing is mounted while it is closed), the server's preview loaded. */
      react: real=>({...real,useState:initial=>real.useState(initial===null?preview:initial===false?true:initial)}),
      '@/lib/i18n':i18nOverride({lang}),
      '@/components/uz/primitives':{Button:({children,...props})=>React.createElement('button',props,children)},
    });
    const {PatientPreviewButton}=loader.load('src/components/uz/plan-patient-preview.tsx');
    const html=renderToStaticMarkup(React.createElement(PatientPreviewButton,{jobId:'synthetic',patientName:'Synthetic'}));
    for(const field of ['laterality','assistance_level','monitoring','contraindications','regression','intensity','progression','stop_if_pain_exceeds']) assert.ok(html.includes(`data-preview-field="${field}"`),field);
    for(const text of ['Recorded instruction','Recorded side','Recorded assistance','Recorded monitoring','Recorded contraindication','Recorded regression','Recorded intensity','Recorded progression','Stop if dizzy']) assert.ok(html.includes(text),text);
    assert.ok(html.includes('47'));
    const rx=loader.load('src/lib/prescription.ts').prescriptionOf(row, i18nOverride({lang})({}).useLanguage().t,lang);
    assert.ok(html.includes(rx.dose),rx.dose);
    assert.ok(html.includes('0/10'));
    assert.ok(!html.includes('Stop if</b>'));
  });
}
finish();
