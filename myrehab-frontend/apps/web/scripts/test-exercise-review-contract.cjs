/* Render all supplied synthetic jobs in four interface languages. No network. */
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const React = require('react');
const { renderToStaticMarkup } = require('react-dom/server');
const { createLoader, i18nOverride, dictionaries, html$, runner } = require('./support/tsx-harness.cjs');
const state = { lang: 'en' };
const loader = createLoader({ '@/lib/i18n': i18nOverride(state) }, { window: { location: { origin: 'https://example.test' } } });
const { ExerciseRow } = loader.load('src/components/uz/plan-review/exercise-row.tsx');
const { ExerciseVideo } = loader.load('src/components/uz/exercise-video.tsx');
const { reviewDoseFields, reviewPrescriptionValue } = loader.load('src/components/uz/plan-review/exercise-review.ts');
const { readPlanReview } = loader.load('src/lib/plan-review-contract.ts');
const { check, finish } = runner('exercise review contract');
const directory = 'contracts/plan-review/1.2.0/fixtures/jobs';
const fixtures = fs.readdirSync(directory).filter(name => name.endsWith('.json')).map(name => ({ name, job: JSON.parse(fs.readFileSync(path.join(directory, name), 'utf8')) }));
assert.ok(fixtures.length >= 33, String(fixtures.length));
const atPath = (object, claimPath) => claimPath.split('.').reduce((value, part) => value?.[part], object);
const renderRow = (exercise, review, extra = {}) => renderToStaticMarkup(React.createElement(ExerciseRow, {
  exercise, review, path: review.path, mediaScope: { jobId: 'fixture', patientId: 1, revision: 0, exercisePath: review.path },
  acceptedWithoutVideo: true, videoReviewCandidate: 'https://example.test/stale-candidate.mp4', onAcceptWithoutVideo() {}, ...extra,
}));
const text = (value) => value == null ? '' : String(value);
let measuredExercises = 0;
const states = new Set();
const deliveryReasons = new Set();
for (const lang of Object.keys(dictionaries)) {
  state.lang = lang;
  const t = (key, fallback) => dictionaries[lang][key] ?? fallback;
  for (const { name, job } of fixtures) {
    check(`${lang}: ${name} retains authoritative dose/media semantics`, () => {
      const parsed = readPlanReview(job);
      assert.equal(parsed.available, true);
      for (const review of parsed.review.exercises) {
        measuredExercises++;
        states.add(review.media.status);
        const exercise = atPath(job.result, review.path);
        assert.ok(exercise, review.path);
        // Deliberately contradictory legacy metadata and media flags must not
        // replace the review's states when a validated contract is present.
        const poisoned = { ...exercise, dose_applicability: { sets: { state: 'missing' }, rest_seconds: { state: 'stated', value: 99 }, stop_if_pain_exceeds: { state: 'missing' } }, media_state: 'not_required', video_url: exercise.video_url || 'https://example.test/stale.mp4' };
        const fields = reviewDoseFields(poisoned, review, t);
        assert.equal(fields.length, Object.keys(review.dose).length);
        for (const field of fields) {
          const supplied = review.dose[field.field];
          // plan-review/1.2.0: every cell carries its own value; nothing is read from the plan beside it.
          assert.deepEqual([field.state, field.unit, field.value], [supplied.state, supplied.unit, supplied.value]);
          assert.equal(reviewPrescriptionValue(poisoned, review, field.field), supplied.state === 'stated' ? text(supplied.value) : '');
        }
        const html = renderRow(poisoned, review);
        // UI-R2: the closed row asks only for the server's real `missing` cells; never for not_stated_ok.
        const missing = fields.filter(field => field.state === 'missing').length;
        assert.equal(Number(/data-dose-to-state="(\d+)"/.exec(html)?.[1] ?? 0), missing, 'prompt count is the served missing count');
        for (const field of fields.filter(field => field.state === 'not_stated_ok')) assert.ok(!html.includes(`data-dose-input="${field.field}"`), `${field.field} not_stated_ok prompted`);
        // Media: the server's lifecycle status, never a client inference.
        assert.ok(html.includes(`data-media-state="${review.media.status}"`), `media ${review.media.status}`);
        const playable = ['library_bound', 'delivered', 'doctor_url_confirmed_awaiting_approval'].includes(review.media.status) && review.media.state === 'bound';
        assert.equal(html.includes('data-media-watch=""'), playable && Boolean(text(poisoned.video_url)));
        if (review.media.status === 'none') {
          deliveryReasons.add(review.media.delivery_reason ?? null);
          assert.equal(html.includes(html$(dictionaries[lang].planVideoApprovedNotDelivered)), Boolean(review.media.delivery_reason));
        }
        assert.ok(!html.includes('stale-candidate'), 'a stale candidate is never offered');
        for (const field of ['sets', 'reps']) {
          const supplied = review.dose[field];
          if (supplied?.state === 'stated' && text(supplied.value)) assert.match(html, new RegExp(`data-dose-summary="">[^<]*${text(supplied.value)}`));
        }
      }
    });
  }
  check(`${lang}: a missing pain limit is a prompt; an unknown server reason is never shown as English`, () => {
    const exercise = { sets: 2 };
    const review = { path: 'phases.0.exercises.0', registry_id: null, media: { status: 'none', state: 'unavailable', quarantine_reason: null, delivery_reason: null, label: 'English must not leak', candidate_url: 'https://example.test/not-authorized.mp4', accepted_without_video: false }, dose: {
      sets: { state: 'stated', value: 2, unit: 'count', reason: null },
      hold_seconds: { state: 'not_applicable', value: null, unit: 'second', reason: 'UNTRANSLATED REASON SENTINEL' },
      stop_if_pain_exceeds: { state: 'missing', value: null, unit: 'nrs_0_10', reason: null },
    } };
    const html = renderRow(exercise, review);
    assert.match(html, /data-dose-to-state="1"/);
    assert.ok(!html.includes('English must not leak'));
    assert.ok(!html.includes('UNTRANSLATED'));
    assert.ok(!html.includes('not-authorized.mp4'));
  });
  check(`${lang}: awaiting state with no candidate stays awaiting; bound without URL cannot play`, () => {
    for (const mediaState of ['awaiting_confirmation', 'bound']) {
      const html = renderToStaticMarkup(React.createElement(ExerciseVideo, { source: '', mediaState: 'available', review: { state: mediaState, candidate_url: null, label: 'UNTRANSLATED SERVER LABEL', accepted_without_video: false } }));
      assert.ok(html.includes(`data-media-state="${mediaState}"`));
      assert.ok(!html.includes('data-media-watch'));
      assert.ok(!html.includes('data-media-review-internal'));
      assert.ok(!html.includes('UNTRANSLATED SERVER LABEL'));
    }
  });
  check(`${lang}: server accepted-without-video overrides stale URL and local false`, () => {
    const html = renderToStaticMarkup(React.createElement(ExerciseVideo, { source: 'https://example.test/stale.mp4', mediaState: 'available', acceptedWithoutVideo: false, review: { state: 'unavailable', candidate_url: null, label: null, accepted_without_video: true } }));
    assert.match(html, /data-media-state="accepted"/);
    assert.ok(html.includes(html$(dictionaries[lang].planMediaAcceptedWithout)));
    assert.ok(!html.includes('data-media-watch'));
  });
}
check('a reviewed video whose delivery is not enabled is served and rendered with its reason', () => {
  assert.ok(deliveryReasons.has('NATIVE_MEDIA_STORAGE_UNAVAILABLE'));
  assert.ok(deliveryReasons.has(null));
});
check('the contract media statuses the fixtures carry were all covered', () => {
  for (const status of ['library_bound', 'none', 'not_required', 'doctor_url_previewable', 'doctor_url_confirmed_awaiting_approval']) assert.ok(states.has(status), status);
  assert.equal(measuredExercises, fixtures.reduce((sum, { job }) => sum + job.review.exercises.length, 0) * 4);
});
finish();
