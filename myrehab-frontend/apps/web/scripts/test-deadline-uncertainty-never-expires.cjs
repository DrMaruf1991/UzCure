/* AN UNCERTAIN SERVER CLOCK NEVER BECOMES A CONFIRMED EXPIRY (ASTRA-R5-02 / OBS-01, run 5).

   Astra's reproduction: request sent 08:03:30 (monotonic 0); 20 s pass BEFORE
   the server stamps 08:03:50 and answers at once; deadline 08:04:00. At receipt
   10 s truly remain, but the send-time anchor estimated 08:04:10 and the screen
   said the limit had passed, in every language.

   Drives the real hook (useJobPoll) and the real deadline component:
   - the server time is kept as send/receive bounds; when they straddle the
     deadline the absolute deadline is stated ("until 08:04:00"), never "passed";
   - expiry is declared only once the EARLIEST possible server time is past it;
   - delay AFTER the stamp still shortens the countdown (130 s, not 150 s);
   - a fresh answer replaces the bounds; the estimate is not kept across polls.
   Run: node scripts/test-deadline-uncertainty-never-expires.cjs */
const assert = require('node:assert/strict');
const React = require('react');
const { renderToStaticMarkup } = require('react-dom/server');
const { createLoader, i18nOverride, dictionaries, html$, runner } = require('./support/tsx-harness.cjs');

const { check, finish } = runner('an uncertain server clock never becomes a confirmed expiry');
const DEADLINE = '2026-10-09T08:04:00Z';

function harness(responses) {
  const clock = { mono: 0 };
  const effects = []; const states = []; const timers = [];
  const react = {
    useState(initial) { const i = states.length; states.push(typeof initial === 'function' ? initial() : initial); return [states[i], (v) => { states[i] = typeof v === 'function' ? v(states[i]) : v; }]; },
    useRef: (value) => ({ current: value }),
    useEffect: (fn) => effects.push(fn),
    useCallback: (fn) => fn,
  };
  let call = 0;
  const apiFetch = async () => {
    const step = responses[call++];
    step.before?.(clock);
    return { ok: true, status: 200, headers: { get: () => null }, json: async () => { step.after?.(clock); return { job_id: 'synthetic-job', patient_id: 7, status: 'running', progress_step: 'assess', edit_count: 0, server_time: step.serverTime, generation_deadline_at: DEADLINE }; } };
  };
  const loader = createLoader({ react, '@/lib/api': { apiFetch } }, {
    document: { hidden: false, addEventListener() {}, removeEventListener() {} },
    window: { addEventListener() {}, removeEventListener() {} },
    setTimeout: (fn) => { timers.push(fn); return timers.length; },
    clearTimeout() {},
    performance: { now: () => clock.mono },
  });
  const poll = loader.load('src/lib/use-job-poll.ts');
  const { generationDeadlineState } = loader.load('src/lib/generation-deadline.ts');
  poll.useJobPoll('synthetic-job', { patientId: 7, until: () => false });
  const flush = async () => { for (let i = 0; i < 20; i += 1) await Promise.resolve(); };
  return {
    clock,
    async start() { effects.forEach((fn) => fn()); await flush(); },
    async next() { await timers.shift()(); await flush(); },
    anchor: () => states[2],
    view: () => generationDeadlineState({ generation_deadline_at: DEADLINE }, states[2], clock.mono, { running: true, confirmed: true }),
  };
}

const state = { lang: 'en' };
const ui = createLoader({ '@/lib/i18n': i18nOverride(state) }, { performance });
const { GenerationDeadline } = ui.load('src/components/uz/generation-deadline.tsx');

(async () => {
  {
    /* 20 s pass BEFORE the server stamps 08:03:50; the answer arrives at once. */
    const h = harness([{ serverTime: '2026-10-09T08:03:50Z', before: (c) => { c.mono += 20_000; } }]);
    await h.start();
    check('ASTRA-R5-02: a straddling estimate is not "passed"; the absolute deadline is stated', () => {
      const view = h.view();
      assert.notEqual(view.kind, 'passed');
      assert.equal(view.kind, 'uncertain');
      assert.equal(view.deadline, DEADLINE);
    });
    for (const lang of Object.keys(dictionaries)) {
      check(`${lang}: the rendered line states the deadline and never the expired sentence`, () => {
        state.lang = lang;
        const anchor = { ...h.anchor() };
        const realNow = performance.now();
        const shifted = { ...anchor, monotonicMs: anchor.monotonicMs - h.clock.mono + realNow, receivedMs: (anchor.receivedMs ?? anchor.monotonicMs) - h.clock.mono + realNow };
        const html = renderToStaticMarkup(React.createElement(GenerationDeadline, { deadlineAt: DEADLINE, running: true, confirmed: true, anchor: shifted }));
        assert.ok(!html.includes(html$(dictionaries[lang]['prog.deadline.passed'])), 'expired sentence shown');
        assert.match(html, /data-generation-deadline="uncertain"/);
      });
    }
    check('expiry is declared once the earliest possible server time is past the deadline', () => {
      h.clock.mono += 10_000;
      assert.equal(h.view().kind, 'passed');
    });
  }
  {
    /* Delay AFTER the stamp: 08:01:30 stamped at send, received 20 s later. */
    const h = harness([{ serverTime: '2026-10-09T08:01:30Z', after: (c) => { c.mono += 20_000; } }]);
    await h.start();
    check('delay after the stamp still shortens the countdown: 130 s, not 150 s', () => {
      assert.deepEqual([h.view().kind, h.view().seconds], ['remaining', 130]);
    });
  }
  {
    /* A slow poll then a fast one: the fast one's bounds replace the slow estimate. */
    const h = harness([
      { serverTime: '2026-10-09T08:03:30Z', before: (c) => { c.mono += 30_000; } },
      { serverTime: '2026-10-09T08:03:41Z', before: (c) => { c.mono += 100; } },
    ]);
    await h.start();
    h.clock.mono += 10_000;
    await h.next();
    check('a fresh answer replaces the bounds; the later estimate is not kept across polls', () => {
      const view = h.view();
      assert.equal(view.kind, 'remaining');
      assert.equal(view.seconds, 19);
    });
  }
  finish();
})();
