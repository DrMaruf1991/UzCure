/* A DOCTOR EDITS THE PLAN IN THE LANGUAGE THEY READ (owner requirement 1).

   THE DEFECT THIS GUARDS (independent audit ASTRA-01, 2026-10-09). The engine
   advertises `editable: true` for every current (READY) presentation, in its
   own language (rec-engine presentation_authority.project_presentation:
   "Every current presentation is editable in its own language"), and turns an
   edit made in Russian or Uzbek into an English-master edit. The web still
   required displayed_language === 'en' (lib/plan-presentation.ts
   presentationAllowsEdit), so a Russian or Uzbek doctor could not edit. The fix
   (bf009298) was finished on a branch and never reached the release build
   37c9c7c: this test exists so it cannot silently go missing again.

   Asserts, for en, ru, uz and uz-cyrl, against the real modules:
   - a READY presentation the backend advertises as editable is editable here
     (presentationAllowsEdit, which gates every edit control in the workspace);
   - the REAL commitPlan callback of plan-workspace.tsx sends the edit, and the
     request carries edited_language = displayed_language and
     expected_master_revision = the presentation's master revision;
   - the other direction: a presentation the backend marks not editable, or a
     malformed one, is refused and nothing is sent;
   - the doctor's own pending localized edit stays editable in its language.
   Real modules via scripts/support/tsx-harness.cjs; no network, no build.
   Run: node scripts/test-edit-in-reader-language.cjs */
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const ts = require('typescript');
const { createLoader, runner } = require('./support/tsx-harness.cjs');

const { masterEditFields, presentationAllowsEdit } = createLoader().load('src/lib/plan-presentation.ts');
const { check, finish } = runner('a doctor edits the plan in the language they read');

/* The workspace's own commitPlan callback, compiled from its source. */
const file = path.resolve(__dirname, '../src/components/uz/plan-workspace.tsx');
const source = fs.readFileSync(file, 'utf8');
const ast = ts.createSourceFile(file, source, ts.ScriptTarget.Latest, true, ts.ScriptKind.TSX);
let callback = null;
let editableGate = null;
(function visit(node) {
  if (ts.isVariableDeclaration(node) && node.name.getText(ast) === 'commitPlan') callback = node.initializer.arguments[0];
  if (ts.isVariableDeclaration(node) && node.name.getText(ast) === 'editable' && node.initializer && /presentationAllowsEdit/.test(node.initializer.getText(ast))) editableGate = node.initializer.getText(ast);
  ts.forEachChild(node, visit);
})(ast);
const compiled = callback ? ts.transpile('const commit=' + callback.getText(ast), { target: ts.ScriptTarget.ES2022 }) : null;

async function commit(result) {
  assert.ok(compiled, 'commitPlan not found in plan-workspace.tsx');
  const requests = [];
  let failure = '';
  const context = vm.createContext({
    result, declaredEditLanguage: undefined, jobId: 'synthetic-job', revision: 3,
    masterEditFields, presentationAllowsEdit,
    setFailure: (value) => { failure = value; }, setBusy: () => {}, t: (_key, fallback) => fallback,
    withoutApplicability: (value) => value, crypto: { randomUUID: () => 'synthetic-key' },
    apiFetch: async (url, options) => { requests.push({ url, body: JSON.parse(options.body) }); return { ok: true, json: async () => ({ edit_count: 4 }) }; },
    onResultChanged: () => {}, readRefusal: async () => ({}), currentRevisionOf: async () => null, fill: (s) => s,
  });
  vm.runInContext(compiled, context);
  const ok = await vm.runInContext('commit', context)((draft) => { draft.summary = 'Edited by the doctor'; });
  return { ok, requests, failure };
}

const MASTER = 'a'.repeat(64);
const presentation = (language, extra = {}) => ({
  contract_version: 'clinical_master/1', scope: 'plan_body', master_revision: MASTER, presentation_revision: 'b'.repeat(64),
  requested_language: language, displayed_language: language, requested_view_language: language, view_state: 'READY',
  requested_state: 'READY', authority: 'generated', editable: true, available_languages: ['en', 'ru', 'uz', 'uz-cyrl'],
  locale_states: { en: 'READY', ru: 'READY', uz: 'READY', 'uz-cyrl': 'READY' }, fallback: null, ...extra,
});
const plan = (meta) => ({ summary: 'Synthetic plan body', __meta: { presentation: meta } });

check('every edit control in the workspace is gated by presentationAllowsEdit, not by a language', () => {
  assert.ok(editableGate, 'the workspace `editable` gate no longer reads presentationAllowsEdit');
  assert.doesNotMatch(editableGate, /displayed_language|['"]en['"]/);
});

(async () => {
  for (const language of ['en', 'ru', 'uz', 'uz-cyrl']) {
    const result = plan(presentation(language));
    check(`${language}: a READY presentation the backend advertises as editable is editable`, () => {
      assert.equal(presentationAllowsEdit(result), true);
      assert.deepEqual({ ...masterEditFields(result) }, { edited_language: language, expected_master_revision: MASTER });
    });
    const sent = await commit(result);
    check(`${language}: the edit is sent with edited_language=${language} and the master revision`, () => {
      assert.equal(sent.failure, '');
      assert.equal(sent.ok, true);
      assert.equal(sent.requests.length, 1);
      const body = sent.requests[0].body;
      assert.equal(sent.requests[0].url, '/plans/jobs/synthetic-job/edit');
      assert.equal(body.edited_language, language);
      assert.equal(body.edited_language, result.__meta.presentation.displayed_language);
      assert.equal(body.expected_master_revision, MASTER);
      assert.equal(body.edited_result.summary, 'Edited by the doctor');
    });

    const refusedMeta = presentation(language, { editable: false, view_state: 'STALE', requested_state: 'STALE' });
    const refused = await commit(plan(refusedMeta));
    check(`${language}: a presentation the backend marks not editable is refused and nothing is sent`, () => {
      assert.equal(presentationAllowsEdit(plan(refusedMeta)), false);
      assert.equal(refused.ok, false);
      assert.equal(refused.requests.length, 0);
    });
    const malformed = plan({ ...presentation(language), master_revision: 'not-a-revision' });
    const malformedSent = await commit(malformed);
    check(`${language}: a malformed presentation is refused and nothing is sent`, () => {
      assert.equal(presentationAllowsEdit(malformed), false);
      assert.equal(malformedSent.requests.length, 0);
    });
  }
  /* The doctor's own edit, saved in Russian and awaiting English (engine
     _project_pending): shown in its language, STALE, still editable there. */
  const pending = plan(presentation('ru', { view_state: 'STALE', requested_state: 'STALE', authority: 'doctor_edit', available_languages: [], pending_localized_edit: { language: 'ru', paths: ['summary'] } }));
  const pendingSent = await commit(pending);
  check("ru: the doctor's pending localized edit stays editable in Russian", () => {
    assert.equal(presentationAllowsEdit(pending), true);
    assert.equal(pendingSent.requests[0]?.body.edited_language, 'ru');
    assert.equal(pendingSent.requests[0]?.body.expected_master_revision, MASTER);
  });
  finish();
})().catch((error) => { console.error(error); process.exitCode = 1; });
