const assert = require('node:assert/strict');
const { createLoader, runner, i18nOverride, dictionaries, html$ } = require('./support/tsx-harness.cjs');
const { patientPreviewFailure } = createLoader().load('src/lib/patient-preview-state.ts');
const { check, finish } = runner('a patient view that does not exist yet is never offered as a retry');

/* Astra R10 (engine f8d15ee, NEW-2): GET /plans/jobs/{id}/patient-preview answers 409 PRESENTATION_NOT_READY when the
   plan's own language is not ready (never an English body). The screen showed a generic "could not be built, try
   again" whose retry cannot succeed. A not-ready language is its own state; only an unexplained failure is retried. */
check('409 PRESENTATION_NOT_READY is not_ready', () => assert.equal(patientPreviewFailure(409, { code: 'PRESENTATION_NOT_READY' }), 'not_ready'));
check('another 409 is an error', () => assert.equal(patientPreviewFailure(409, { code: 'SOMETHING_ELSE' }), 'error'));
check('a 500 is an error', () => assert.equal(patientPreviewFailure(500, null), 'error'));
check('409 PRESENTATION_TEXT_HELD requires sentence resolution, not retry', () => assert.equal(patientPreviewFailure(409, { code: 'PRESENTATION_TEXT_HELD' }), 'held'));
check('a held reason in the approval envelope remains held', () => assert.equal(patientPreviewFailure(409, { code: 'JOB_NOT_APPROVABLE', reason: 'PRESENTATION_TEXT_HELD' }), 'held'));
check('a held code on an unrelated HTTP failure remains an error', () => assert.equal(patientPreviewFailure(500, { code: 'PRESENTATION_TEXT_HELD' }), 'error'));
const React = require('react');
const { renderToStaticMarkup } = require('react-dom/server');
for (const lang of Object.keys(dictionaries)) {
  check(`${lang}: a held preview refusal is localized and offers no ineffective retry`, () => {
    const held = { status: 409, code: 'PRESENTATION_TEXT_HELD', reason: 'PRESENTATION_TEXT_HELD', message: '', messageLang: 'en', details: { language: 'ru', paths: ['phases.0.goal'] } };
    const loader = createLoader({
      react: real => ({ ...real, useState: initial => real.useState(initial === false ? true : initial === 'idle' ? 'held' : initial === null ? held : initial) }),
      '@/lib/i18n': i18nOverride({ lang }),
    });
    const { PatientPreviewButton } = loader.load('src/components/uz/plan-patient-preview.tsx');
    const html = renderToStaticMarkup(React.createElement(PatientPreviewButton, { jobId: 'synthetic', patientName: 'Synthetic' }));
    assert.ok(html.includes('data-patient-preview-held='));
    assert.ok(!html.includes(html$(dictionaries[lang]['ui.retry'])));
    const { refusalStatement } = loader.load('src/lib/plan-refusal-details.ts');
    assert.ok(html.includes(html$(refusalStatement('PRESENTATION_TEXT_HELD', held.details, lang))));
    assert.ok(!html.includes('{language}'));
  });
}
finish();
