/* THE WAIT STATES ITS CAUSE. Staging job 05d9d0e9 (2026-10-09) was held for
   SOURCE_PERMISSION_REQUIRED - an operator hold no wait can end, spending the
   one submission deadline - while this screen said "Waiting for the AI
   service". The job contract now carries `wait` {code, hold_class, ...}
   (v2 jobs/ai_service_wait.wait_state); the actual progress component, in four
   languages, full and minimized, names the hold and never the AI service, and a
   transient wait keeps its own copy. Run: node scripts/test-wait-cause-render.cjs */
const React = require('react');
const assert = require('node:assert/strict');
const { renderToStaticMarkup } = require('react-dom/server');
const { createLoader, i18nOverride, dictionaries } = require('./support/tsx-harness.cjs');

const state = { lang: 'en' };
const base = { job_id: 'held', status: 'queued', progress_step: 'waiting_for_ai_service', liveness: 'stuck' };
let job = base;
const loader = createLoader({
  '@/lib/i18n': i18nOverride(state),
  '@/lib/use-job-poll': { useJobPoll: () => ({ job, read: { kind: 'ok' }, anchor: null, refresh: () => {} }) },
}, { window: undefined });
const { PlanGenerationProgress } = loader.load('src/components/uz/plan-generation-progress.tsx');
const render = (minimized) => renderToStaticMarkup(React.createElement(PlanGenerationProgress, { jobId: 'held', initialJob: job, minimized }));
const esc = (text) => String(text).replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;').replace(/'/g, '&#x27;');
const wait = (code, hold_class) => ({ code, hold_class, heals_by_waiting: hold_class === 'transient', waits: 2, retry_at: null });

let checks = 0;
for (const lang of Object.keys(dictionaries)) {
  state.lang = lang;
  const words = dictionaries[lang];
  for (const key of ['prog.hold.source.title', 'prog.hold.source.body', 'prog.hold.operator.title', 'prog.hold.operator.body', 'prog.badge.hold',
    'finding.GENERATION_DRAFT_SOURCE_PERMISSION', 'finding.GENERATION_DRAFT_SERVICE_UNAVAILABLE']) {
    assert.ok(words[key], `${lang}: ${key}`);
  }
  // A source-permission hold: named as such, never as the AI service.
  job = { ...base, wait: wait('SOURCE_PERMISSION_REQUIRED', 'operator_hold') };
  const full = render(false);
  assert.ok(full.includes(esc(words['prog.hold.source.title'])), `${lang}: hold title`);
  assert.ok(full.includes(esc(words['prog.hold.source.body'])), `${lang}: hold body`);
  assert.ok(!full.includes(esc(words['prog.waiting.body'])), `${lang}: no AI-service claim`);
  assert.ok(full.includes('data-progression-waiting="SOURCE_PERMISSION_REQUIRED"'), `${lang}: code on the notice`);
  const badge = render(true);
  assert.ok(badge.includes(esc(words['prog.badge.hold'])), `${lang}: badge names the hold`);
  assert.ok(!badge.includes(esc(words['prog.badge.waiting'])), `${lang}: badge never says AI service`);
  // Another operator hold: the general administrator copy.
  job = { ...base, wait: wait('PROVIDER_AUTH_FAILURE', 'operator_hold') };
  assert.ok(render(false).includes(esc(words['prog.hold.operator.body'])), `${lang}: operator hold body`);
  // A transient wait (or a server without `wait`) keeps the AI-service copy.
  for (const transient of [{ ...base, wait: wait('PROVIDER_5XX', 'transient') }, base]) {
    job = transient;
    const html = render(false);
    assert.ok(html.includes(esc(words['prog.waiting.body'])), `${lang}: transient wait copy`);
    assert.ok(!html.includes(esc(words['prog.hold.source.body'])) && !html.includes(esc(words['prog.hold.operator.body'])), `${lang}: no hold copy`);
  }
  checks += 1;
}
console.log(`PASS wait cause rendered truthfully in ${checks} locales (source-permission hold, operator hold, transient wait)`);
