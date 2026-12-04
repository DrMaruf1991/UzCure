/* Direct real-component/form-handler regression. No browser, network or build.
   Run: node scripts/test-phase-duration-explicit.cjs */
const assert = require('node:assert/strict');
const React = require('react');
const { createLoader, i18nOverride, runner } = require('./support/tsx-harness.cjs');
const { check, checkAsync, finish } = runner('explicit clinician phase duration');
const language = { lang: 'en' };
let stage = 'hook';
let mode = 'add';
let slot = 0;
let errors = [];
let addMode = 'phase';
const registry = { exercise_id: 'fixture-exercise', display_name: { en: 'Recorded exercise', ru: 'Упражнение', 'uz-Latn': 'Mashq', 'uz-Cyrl': 'Машқ' } };
const loader = createLoader({
  react: { ...React, useEffect() {}, useRef: () => ({ current: null }), useState(initial) {
    if (stage === 'form') {
      const index = slot++;
      return [index === 0 ? addMode ?? initial : index === 1 ? registry : initial, value => { if (index === 2) errors.push(value); }];
    }
    return [initial === null ? mode : typeof initial === 'function' ? initial() : initial, () => {}];
  } },
  '@/lib/i18n': i18nOverride(language),
}, { FormData: class { constructor(values) { this.values = values; } get(key) { return this.values[key] ?? ''; } } });
const { usePlanPhaseActions } = loader.load('src/components/uz/plan-phase-actions.tsx');
const nodes = node => !node || typeof node !== 'object' ? [] : [node, ...React.Children.toArray(node.props?.children).flatMap(nodes)];
function formFor(nextMode = 'add', suppliedPhases, requestedAddMode = 'phase') {
  mode = nextMode; stage = 'hook'; slot = 0; errors = [];
  addMode = requestedAddMode;
  const phases = suppliedPhases ?? [{ phase_number: 1, phase_name: 'Existing phase', duration_days: 10, duration: 'Authored ten-day span', exercises: [{ name: 'Existing exercise' }] }];
  const draft = { phases: structuredClone(phases) };
  const saves = [];
  const { body } = usePlanPhaseActions({ phases, busy: false, language: language.lang, enabled: true, onEditingChange() {}, onSave: async (mutate, selections) => { mutate(draft); saves.push(selections); return true; } });
  let form;
  if (mode === 'add') {
    const add = nodes(body).find(node => node.type?.name === 'AddForm');
    stage = 'form';
    form = add.type(add.props);
  } else form = nodes(body).find(node => node.type === 'form');
  const values = Object.fromEntries(nodes(form).filter(node => typeof node.type === 'string' && node.props.name).map(node => [node.props.name, node.props.defaultValue ?? '']));
  const submit = async overrides => {
    let focused = null;
    await form.props.onSubmit({ preventDefault() {}, currentTarget: { ...values, ...overrides, querySelector: selector => ({ focus() { focused = selector; } }) } });
    return focused;
  };
  return { form, values, draft, phases, saves, submit };
}
(async () => {
  for (const lang of ['en', 'ru', 'uz', 'uz-Cyrl']) {
    language.lang = lang;
    check(`${lang}: new phase has no prefilled clinical duration`, () => {
      const { form } = formFor();
      const input = nodes(form).find(node => node.props?.name === 'weeks');
      assert.equal(input.props.defaultValue ?? '', '');
      assert.equal(input.props.required, true);
    });
    await checkAsync(`${lang}: submitting untouched duration cannot save a new phase`, async () => {
      const form = formFor();
      const focused = await form.submit({ phase_name: 'Clinician named phase' });
      assert.equal(form.saves.length, 0);
      assert.deepEqual(form.draft.phases, form.phases);
      assert.ok(errors.some(Boolean));
      assert.equal(focused, '[name="weeks"]');
    });
    await checkAsync(`${lang}: explicitly entered three weeks persists 21 days and preserves the existing phase`, async () => {
      const form = formFor();
      await form.submit({ phase_name: 'Clinician named phase', weeks: '3' });
      assert.equal(form.saves.length, 1);
      assert.equal(form.draft.phases.length, 2);
      assert.deepEqual(form.draft.phases[0], form.phases[0]);
      assert.equal(form.draft.phases[1].duration_days, 21);
      assert.equal(form.saves[0]['phases.1.exercises.0'], registry.exercise_id);
    });
  }
  language.lang = 'en';
  for (const weeks of ['', '   ', '0', '-1', '1.5', '105', 'invalid']) {
    await checkAsync(`invalid duration ${JSON.stringify(weeks)} never calls save`, async () => {
      const form = formFor();
      await form.submit({ phase_name: 'Clinician named phase', weeks });
      assert.equal(form.saves.length, 0);
      assert.deepEqual(form.draft.phases, form.phases);
      assert.ok(errors.some(Boolean));
    });
  }
  await checkAsync('editing an existing ten-day phase without changing its duration preserves its authored duration', async () => {
    const form = formFor('edit');
    await form.submit({ '0:phase_name': 'Revised name' });
    assert.equal(form.saves.length, 1);
    assert.equal(form.draft.phases[0].duration_days, 10);
    assert.equal(form.draft.phases[0].duration, 'Authored ten-day span');
  });
  check('zero-phase draft opens the first-phase form without creating a phase or supplying its duration', () => {
    const form = formFor('add', [], null);
    assert.equal(form.form.props['data-phase-add-form'], 'phase');
    assert.equal(form.values.weeks, '');
    assert.equal(form.saves.length, 0);
    assert.equal(form.draft.phases.length, 0);
  });
  await checkAsync('zero-phase draft with untouched inputs refuses cleanly rather than throwing', async () => {
    const form = formFor('add', [], null);
    await form.submit({});
    assert.equal(form.saves.length, 0);
    assert.ok(errors.some(Boolean));
  });
  await checkAsync('zero-phase draft creates its first phase only from explicit clinician inputs', async () => {
    const form = formFor('add', [], null);
    await form.submit({ phase_name: 'First clinician phase', weeks: '1' });
    assert.equal(form.saves.length, 1);
    assert.equal(form.draft.phases.length, 1);
    assert.equal(form.draft.phases[0].duration_days, 7);
    assert.equal(form.saves[0]['phases.0.exercises.0'], registry.exercise_id);
  });
  for (const phase of ['', 'invalid', '-1', '0.5', '99']) {
    await checkAsync(`invalid exercise target ${JSON.stringify(phase)} refuses without throwing or saving`, async () => {
      const form = formFor('add', undefined, 'exercise');
      await form.submit({ phase });
      assert.equal(form.saves.length, 0);
      assert.deepEqual(form.draft.phases, form.phases);
      assert.ok(errors.some(Boolean));
    });
  }
  await checkAsync('valid existing-phase exercise insertion remains unchanged', async () => {
    const form = formFor('add', undefined, 'exercise');
    await form.submit({ phase: '0' });
    assert.equal(form.saves.length, 1);
    assert.equal(form.draft.phases.length, 1);
    assert.equal(form.draft.phases[0].duration_days, 10);
    assert.equal(form.draft.phases[0].exercises.length, 2);
    assert.equal(form.saves[0]['phases.0.exercises.1'], registry.exercise_id);
  });
  finish();
})().catch(error => { console.error(error); process.exitCode = 1; });
