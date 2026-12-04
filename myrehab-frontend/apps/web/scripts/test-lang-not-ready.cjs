/* Unavailable public presentations never fall back to internal English.
   A plan requested in ru, uz or uz-Cyrl is never rendered from its English
   master: when the requested language is not ready, the screen states it in
   the doctor's interface language, offers the server's action, and draws no
   plan body. All four public choices remain visible; only verified choices are enabled.
   Guard: for every release-b plan re-read as a ru/uz/uz-Cyrl request whose
   presentation is not ready (the English master displayed), in every
   interface language, the rendered DOM holds no plan-body text of the master.
   Run: node scripts/test-lang-not-ready.cjs (fails on e1498120). */
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const React = require('react');
const { renderToStaticMarkup } = require('react-dom/server');
const { createLoader, i18nOverride, dictionaries, html$, runner, root } = require('./support/tsx-harness.cjs');

const state = { lang: 'en' };
const LOCATION = { hash: '#overview', pathname: '/', search: '' };
const loader = createLoader({
  '@/lib/i18n': i18nOverride(state),
  'next/navigation': { useRouter: () => ({ push() {}, replace() {}, refresh() {} }), useSearchParams: () => new URLSearchParams(), usePathname: () => '/' },
}, { window: { location: LOCATION, matchMedia: () => ({ matches: false }) } });
const { PlanWorkspace } = loader.load('src/components/uz/plan-workspace.tsx');
const expandedLoader = createLoader({
  '@/lib/i18n': i18nOverride(state),
  'next/navigation': { useRouter: () => ({ push() {}, replace() {}, refresh() {} }), useSearchParams: () => new URLSearchParams(), usePathname: () => '/' },
  '@/components/uz/plan-review-parts': real => ({ ...real, PlanSection: props => React.createElement(real.PlanSection, { ...props, open: true }) }),
  './plan-review/exercise-row': real => ({ ...real, ExerciseRow: props => React.createElement(real.ExerciseRow, { ...props, printing: true }) }),
}, { window: { location: LOCATION, matchMedia: () => ({ matches: false }) } });
const { PlanWorkspace: ExpandedPlanWorkspace } = expandedLoader.load('src/components/uz/plan-workspace.tsx');
const { check, finish } = runner('a non-English plan is never its English master');

const PLANS = ['hip', 'tka', 'stroke', 'ards'];
const job = (plan) => JSON.parse(fs.readFileSync(path.join(root, 'e2e/fixtures/release-b-2026-10-11', `${plan}.json`), 'utf8'));
/* The master's own body words: diagnosis, phase names, exercise names, goals. */
function masterWords(result) {
  const words = [result.plan_metadata?.diagnosis_short];
  for (const phase of result.phases ?? []) {
    words.push(phase.phase_name, phase.goal);
    for (const exercise of phase.exercises ?? []) words.push(exercise.name);
  }
  for (const goal of result.goals ?? []) words.push(typeof goal === 'string' ? goal : goal.text);
  return words.filter((value) => typeof value === 'string' && value.trim().length >= 6);
}
const asRequest = (result, requested, displayed, requestedState) => {
  const next = structuredClone(result);
  const presentation = next.__meta.presentation;
  Object.assign(presentation, {
    requested_language: requested, displayed_language: displayed, requested_view_language: requested,
    requested_state: requestedState, view_state: requestedState,
    available_languages: displayed === 'en' ? ['en'] : ['en', requested],
    fallback: displayed === requested ? null : { requested_language: requested, displayed_language: 'en', state: requestedState, reason: null },
  });
  return next;
};
const render = (result, review) => renderToStaticMarkup(React.createElement(PlanWorkspace, { result, review, jobId: 'job-1', revision: review?.revision ?? 0, canEdit: false, documentLangCode: 'en' }));

/* THE REVIEW RECORD IS NOT THE PLAN BODY (Astra C28 F1, web 809b2b22): a
   not-ready read mounts the server's decisions, notes and findings in its
   safety bar (#plan-safety-bar), where a finding quotes the record's own words
   (a registry name variant, a case excerpt) tagged by language. The body
   measure below reads the screen outside that record; the record's presence
   is asserted on its own. */
