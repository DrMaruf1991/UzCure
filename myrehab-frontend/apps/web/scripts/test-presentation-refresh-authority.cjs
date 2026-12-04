/* THE TRANSLATION REFRESH IS OFFERED ONLY WHEN THE SERVER WOULD ACCEPT IT.

   THE DEFECT THIS GUARDS (independent audit ASTRA-03, 2026-10-09). The engine
   refreshes only a doctor's edit: a generation's own master gets its languages
   from its three calls and is never translated again (rec-engine
   infrastructure/presentation_refresh.enqueue_presentation_refresh refuses
   PRESENTATION_REFRESH_NOT_ALLOWED). The workspace offered "Prepare plan
   translations" whenever fewer than four languages were ready, so a doctor was
   offered a control the server refuses.

   RUN 4 (ASTRA-03 PARTIAL): the first fix decided from `authority`, a
   provenance label, not permission. After an edit is reversed exactly,
   `authority` stays doctor_edit while the master is again the generation's
   own, and the server refuses. The read now carries `refresh` {eligible,
   reason}, computed by the very function admission calls (rec-engine
   application/presentation_refresh_eligibility.py).

   Asserts, against the real modules:
   - presentationRefreshOffer renders only the server statement: eligible =
     'offer'; GENERATED_MASTER = 'held'; any other reason, an absent or a
     malformed statement = 'none' (including the reversed-edit reproduction);
   - the engine's published read fixtures carry a decodable statement;
   - the rendered PlanPresentationRefresh shows the start control only for
     'offer', and for 'held' says why there is none, in all four languages;
   - PRESENTATION_REFRESH_NOT_ALLOWED renders its own localized sentence in all
     four languages, never the "not recognized" fallback;
   - the workspace passes that rule to the component, never a language count.
   Run: node scripts/test-presentation-refresh-authority.cjs */
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const React = require('react');
const { renderToStaticMarkup } = require('react-dom/server');
const { createLoader, i18nOverride, dictionaries, html$, runner } = require('./support/tsx-harness.cjs');

const state = { lang: 'en' };
const loader = createLoader({ '@/lib/i18n': i18nOverride(state) });
const { presentationRefreshOffer, readRefreshEligibility } = loader.load('src/lib/plan-presentation.ts');
const { PlanPresentationRefresh } = loader.load('src/components/uz/plan-presentation-refresh.tsx');
const { RefusalText } = loader.load('src/lib/refusal.tsx');
const { localizedRefusalCopy, REFUSAL_DETAIL_COPY } = loader.load('src/lib/plan-refusal-copy.ts');
const { check, finish } = runner('the translation refresh is offered only when the server would accept it');

const presentation = (extra) => ({ contract_version: 'clinical_master/1', scope: 'plan_body', master_revision: 'a'.repeat(64), presentation_revision: 'b'.repeat(64),
  requested_language: 'ru', displayed_language: 'en', requested_state: 'MISSING', authority: 'generated', editable: true, available_languages: ['en'], ...extra });
const refresh = (eligible, reason) => ({ refresh: { eligible, reason } });

