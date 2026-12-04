/* THE COUNTDOWN CAN ONLY SHRINK: THE POLL'S CLOCK IS MONOTONIC AND TAKEN AT SEND.

   THE DEFECT THIS GUARDS (independent audit OBS-01, run 4, 2026-10-09). The
   poll paired the server's server_time with Date.now() at RECEIPT. A response
   that took 20 s to arrive showed 150 s left when only 130 s remained by the
   server's clock, and moving the computer's clock back put 30 s more on the
   countdown. A cached (304) body carries the server_time of whenever it was
   first stored, which anchors the clock in the past.

   Drives the real hook (src/lib/use-job-poll.ts useJobPoll) with a controlled
   monotonic clock (performance.now), a separately controlled wall clock
   (Date.now) and a scripted apiFetch, then the real deadline rule
   (src/lib/generation-deadline.ts):
   - the anchor is the stamp paired with the monotonic time the request was
     SENT: a 20 s response shows 130 s at its arrival, not 150 s;
   - a wall-clock change (back or forward) changes nothing;
   - the first read bypasses the HTTP cache (cache: "reload"); later reads may
     revalidate (cache: "default");
   - a later answer that would put the server's clock EARLIER (a cached or
     slower stamp) never adds time; a fresher one is adopted;
   - without a monotonic clock no countdown is drawn: the deadline is stated.
   Run: node scripts/test-poll-clock-monotonic.cjs */
const assert = require('node:assert/strict');
const { createLoader, runner } = require('./support/tsx-harness.cjs');

const { check, finish } = runner('the poll clock is monotonic and only shortens the countdown');
const DEADLINE = '2026-10-09T08:04:00Z';

function harness(responses, { performanceAvailable = true } = {}) {
  const clock = { mono: 0, wall: Date.parse('2026-10-09T08:01:30Z') };
  const effects = []; const states = []; const timers = []; const requests = [];
  class FakeDate extends Date { static now() { return clock.wall; } }
  const react = {
    useState(initial) { const i = states.length; states.push(typeof initial === 'function' ? initial() : initial); return [states[i], (v) => { states[i] = typeof v === 'function' ? v(states[i]) : v; }]; },
    useRef: (value) => ({ current: value }),
    useEffect: (fn) => effects.push(fn),
    useCallback: (fn) => fn,
  };
  let call = 0;
  const apiFetch = async (_path, init) => {
    const step = responses[call++];
    requests.push({ cache: init.cache, sentAtMono: clock.mono });
    step.during?.(clock);
    return { ok: true, status: 200, headers: { get: () => null }, json: async () => ({ job_id: 'synthetic-job', patient_id: 7, status: 'running', progress_step: 'assess', edit_count: 0, server_time: step.serverTime, generation_deadline_at: DEADLINE }) };
  };
  const globals = {
    Date: FakeDate,
    document: { hidden: false, addEventListener() {}, removeEventListener() {} },
    window: { addEventListener() {}, removeEventListener() {} },
    setTimeout: (fn) => { timers.push(fn); return timers.length; },
    clearTimeout() {},
  };
  if (performanceAvailable) globals.performance = { now: () => clock.mono };
  const loader = createLoader({ react, '@/lib/api': { apiFetch } }, globals);
  const poll = loader.load('src/lib/use-job-poll.ts');
  const { generationDeadlineState } = loader.load('src/lib/generation-deadline.ts');
  poll.useJobPoll('synthetic-job', { patientId: 7, until: () => false });
  const flush = async () => { for (let i = 0; i < 20; i += 1) await Promise.resolve(); };
  return {
    clock, requests, poll,
    async start() { effects.forEach((fn) => fn()); await flush(); },
    async next() { const fn = timers.shift(); assert.ok(fn, 'no read was scheduled'); await fn(); await flush(); },
    anchor: () => states[2],
    remaining: (mono = clock.mono) => generationDeadlineState({ generation_deadline_at: DEADLINE }, states[2], mono, { running: true, confirmed: true }),
  };
}

(async () => {
  await (async () => {
    const h = harness([{ serverTime: '2026-10-09T08:01:30Z', during: (c) => { c.mono += 20_000; c.wall += 20_000; } }]);
    await h.start();
    check('a 20 s response is anchored at its SEND time: 130 s at arrival, never 150 s', () => {
      assert.deepEqual({ ...h.anchor() }, { serverMs: Date.parse('2026-10-09T08:01:30Z'), monotonicMs: 0, receivedMs: 20_000 });
      const view = h.remaining();
      assert.equal(view.kind, 'remaining');
      assert.equal(view.seconds, 130);
    });
    check('a wall-clock change, back or forward, changes nothing', () => {
      h.clock.wall -= 60_000;
      assert.equal(h.remaining().seconds, 130);
      h.clock.wall += 3_600_000;
      assert.equal(h.remaining().seconds, 130);
      h.clock.mono += 30_000;
      assert.equal(h.remaining().seconds, 100, 'only monotonic time counts down');
    });
    check('the first read bypasses the HTTP cache', () => {
      assert.equal(h.requests[0].cache, 'reload');
      assert.equal(h.requests[0].sentAtMono, 0);
    });
  })();

  await (async () => {
    const h = harness([
      { serverTime: '2026-10-09T08:01:30Z', during: (c) => { c.mono += 1_000; } },
      /* 10 s later a revalidated body with a stamp from long before: cached. */
      { serverTime: '2026-10-09T08:00:05Z', during: (c) => { c.mono += 500; } },
      /* Then a fresh answer that puts the server's clock later than the anchor. */
      { serverTime: '2026-10-09T08:01:55Z', during: (c) => { c.mono += 200; } },
    ]);
    await h.start();
    const first = h.remaining().seconds;
    h.clock.mono += 10_000;
    await h.next();
    check('later reads may revalidate the cache', () => assert.equal(h.requests[1].cache, 'default'));
    check('an answer that would put the server clock earlier never adds time', () => {
      assert.equal(h.anchor().serverMs, Date.parse('2026-10-09T08:01:30Z'));
      assert.ok(h.remaining().seconds <= first - 10, `${h.remaining().seconds} > ${first - 10}`);
    });
    h.clock.mono += 2_000;
    await h.next();
    check('a fresher stamp that puts the server clock later is adopted', () => {
      assert.equal(h.anchor().serverMs, Date.parse('2026-10-09T08:01:55Z'));
      assert.equal(h.remaining().seconds, 125);
    });
  })();

  await (async () => {
    const h = harness([{ serverTime: '2026-10-09T08:01:30Z' }], { performanceAvailable: false });
    await h.start();
    check('without a monotonic clock no countdown is drawn; the deadline is stated', () => {
      assert.equal(h.anchor(), null);
      const view = h.remaining(Number.NaN);
      assert.equal(view.kind, 'unanchored');
      assert.equal(view.deadline, DEADLINE);
    });
  })();
  finish();
})();