function withoutReviewRecord(html) {
  const open = html.indexOf('id="plan-safety-bar"');
  if (open < 0) return html;
  const start = html.lastIndexOf('<details', open);
  let depth = 0;
  const tag = /<details\b|<\/details>/g;
  tag.lastIndex = start;
  for (let match = tag.exec(html); match; match = tag.exec(html)) {
    depth += match[0] === '</details>' ? -1 : 1;
    if (depth === 0) return html.slice(0, start) + html.slice(match.index + match[0].length);
  }
  throw new Error('unbalanced <details> around the safety bar');
}

for (const requested of ['ru', 'uz', 'uz-cyrl']) {
  for (const lang of ['en', 'ru', 'uz', 'uz-Cyrl']) {
    check(`${requested} request, ${lang} interface: a not-ready plan draws no English master body`, () => {
      state.lang = lang;
      for (const plan of PLANS) {
        const served = job(plan);
        const result = asRequest(served.result, requested, 'en', 'UNVERIFIED');
        const html = render(result, served.review);
        /* Every release-b plan's review holds one decision (its bar's second blocker), so its record is mounted. */
        assert.ok(served.review.decision_queue.length > 0, `${plan}: the fixture's review holds a decision`);
        assert.ok(html.includes('id="plan-safety-bar"') && html.includes('id="plan-review-queue"'), `${plan}: the review record is reachable on the not-ready screen`);
        const text = withoutReviewRecord(html).replace(/<[^>]+>/g, ' ');
        const leaked = masterWords(served.result).filter((word) => text.includes(html$(word)) || text.includes(word));
        assert.deepEqual(leaked, [], `${plan}: English master text drawn as the plan`);
        assert.match(html, new RegExp(`data-plan-not-ready="${requested}"`), `${plan}: the not-ready state is stated`);
        const sentence = html$(dictionaries[lang].planPresentationNotReady.split('{language}')[0].trim());
        assert.ok(html.includes(sentence), `${plan}: said in the interface language (${lang})`);
      }
    });
  }
}
/* The engine's own LANG-2 reads (plan-review/1.2.0 fixtures presentation_not_ready_*):
   `not_ready` set, the requested language displayed, no plan body. */
const contractDir = path.join(root, 'contracts/plan-review/1.2.0/fixtures/jobs');
const notReadyFixtures = fs.readdirSync(contractDir).filter((name) => name.startsWith('presentation_not_ready_'));
check('the contract pins the engine\'s not-ready reads (ru, uz, uz-Cyrl)', () => assert.ok(notReadyFixtures.length >= 3, String(notReadyFixtures.length)));
for (const lang of ['en', 'ru', 'uz', 'uz-Cyrl']) {
  check(`${lang} interface: every pinned not-ready read is stated, exposes the plan's choices, and draws no body`, () => {
    state.lang = lang;
    for (const name of notReadyFixtures) {
      const served = JSON.parse(fs.readFileSync(path.join(contractDir, name), 'utf8'));
      const notReady = served.result.__meta.presentation.not_ready;
      const html = render(served.result, served.review);
      assert.match(html, new RegExp(`data-plan-not-ready="${notReady.language}"`), name);
      // OWNER-REQUIREMENTS 1: a ru/uz/uz-Cyrl plan offers its three languages, never English.
      const requested = served.result.__meta.presentation.requested_language;
      for (const code of ['ru', 'uz', 'uz-cyrl']) assert.ok(html.includes(`data-presentation-language="${code}"`), `${name}: ${code} choice remains visible`);
      assert.equal(html.includes('data-presentation-language="en"'), requested === 'en', `${name}: English offered only for an English plan`);
      assert.doesNotMatch(html, /data-plan-tab-panel|data-phase-list/, `${name}: no plan body`);
      assert.ok(html.includes(html$(dictionaries[lang][`planNotReadyState_${notReady.view_state}`])), `${name}: the state is said`);
    }
  });
}
check('a non-English plan offers its three languages and no English or internal-master shortcut', () => {
  state.lang = 'ru';
  const served = job('ards');
  const result = asRequest(served.result, 'ru', 'ru', 'READY');
  const html = render(result, served.review);
  for (const code of ['ru', 'uz', 'uz-cyrl']) assert.ok(html.includes(`data-presentation-language="${code}"`));
  assert.ok(!html.includes('data-presentation-language="en"'), 'OWNER-REQUIREMENTS 1: no English for a Russian plan');
  assert.ok(!html.includes(html$(dictionaries.ru.planViewEnglishMaster)));
  assert.match(html, /data-presentation-language="ru"/);
});
check('an English request keeps its English body (English is what was asked for)', () => {
  state.lang = 'uz-Cyrl';
  const served = job('ards');
  const html = render(served.result, served.review);
  assert.ok(html.includes(html$(served.result.plan_metadata.diagnosis_short)));
  assert.doesNotMatch(html, /data-plan-not-ready=/);
});
/* Decision 2: a READY view may contain held body/review sentences. Its resolution belongs
   to the displayed view, not the mutually exclusive NOT_READY return branch. */
