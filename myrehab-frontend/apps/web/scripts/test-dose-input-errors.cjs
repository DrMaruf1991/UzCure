const assert = require('node:assert/strict');
const React = require('react');
const { renderToStaticMarkup } = require('react-dom/server');
const { createLoader, i18nOverride } = require('./support/tsx-harness.cjs');
const language = { lang: 'en' }, states = [], saved = [];
let index = 0, formProps, editAction, inputs = {}, values = {};
const loader = createLoader({
  react: real => ({ ...real, useState(initial) {
    const i = index++;
    if (!(i in states)) states[i] = typeof initial === 'function' ? initial() : initial;
    return [states[i], value => { states[i] = typeof value === 'function' ? value(states[i]) : value; }];
  } }),
  '@/lib/i18n': i18nOverride(language),
  'react/jsx-runtime': real => {
    const wrap = render => (type, props, ...rest) => {
      if (type === 'form' && 'data-dose-form' in props) formProps = props;
      if (type === 'input' && props.name) inputs[props.name] = props;
      if (props.children === 'Edit exercise' && typeof props.onClick === 'function') editAction = props.onClick;
      return render(type, props, ...rest);
    };
    return { ...real, jsx: wrap(real.jsx), jsxs: wrap(real.jsxs) };
  },
}, { FormData: class { get(name) { return values[name] ?? inputs[name]?.defaultValue ?? ''; } } });
const { ExerciseRow } = loader.load('src/components/uz/plan-review/exercise-row.tsx');
function render() {
  index = 0; inputs = {};
  return renderToStaticMarkup(React.createElement(ExerciseRow, {
    exercise: { name: 'Synthetic exercise', sets: 2 }, path: 'phases.0.exercises.0',
    onEditDose: async patch => { saved.push(patch); return false; },
  }));
}
const elements = new Map();
function event() { return { preventDefault() {}, currentTarget: { querySelectorAll() { return []; }, querySelector(query) {
  if (!elements.has(query)) elements.set(query, { setAttribute() {}, focus() {} });
  return elements.get(query);
} } }; }
(async () => {
  render();
  assert.equal(typeof editAction, 'function');
  // Activate the actual control; hook positions are implementation details.
  editAction();
  let html = render();
  assert.equal(formProps.noValidate, true, 'localized validation handles pasted invalid text');
  for (const field of ['sets', 'reps', 'duration_minutes', 'hold_seconds', 'rest_seconds', 'days_per_week', 'stop_if_pain_exceeds']) {
    assert.ok(inputs[field]['aria-describedby'], 'range linked for ' + field);
    assert.ok(html.includes(inputs[field]['aria-describedby']));
  }
  values = { sets: '51', days_per_week: '0' };
  await formProps.onSubmit(event()); html = render();
  assert.equal(saved.length, 0);
  assert.equal(inputs.sets['aria-invalid'], true);
  assert.equal(inputs.days_per_week['aria-invalid'], true);
  for (const field of ['sets', 'days_per_week']) for (const id of inputs[field]['aria-describedby'].split(' ')) assert.ok(html.includes('id="' + id + '"'), id);
  assert.ok(html.includes('0–50') && html.includes('1–7'), 'precise independent software bounds');
  values = { sets: '', days_per_week: '7' };
  await formProps.onSubmit(event());
  assert.equal(saved.length, 1); assert.equal(saved[0].sets, null); assert.equal(saved[0].days_per_week, 7);
  console.log('PASS actual editor rejects invalid values with linked field ranges, preserves blank and saves corrected boundary');
})().catch(error => { console.error(error); process.exitCode = 1; });
