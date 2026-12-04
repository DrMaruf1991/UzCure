/* Real component rendering: no network, browser, or clinical fixtures in product code. */
const assert = require('node:assert/strict');
const React = require('react');
const { renderToStaticMarkup } = require('react-dom/server');
const { createLoader, i18nOverride, dictionaries, html$, runner } = require('./support/tsx-harness.cjs');
const state = { lang: 'en' };
const loader = createLoader({ '@/lib/i18n': i18nOverride(state) }, { window: { location: { origin: 'https://example.test' } } });
const { ExerciseRow } = loader.load('src/components/uz/plan-review/exercise-row.tsx');
const { ExerciseVideo } = loader.load('src/components/uz/exercise-video.tsx');
const { check, finish } = runner('exercise presentation');
const row = (exercise, extras = {}) => renderToStaticMarkup(React.createElement(ExerciseRow, { exercise, path: 'phases.0.exercises.0', ...extras }));
/* The same row opened (its guidance under it): its first state is `open`. */
let slot = 0;
const openLoader = createLoader({ '@/lib/i18n': i18nOverride(state), react: (real) => ({ ...real, useState(initial) { return real.useState(slot++ === 0 ? true : initial); } }) }, { window: { location: { origin: 'https://example.test' } } });
const { ExerciseRow: OpenRow } = openLoader.load('src/components/uz/plan-review/exercise-row.tsx');
const opened = (exercise, extras = {}) => { slot = 0; return renderToStaticMarkup(React.createElement(OpenRow, { exercise, path: 'phases.0.exercises.0', ...extras })); };
const { PLAN_REVIEW_TASKS_COPY } = loader.load('src/lib/plan-review-tasks-copy.ts');
const fill = (template, values) => template.replace(/\{(\w+)\}/g, (_, key) => String(values[key]));
const media = (props) => renderToStaticMarkup(React.createElement(ExerciseVideo, props));
for (const lang of Object.keys(dictionaries)) {
  state.lang = lang;
  const copy = PLAN_REVIEW_TASKS_COPY[lang];
  check(`${lang}: held instructions are marked at their printed occurrence by exact path`, () => {
    const html = row({ name: 'Synthetic movement', instructions: 'Repeated synthetic text.', monitoring: 'Repeated synthetic text.' }, {
      printing: true, heldFields: new Set(['phases.0.exercises.0.instructions']),
    });
    assert.ok(html.includes('data-plan-held-sentence="phases.0.exercises.0.instructions"'));
    assert.ok(!html.includes('data-plan-held-sentence="phases.0.exercises.0.monitoring"'));
    assert.ok(html.includes(html$(dictionaries[lang].planHeldSentenceLabel)));
  });
  check(`${lang}: native print owns static clinical identity and a labelled pain ceiling; collapsed screen stays lazy`, () => {
    const exercise = { name: 'Exact printed exercise identity', instructions: 'Printed guidance sentinel', stop_if_pain_exceeds: 4, frequency: 'Twice daily' };
    const screen = row(exercise);
    assert.match(screen, /data-exercise-expand=""/);
    assert.ok(!screen.includes('data-exercise-print-name'));
    assert.ok(!screen.includes('Printed guidance sentinel'));
    const printed = row(exercise, { printing: true });
    assert.match(printed, /data-exercise-print-name=""/);
    assert.ok(!printed.includes('data-exercise-expand'));
    assert.ok(printed.includes('Exact printed exercise identity'));
    assert.ok(printed.includes('Printed guidance sentinel'));
    assert.ok(printed.includes(html$(dictionaries[lang].planExStopPain)));
    assert.ok(printed.includes('4/10'));
    assert.ok(printed.includes('Twice daily'));
  });
  check(`${lang}: every supplied dose value is in the row's prescription line, localized, including zero`, () => {
    const html = row({ name: 'Fixture', sets: 1, reps: 1, duration_minutes: 30, hold_seconds: 0, rest_seconds: 45 });
    const line = /data-dose-summary="">([^<]*)</.exec(html)?.[1] ?? '';
    for (const part of ['1 × 1', fill(copy.holdN, { n: 0 }), fill(copy.minutesN, { n: 30 }), fill(copy.restN, { n: 45 })]) assert.ok(line.includes(html$(part)), `${part} in ${line}`);
  });
  check(`${lang}: instructions and contraindications are retained once under the row; the closed row flags the contraindication`, () => {
    const exercise = { name: 'Fixture', instructions: 'Unique instruction sentinel', contraindications: 'Unique contraindication sentinel', precautions: 'Precaution sentinel', laterality: 'left', monitoring: 'Monitor sentinel' };
    assert.match(row(exercise), /data-guide-count="contraindications"/);
    const html = opened(exercise);
    assert.equal(html.split('Unique instruction sentinel').length - 1, 1);
    assert.equal(html.split('Unique contraindication sentinel').length - 1, 1);
    assert.match(html, /data-exercise-critical/);
    for (const value of ['Precaution sentinel', 'Monitor sentinel']) assert.ok(html.includes(value));
  });
  check(`${lang}: absent doses are not fabricated; one actions menu names the exercise`, () => {
    const html = row({ name: 'Fixture' }, { onEditDose: async () => true, onDelete() {}, onMove: { up() {} } });
    assert.ok(!html.includes('data-dose-summary'));
    assert.ok(html.includes(`aria-label="${html$(`${copy.actions}: Fixture`)}"`));
    for (const key of ['planEditExercise', 'planMoveUp', 'planRemoveExercise']) assert.ok(dictionaries[lang][key], key);
  });
  check(`${lang}: not-applicable dose fields are stated under the row with their reason, beside the guidance`, () => {
    const html = opened({ name: 'Fixture', intensity: 'Intensity sentinel', dose_applicability: { hold_seconds: { state: 'not_applicable', reason: 'repetition_based' }, duration_minutes: { state: 'not_applicable', reason: 'repetition_based' } } });
    assert.equal(html.split('data-guide-toggle=""').length - 1, 1);
    assert.match(html, /data-exercise-na-list/);
    assert.match(html, /data-field="hold_seconds" data-state="not_applicable"/);
    assert.match(html, /data-field="duration_minutes" data-state="not_applicable"/);
    assert.ok(html.includes('Intensity sentinel'));
  });
  check(`${lang}: media states remain distinct and no player or URL is invented`, () => {
    for (const [props, expected] of [[{ source: '', mediaState: 'not_required' }, 'not_required'], [{ source: '', mediaState: 'unavailable' }, 'unavailable'], [{ source: '', mediaState: 'unavailable', review: { state: 'unavailable', label: null, candidate_url: null, accepted_without_video: true } }, 'accepted'], [{ source: '', reviewCandidate: 'https://example.test/review.mp4', mediaState: 'unavailable' }, 'pending_review']]) {
      const html = media(props);
      assert.ok(html.includes(`data-media-state="${expected}"`));
      assert.ok(!html.includes('<video'));
      assert.ok(!html.includes('src='));
    }
  });
}
// Drive the real media session's event handlers with a small deterministic
// hook store; API requests are deliberately unavailable in this direct-media case.
check('stored media opens the large viewer, exposes decode failure, and retries the same source', () => {
  let cursor = 0;
  const values = [];
  const interactive = createLoader({
    react: { ...React, useEffect() {}, useRef: () => ({ current: null }), useState(initial) {
      const slot = cursor++;
      if (!(slot in values)) values[slot] = initial;
      return [values[slot], (next) => { values[slot] = typeof next === 'function' ? next(values[slot]) : next; }];
    } },
    '@/lib/i18n': i18nOverride(state),
    '@/lib/api': { apiFetch() { throw new Error('No request expected for a stored direct source'); } },
  }, { window: { location: { origin: 'https://example.test' } }, document: { activeElement: null }, HTMLElement: class {} });
  const { ExerciseVideo: InteractiveMedia } = interactive.load('src/components/uz/exercise-video.tsx');
  const session = InteractiveMedia({ source: 'https://example.test/fixture.mp4', mediaState: 'available' });
  const render = () => { cursor = 0; return session.type(session.props); };
  const nodes = (node) => !node || typeof node !== 'object' ? [] : [node, ...React.Children.toArray(node.props?.children).flatMap(nodes)];
  let tree = render();
  nodes(tree).find((n) => n.props?.['data-media-watch'] === '').props.onClick();
  tree = render();
  const viewer = (value) => nodes(value).find((n) => n.type?.name === 'ExerciseVideoViewer');
  assert.equal(viewer(tree).props.open, true);
  assert.equal(viewer(tree).props.decoded, false);
  assert.equal(viewer(tree).props.source, 'https://example.test/fixture.mp4');
  viewer(tree).props.onDecoded(true);
  assert.equal(viewer(render()).props.decoded, true);
  viewer(tree).props.onPlaybackError();
  tree = render();
  assert.ok(nodes(tree).some((n) => n.props?.state === 'failed'));
  assert.ok(!nodes(tree).some((n) => n.type === 'video'));
  assert.ok(viewer(tree).props.error);
  viewer(tree).props.onRetry();
  tree = render();
  assert.equal(viewer(tree).props.source, 'https://example.test/fixture.mp4');
  assert.ok(!nodes(tree).some((n) => n.props?.state === 'failed'));
});
finish();