for (const lang of Object.keys(dictionaries)) {
  check(`${lang}: a displayed language names every held sentence and retains the last check`, () => {
    state.lang = lang;
    const served = job('ards');
    const result = asRequest(served.result, 'ru', 'ru', 'READY');
    if (Object.hasOwn(result, 'output_language')) result.output_language = 'ru';
    result.phases[0].goal = 'Synthetic held phase goal.';
    result.phases[0].regression_criteria = 'Synthetic held criterion.';
    result.phases[0].entry_criteria = 'Synthetic confirmed criterion.';
    result.goals = [{ text: 'Synthetic held general goal.', measure: 'Synthetic confirmed measure.', kind: 'functional' }];
    result.uncertainty = ['', 'Synthetic held uncertainty.'];
    result.reassessment = ['', 'Synthetic held reassessment.'];
    result.medication_schedule = [{ medication: 'Synthetic recorded medicine', time: 'Synthetic held medication time.' }];
    Object.assign(result.__meta.presentation, {
      not_ready: null,
      locale_states: { ...result.__meta.presentation.locale_states, ru: 'READY' },
      held_sentences: [
        { path: 'phases.0.goal', en: 'Synthetic source.', text: 'Synthetic translation.', problem: 'semantic_fidelity_not_verified' },
        { path: 'disclosure.audit', en: 'Synthetic review source.', text: 'Synthetic review translation.', problem: 'semantic_fidelity_not_verified', scope: 'doctor_review' },
        { path: 'phases.0.regression_criteria', en: 'Synthetic criterion source.', text: 'Synthetic held criterion.', problem: 'semantic_fidelity_not_verified' },
        { path: 'goals.0.text', en: 'Synthetic goal source.', text: 'Synthetic held general goal.', problem: 'semantic_fidelity_not_verified' },
        { path: 'uncertainty.1', en: 'Synthetic uncertainty source.', text: 'Synthetic held uncertainty.', problem: 'semantic_fidelity_not_verified' },
        { path: 'reassessment.1', en: 'Synthetic reassessment source.', text: 'Synthetic held reassessment.', problem: 'semantic_fidelity_not_verified' },
        { path: 'medication_schedule.0.time', en: 'Synthetic medication time source.', text: 'Synthetic held medication time.', problem: 'semantic_fidelity_not_verified' },
      ],
      attestation_pending: false,
      last_attestation: { outcome: 'not_confirmed', sentences: { 'phases.0.goal': { text: 'Audit saved sentence.', verified: false } } },
    });
    const html = renderToStaticMarkup(React.createElement(ExpandedPlanWorkspace, {
      result, review: served.review, jobId: 'job-1', revision: served.review?.revision ?? 0,
      canEdit: true, documentLangCode: 'ru', requestedPresentationLanguage: 'ru',
    }));
    assert.equal(html.includes('data-plan-not-ready='), false, 'a READY fixture must reach the body branch');
    assert.ok(html.includes('data-phase-list'), 'the body remains visible');
    assert.equal((html.match(/data-plan-held-sentences="ru"/g) || []).length, 1);
    assert.ok(html.includes(html$(dictionaries[lang].planHeldSentencesBody)));
    for (const path of ['phases.0.goal', 'disclosure.audit']) assert.ok(html.includes(`data-plan-attestation-sentence="${path}"`));
    assert.ok(html.includes('Audit saved sentence.'), 'the authoritative last attempt is retained');
    assert.ok(html.includes('data-plan-attestation-last="not-confirmed"'));
    for (const path of ['phases.0.goal', 'phases.0.regression_criteria', 'goals.0.text', 'uncertainty.1', 'reassessment.1', 'medication_schedule.0.time']) {
      assert.ok(html.includes(`data-plan-held-sentence="${path}"`), `held marker at actual field ${path}`);
    }
    assert.ok(html.includes(html$(dictionaries[lang].planHeldSentenceLabel)));
    for (const path of ['phases.0.entry_criteria', 'goals.0.measure']) assert.ok(!html.includes(`data-plan-held-sentence="${path}"`), `confirmed neighbor ${path} stays unmarked`);
    if (lang === 'en') assert.ok(!html.includes('before this language is shown'), 'held view is already displayed');

    result.__meta.presentation.attestation_pending = true;
    const pending = renderToStaticMarkup(React.createElement(ExpandedPlanWorkspace, {
      result, review: served.review, jobId: 'job-1', revision: served.review?.revision ?? 0,
      canEdit: true, documentLangCode: 'ru', requestedPresentationLanguage: 'ru',
    }));
    assert.match(pending, /data-plan-attestation-input="[^"]+"[^>]*disabled=""/, 'server pending hold prevents another submission');
    assert.match(pending, /data-plan-attestation-submit=""[^>]*disabled=""/);
  });
  check(`${lang}: equal translated requirements retain distinct source identities and held status`, () => {
    state.lang = lang;
    for (const blankPrefix of [false, true]) {
      const served = job('ards');
      const result = asRequest(served.result, 'ru', 'ru', 'READY');
      if (Object.hasOwn(result, 'output_language')) result.output_language = 'ru';
      result.phases[0].exercises = [{ name: 'Synthetic exercise', instructions: 'Synthetic instruction.' }];
      Object.assign(result.__meta.presentation, { not_ready: null, locale_states: { ...result.__meta.presentation.locale_states, ru: 'READY' },
        held_sentences: [{ path: 'requirement.0', en: 'First source.', text: 'Same localized requirement.', problem: 'semantic_fidelity_not_verified' }] });
      result.__meta.artifact.doctor_review_proposals = { 'phases.0.exercises.0': { verified: false, authored_constraints: [{
        missing_support: blankPrefix ? ['', 'Same localized requirement.', 'Same localized requirement.'] : ['Same localized requirement.', 'Same localized requirement.'],
        clarification_request: 'Same localized requirement.',
        presentation_held_paths: { [`missing_support.${blankPrefix ? 1 : 0}`]: 'requirement.0', clarification_request: 'requirement.0' },
      }] } };
      const html = renderToStaticMarkup(React.createElement(ExpandedPlanWorkspace, { result, review: served.review, jobId: 'job-1', revision: served.review?.revision ?? 0, canEdit: false, documentLangCode: 'ru', requestedPresentationLanguage: 'ru' }));
      const context = /data-exercise-review-context=""[^>]*>([\s\S]*?)<\/ul>/.exec(html)?.[1] ?? '';
      assert.equal((context.match(/Same localized requirement\./g) || []).length, 3, 'distinct sources and repeated held occurrence are retained');
      assert.equal((context.match(/data-plan-held-sentence="requirement.0"/g) || []).length, 2, 'only the two authoritative held occurrences are marked');
      assert.ok(context.includes(html$(dictionaries[lang].planHeldSentenceLabel)));
    }
  });
  check(`${lang}: held metadata cannot override a NOT_READY view`, () => {
    state.lang = lang;
    const served = job('ards');
    const result = asRequest(served.result, 'ru', 'en', 'UNVERIFIED');
    result.__meta.presentation.held_sentences = [{ path: 'phases.0.goal', en: 'Synthetic source.', text: 'Synthetic translation.' }];
    const html = render(result, served.review);
    assert.match(html, /data-plan-not-ready="ru"/);
    assert.doesNotMatch(html, /data-plan-held-sentences=|data-phase-list/);
  });
}
state.lang = 'en';
finish();
