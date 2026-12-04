/* FE-4 / N9: the plan screen's self-check and its exercise rows.
   (1) plan-workspace.tsx:223-254 re-ran measurePlanCondition on the animation
       frame after every DOM mutation: the whole payload walked and every
       segment re-split while the doctor typed. The meter walks the plan once
       and does not measure a screen whose text did not change; the effect
       measures once after a burst settles.
   (2) :1936-1956 handed the memoized ExerciseRow fresh inline arrows, a fresh
       onMove object and a fresh mediaScope every render, so the memo never
       held. Each row now gets one handler set per path, the same objects every
       render, calling the latest actions.
   Run: node scripts/test-plan-screen-stability.cjs */
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const React = require('react');
const ts = require('typescript');
const { renderToStaticMarkup } = require('react-dom/server');
const { createLoader, i18nOverride, root, runner } = require('./support/tsx-harness.cjs');

const state = { lang: 'en' };
/* The plan screen opens the tab its address names (#rehab, #safety, #meds, #review). */
const PLAN_LOCATION = { hash: '#rehab', pathname: '/', search: '' };
const loader = createLoader({
  '@/lib/i18n': i18nOverride(state),
  'next/navigation': { useRouter: () => ({ push() {}, replace() {}, refresh() {} }), useSearchParams: () => new URLSearchParams(), usePathname: () => '/' },
}, { window: { location: PLAN_LOCATION, matchMedia: () => ({ matches: false }) } });
const fixtures = loader.load('e2e/fixtures/rehab-generation.ts');
const condition = loader.load('src/lib/plan-condition.ts');
const rows = loader.load('src/lib/stable-row-handlers.ts');
const { PlanWorkspace } = loader.load('src/components/uz/plan-workspace.tsx');
const { check, finish } = runner('the plan screen measures once and keeps its rows still');
const workspace = fs.readFileSync(path.join(root, 'src/components/uz/plan-workspace.tsx'), 'utf8');
const plain = (value) => JSON.parse(JSON.stringify(value));

check('the meter walks the plan once and measures an unchanged screen once', () => {
  const html = renderToStaticMarkup(React.createElement(PlanWorkspace, { result: fixtures.PLAN_RESULT, canEdit: false }));
  const screen = html.replace(/<[^>]+>/g, ' ');
  const meter = condition.createPlanConditionMeter(fixtures.PLAN_RESULT);
  const first = meter.measure(screen, new Set(), []);
  for (let i = 0; i < 50; i += 1) assert.equal(meter.measure(screen, new Set(), []), first);
  assert.deepEqual(plain(meter.stats), { prepared: 1, measured: 1 });
  meter.measure(`${screen} one more word`, new Set(), []);
  assert.deepEqual(plain(meter.stats), { prepared: 1, measured: 2 });
});
check('the meter states exactly what the one-shot measure states', () => {
  const html = renderToStaticMarkup(React.createElement(PlanWorkspace, { result: fixtures.PLAN_RESULT, canEdit: false }));
  const screen = html.replace(/<[^>]+>/g, ' ');
  const half = screen.slice(0, Math.floor(screen.length / 2));
  for (const text of [screen, half, '']) {
    assert.deepEqual(plain(condition.createPlanConditionMeter(fixtures.PLAN_RESULT).measure(text, new Set(['findings.0.detail']), ['diet'])), plain(condition.measurePlanCondition(fixtures.PLAN_RESULT, text, new Set(['findings.0.detail']), ['diet'])));
  }
});
check('the workspace measures through the meter after the screen settles, not per frame', () => {
  assert.match(workspace, /useMemo\(\(\) => createPlanConditionMeter\(result\), \[result\]\)/);
  assert.match(workspace, /window\.setTimeout\(state, PLAN_CONDITION_SETTLE_MS\)/);
  assert.doesNotMatch(workspace, /measurePlanCondition\(result/);
});
check('a row\'s handlers are the same objects on every call and reach the latest actions', () => {
  const calls = [];
  let generation = 'first';
  const actions = () => ({
    confirmDraft: (p) => calls.push([generation, 'confirm', p]),
    remove: (a, b) => calls.push([generation, 'remove', a, b]),
    editDose: async (a, b, patch) => { calls.push([generation, 'dose', a, b, patch.reps]); return true; },
    move: (a, b, d) => calls.push([generation, 'move', a, b, d]),
    removeVideo: (a, b) => calls.push([generation, 'video', a, b]),
    videoConfirmed: (a, b) => calls.push([generation, 'confirmed', a, b]),
  });
  let latest = actions();
  const cache = rows.createRowHandlerCache(() => latest);
  const a = cache(1, 2);
  const b = cache(1, 2);
  assert.equal(a, b);
  assert.equal(a.remove, b.remove);
  assert.equal(a.move(true, true), b.move(true, true));
  assert.equal(a.move(false, true), b.move(false, true));
  assert.equal(a.move(false, false), undefined);
  assert.notEqual(cache(1, 3), a);
  generation = 'second';
  latest = actions();
  a.remove();
  a.move(true, false).up();
  assert.deepEqual(calls, [['second', 'remove', 1, 2], ['second', 'move', 1, 2, -1]]);
});
check('the rows receive the cached handlers, never inline arrows or fresh objects', () => {
  const block = workspace.slice(workspace.indexOf('<ExerciseRow'), workspace.indexOf('path={path}', workspace.indexOf('<ExerciseRow')));
  const source = ts.createSourceFile('plan-workspace.tsx', workspace, ts.ScriptTarget.Latest, true, ts.ScriptKind.TSX);
  const rows = [];
  function visit(node) {
    if (ts.isJsxSelfClosingElement(node) && node.tagName.getText(source) === 'ExerciseRow') rows.push(node);
    ts.forEachChild(node, visit);
  }
  visit(source);
  assert.equal(rows.length, 1);
  function valueIsFresh(expression) {
    if (ts.isParenthesizedExpression(expression)) return valueIsFresh(expression.expression);
    if (ts.isConditionalExpression(expression)) return valueIsFresh(expression.whenTrue) || valueIsFresh(expression.whenFalse);
    return ts.isArrowFunction(expression) || ts.isFunctionExpression(expression) || ts.isObjectLiteralExpression(expression);
  }
  for (const prop of rows[0].attributes.properties) {
    if (!ts.isJsxAttribute(prop) || !prop.initializer || !ts.isJsxExpression(prop.initializer) || !prop.initializer.expression) continue;
    assert.equal(valueIsFresh(prop.initializer.expression), false, `${prop.name.getText(source)} passes a fresh function/object to the memoized row`);
  }
  // Contract .find/.some predicate callbacks execute during lookup; they are
  // not passed as new handler props. Their returned record/handler stays stable.
  assert.match(block, /onDelete=\{editable \? handlers\.remove : undefined\}/);
  assert.match(block, /mediaScope=\{mediaScopeFor\(path\)\}/);
});
check('an editable workspace with rows still renders', () => {
  const review = structuredClone(require('../contracts/plan-review/1.2.0/fixtures/jobs/approvable.json').review);
  review.revision = 3; review.readiness.revision = 3;
  const html = renderToStaticMarkup(React.createElement(PlanWorkspace, { result: fixtures.PLAN_RESULT, review, canEdit: true, jobId: 'job1', patientId: 42, revision: 3 }));
  assert.match(html, /data-exercise-table/);
});

finish();
