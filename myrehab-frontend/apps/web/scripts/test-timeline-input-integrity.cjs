const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const React = require('react');
const { createLoader, i18nOverride, runner } = require('./support/tsx-harness.cjs');
const { check, finish } = runner('timeline and input integrity');
const language = { lang: 'en' };
const loader = createLoader({ react: { ...React, useState: (initial) => [initial, () => {}] }, '@/lib/i18n': i18nOverride(language) });
const { TimelineConfirm } = loader.load('src/components/uz/plan-timeline-confirm.tsx');
const nodes = (node) => !node || typeof node !== 'object' ? [] : [node, ...React.Children.toArray(node.props?.children).flatMap(nodes)];
for (const lang of ['en', 'ru', 'uz', 'uz-Cyrl']) {
  language.lang = lang;
  check(`${lang}: confirming unchanged 10-day and 4-day phases preserves exact days and authored labels`, () => {
    const phases = [{ duration_days: 10, duration: 'Authored ten-day label' }, { duration_days: 4, duration: 'Authored four-day label' }];
    const draft = { phases: structuredClone(phases), plan_metadata: { total_duration_weeks: 2 } };
    const tree = TimelineConfirm({ phases, metadata: draft.plan_metadata, planLanguage: lang, busy: false, onConfirm: async (mutate) => { mutate(draft); return true; } });
    nodes(tree).find((n) => n.props?.['data-timeline-confirm-submit'] === '').props.onClick();
    assert.deepEqual(draft.phases, phases);
    assert.equal(draft.plan_metadata.total_duration_weeks, 2);
    assert.equal(draft.plan_metadata.timeline_confirmed, true);
  });
}
check('absent programme duration never becomes an invented one-week confirmation', () => {
  const tree = TimelineConfirm({ phases: [{}], metadata: {}, planLanguage: 'en', busy: false, onConfirm: async () => true });
  assert.equal(nodes(tree).find((n) => n.props?.['data-timeline-confirm-submit'] === '').props.disabled, true);
});
check('the UI respects the authoritative 52-week metadata maximum', () => {
  const tree = TimelineConfirm({ phases: [{ duration_days: 371 }], metadata: { total_duration_weeks: 53 }, planLanguage: 'en', busy: false, onConfirm: async () => true });
  assert.equal(nodes(tree).find((n) => n.props?.['data-timeline-confirm-submit'] === '').props.disabled, true);
});
check('an explicit exact-day edit changes only those phase labels and retains programme weeks', () => {
  let slot = 0;
  const editedLoader = createLoader({
    react: { ...React, useState: () => [slot++ === 0 ? '2' : ['11', '3'], () => {}] },
    '@/lib/i18n': i18nOverride(language),
  });
  const { TimelineConfirm: EditedTimeline } = editedLoader.load('src/components/uz/plan-timeline-confirm.tsx');
  const phases = [{ duration_days: 10, duration: 'Ten days' }, { duration_days: 4, duration: 'Four days' }];
  const draft = { phases: structuredClone(phases), plan_metadata: { total_duration_weeks: 2 } };
  const tree = EditedTimeline({ phases, metadata: draft.plan_metadata, planLanguage: 'en', busy: false, onConfirm: async (mutate) => { mutate(draft); return true; } });
  nodes(tree).find((node) => node.props?.['data-timeline-confirm-submit'] === '').props.onClick();
  assert.equal(draft.phases[0].duration_days, 11);
  assert.equal(draft.phases[0].duration, '11 days');
  assert.equal(draft.phases[1].duration_days, 3);
  assert.equal(draft.plan_metadata.total_duration_weeks, 2);
});
const source = fs.readFileSync('src/components/doctor-plans-gate.tsx', 'utf8');
check('saving phase descriptions without changing duration preserves 10-day and 4-day spans', () => {
  const phases = [{ phase_name: 'Phase A', duration_days: 10, duration: 'Ten days' }, { phase_name: 'Phase B', duration_days: 4, duration: 'Four days' }];
  const draft = { phases: structuredClone(phases), plan_metadata: { total_duration_weeks: 2 } };
  const phaseLoader = createLoader({
    react: { ...React, useEffect() {}, useRef: () => ({ current: null }), useState(initial) { return [initial === null ? 'edit' : typeof initial === 'function' ? initial() : initial, () => {}]; } },
    '@/lib/i18n': i18nOverride(language),
  }, { FormData: class { constructor(values) { this.values = values; } get(key) { return this.values[key]; } } });
  const { usePlanPhaseActions } = phaseLoader.load('src/components/uz/plan-phase-actions.tsx');
  const { body } = usePlanPhaseActions({ phases, busy: false, language: 'en', enabled: true, onEditingChange() {}, onSave: async (mutate) => { mutate(draft); return true; } });
  const form = nodes(body).find((node) => node.type === 'form');
  const fields = Object.fromEntries(nodes(form).filter((node) => node.props?.name).map((node) => [node.props.name, node.props.defaultValue]));
  form.props.onSubmit({ preventDefault() {}, currentTarget: fields });
  assert.equal(draft.phases[0].duration_days, 10);
  assert.equal(draft.phases[1].duration_days, 4);
  assert.equal(draft.phases[0].duration, 'Ten days');
});
for (const [enteredWeeks, shouldSave] of [[3, true], [53, false]]) {
  check(`single-phase edit ${enteredWeeks} weeks ${shouldSave ? 'updates the authoritative total' : 'cannot submit outside the contract'}`, () => {
    const phases = [{ phase_name: 'Phase', duration_days: 14, duration: 'Two weeks' }];
    const draft = { phases: structuredClone(phases), plan_metadata: { total_duration_weeks: 2 } };
    let saved = false;
    const phaseLoader = createLoader({
      react: { ...React, useEffect() {}, useRef: () => ({ current: null }), useState(initial) { return [initial === null ? 'edit' : typeof initial === 'function' ? initial() : initial, () => {}]; } },
      '@/lib/i18n': i18nOverride(language),
    }, { FormData: class { constructor(values) { this.values = values; } get(key) { return this.values[key]; } } });
    const { usePlanPhaseActions } = phaseLoader.load('src/components/uz/plan-phase-actions.tsx');
    const { body } = usePlanPhaseActions({ phases, busy: false, language: 'en', enabled: true, onEditingChange() {}, onSave: async (mutate) => { saved = true; mutate(draft); return true; } });
    const form = nodes(body).find((node) => node.type === 'form');
    const fields = Object.fromEntries(nodes(form).filter((node) => node.props?.name).map((node) => [node.props.name, node.props.defaultValue]));
    fields['0:weeks'] = String(enteredWeeks);
    form.props.onSubmit({ preventDefault() {}, currentTarget: fields });
    assert.equal(saved, shouldSave);
    assert.equal(draft.plan_metadata.total_duration_weeks, shouldSave ? 3 : 2);
    assert.equal(draft.phases[0].duration_days, shouldSave ? 21 : 14);
  });
}
const begin = source.indexOf('  const historyReady =');
const end = source.indexOf('\n  ];', begin) + '\n  ];'.length;
for (const words of [19, 20, 900, 901]) {
  check(`${words} words: readiness and generation agree on the 20–900 bound`, () => {
    const result = vm.runInNewContext(`${source.slice(begin, end)}; ({ ready: readinessItems[1].ready, generationReady });`, {
      caseWords: words, CASE_HISTORY_MIN_WORDS: 20, CASE_HISTORY_MAX_WORDS: 900, selected: {}, documentIds: [],
      /* Counted copy entries are functions (counter, lib/i18n/counted.ts). */
      copy: { tooManyWords: () => '', wordsOfMax: () => '' }, lang: 'en', formatNumber: (_, n) => String(n), fill: () => '', useState: () => [0],
    });
    assert.equal(result.ready, words >= 20 && words <= 900);
    assert.equal(result.generationReady, result.ready);
  });
}
finish();