check('the offer is the server statement: eligible = offer', () => {
  assert.equal(presentationRefreshOffer(presentation({ authority: 'doctor_edit', ...refresh(true, null) })), 'offer');
  assert.equal(presentationRefreshOffer(presentation({ authority: 'doctor_edit', available_languages: [], pending_localized_edit: { language: 'ru', paths: ['summary'] }, ...refresh(true, null) })), 'offer');
});
check("GENERATED_MASTER is held: the state is said, no control (a generation's own master is never translated again)", () => {
  assert.equal(presentationRefreshOffer(presentation(refresh(false, 'GENERATED_MASTER'))), 'held');
});
check('ASTRA-03: an edit reversed to the generated master reads doctor_edit, and is held, not offered', () => {
  /* Astra run 4: `authority` stays doctor_edit after the exact reversal; the
     server's admission, and so its read, says GENERATED_MASTER. */
  assert.equal(presentationRefreshOffer(presentation({ authority: 'doctor_edit', available_languages: ['en'], ...refresh(false, 'GENERATED_MASTER') })), 'held');
});
check('every other reason offers nothing', () => {
  for (const reason of ['PRESENTATIONS_CURRENT', 'NOT_CURRENT_DRAFT', 'NO_MASTER']) {
    assert.equal(presentationRefreshOffer(presentation({ authority: 'doctor_edit', ...refresh(false, reason) })), 'none', reason);
  }
});
check('an absent or malformed statement offers nothing (fail closed; admission re-checks)', () => {
  assert.equal(presentationRefreshOffer(presentation({ authority: 'doctor_edit' })), 'none');
  for (const bad of [{ eligible: true, reason: 'GENERATED_MASTER' }, { eligible: false, reason: null }, { eligible: false, reason: 'FUTURE' }, { eligible: 'yes', reason: null }, null, 'offer']) {
    assert.equal(presentationRefreshOffer(presentation({ authority: 'doctor_edit', refresh: bad })), 'none', JSON.stringify(bad));
  }
  assert.equal(readRefreshEligibility(undefined), null);
});
check("the engine's published read fixtures carry the statement, and it decodes", () => {
  const dir = path.join(__dirname, '../contracts/plan-review/1.2.0/fixtures/jobs');
  let seen = 0;
  for (const name of fs.readdirSync(dir)) {
    const body = JSON.parse(fs.readFileSync(path.join(dir, name), 'utf8'));
    const shown = body.result && body.result.__meta && body.result.__meta.presentation;
    if (!shown) continue;
    seen += 1;
    assert.ok(readRefreshEligibility(shown.refresh), `${name}: ${JSON.stringify(shown.refresh)}`);
  }
  assert.ok(seen > 0, 'no fixture carries a presentation');
});

const render = (offer, lang) => {
  state.lang = lang;
  return renderToStaticMarkup(React.createElement(PlanPresentationRefresh, { jobId: 'synthetic-job', revision: 'a'.repeat(64), enabled: true, offer }));
};
for (const lang of Object.keys(dictionaries)) {
  const start = dictionaries[lang].planRefreshStart;
  const held = dictionaries[lang].planRefreshGeneratedHeld;
  check(`${lang}: 'held' renders no start control and says why`, () => {
    assert.ok(start && held, 'copy missing');
    const html = render('held', lang);
    assert.ok(!html.includes(start), 'the start control was rendered for a refresh the server refuses');
    assert.ok(!html.includes('<button'), 'no control at all');
    assert.ok(html.includes('data-presentation-refresh-held'));
    assert.ok(html.includes(html$(held)));
  });
  check(`${lang}: 'offer' renders the start control; 'none' renders neither`, () => {
    assert.ok(render('offer', lang).includes(html$(start)));
    const none = render('none', lang);
    assert.ok(!none.includes(start) && !none.includes('data-presentation-refresh-held'));
  });
  check(`${lang}: a refused refresh (PRESENTATION_REFRESH_NOT_ALLOWED) is said in the reader's language`, () => {
    state.lang = lang;
    const copy = dictionaries[lang]['refusal.PRESENTATION_REFRESH_NOT_ALLOWED'];
    assert.ok(typeof copy === 'string' && copy.trim(), 'copy missing');
    if (lang !== 'en') assert.notEqual(copy, dictionaries.en['refusal.PRESENTATION_REFRESH_NOT_ALLOWED']);
    const refusal = { status: 409, code: 'PRESENTATION_REFRESH_NOT_ALLOWED', message: 'PRESENTATION_REFRESH_NOT_ALLOWED', messageLang: 'en' };
    const html = renderToStaticMarkup(React.createElement(RefusalText, { refusal, showDiagnostics: false }));
    assert.ok(html.includes(html$(copy)), html);
    assert.ok(!html.includes(html$(localizedRefusalCopy(REFUSAL_DETAIL_COPY.unknown, lang))), 'rendered as an unrecognized refusal');
  });
}
check('the workspace hands the component the server rule, not a language count', () => {
  const source = fs.readFileSync(path.join(__dirname, '../src/components/uz/plan-workspace.tsx'), 'utf8');
  const line = source.split('\n').find((row) => row.includes('<PlanPresentationRefresh key='));
  assert.ok(line, 'PlanPresentationRefresh is no longer rendered by the workspace');
  assert.match(line, /offer=\{presentationRefreshOffer\(presentation\)\}/);
  assert.doesNotMatch(line, /available_languages/);
  const rule = fs.readFileSync(path.join(__dirname, '../src/lib/plan-presentation.ts'), 'utf8');
  const body = rule.slice(rule.indexOf('export function presentationRefreshOffer'));
  assert.doesNotMatch(body.slice(0, body.indexOf('\n}')), /authority|available_languages/, 'the offer derives from a second predicate again');
});
finish();
