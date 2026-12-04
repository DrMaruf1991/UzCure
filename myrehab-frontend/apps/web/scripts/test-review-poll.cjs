/* N8 / UA-6 / OM-98 / H2-4.3: the plan review screen's own reads.
   (1) Its first read retried a 429 or 5xx three times and then showed the
       throttle as a final failure ("the plan result is unavailable").
   (2) Its network-error branch slept and retried with no check that the
       screen still existed: a doctor who navigated away kept polling.
   (3) While a job was `approving` it asked every 2 s on a fixed timer, after
       any error too, with no backoff and no Retry-After.
   Now the first read is readUntilAnswered (the poll's backoff, Retry-After,
   aborted with the screen), and `approving` is read by the one job poll.
   Run: node scripts/test-review-poll.cjs */
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const { createLoader, root, runner } = require('./support/tsx-harness.cjs');

const poll = createLoader({}, { window: { setTimeout, clearTimeout }, Response, Headers }).load('src/lib/use-job-poll.ts');
const { check, checkAsync, finish } = runner('review reads never give up on a throttle, never outlive the screen');
const gate = fs.readFileSync(path.join(root, 'src/components/doctor-plan-review-gate.tsx'), 'utf8');
const reply = (status, headers = {}) => new Response(JSON.stringify(status === 200 ? { job_id: 'j1', status: 'succeeded' } : { detail: 'x' }), { status, headers: { 'Content-Type': 'application/json', ...headers } });

check('the first read goes through readUntilAnswered, aborted when the screen goes', () => {
  assert.match(gate, /readUntilAnswered\(\s*\(signal\) => apiFetch\(`\/plans\/jobs\/\$\{encodeURIComponent\(jobId\)\}\$\{selectedPresentation\}`, \{ cache: 'default', signal \}\)/);
  // f2d8d5d1 added the read sequence (a stable ticket that refuses a stale answer): still aborted
  // with the screen, and an answer that is no longer the current read is never applied.
  assert.match(gate, /controller\.abort\(\);\s*\};\s*\}, \[jobId, session\.role, selectedPresentation, viewLanguage, readSequence\]\);/);
  assert.match(gate, /if \(!response \|\| !active \|\| !readSequence\.current\(readTicket\)\) return;/);
});
check('`approving` is read by the one job poll, not a fixed two-second loop', () => {
  assert.match(gate, /useJobPoll\(approvingJobId \?\? '', \{ enabled: Boolean\(approvingJobId\)/);
  assert.doesNotMatch(gate, /approvingTick/);
});

(async () => {
  await checkAsync('four throttles in a row, then the record: the record is returned (old: the 4th 429 was final)', async () => {
    const answers = [429, 429, 503, 429, 200];
    const slept = [];
    let asked = 0;
    const response = await poll.readUntilAnswered(async () => { asked += 1; return reply(answers.shift()); }, { sleep: async (ms) => { slept.push(ms); } });
    assert.equal(response.status, 200);
    assert.equal(asked, 5);
    assert.deepEqual(slept, [2000, 4000, 8000, 16000]);
  });
  await checkAsync('Retry-After is honoured', async () => {
    const answers = [reply(429, { 'Retry-After': '30' }), reply(200)];
    const slept = [];
    await poll.readUntilAnswered(async () => answers.shift(), { sleep: async (ms) => { slept.push(ms); } });
    assert.deepEqual(slept, [30000]);
  });
  await checkAsync('the backoff is capped at 60 s', async () => {
    const answers = Array.from({ length: 9 }, () => 503).concat([200]);
    const slept = [];
    await poll.readUntilAnswered(async () => reply(answers.shift()), { sleep: async (ms) => { slept.push(ms); } });
    assert.equal(Math.max(...slept), 60000);
  });
  await checkAsync('a network failure after the doctor left asks nothing more', async () => {
    const controller = new AbortController();
    let asked = 0;
    const response = await poll.readUntilAnswered(async () => { asked += 1; throw new TypeError('network'); }, {
      signal: controller.signal,
      sleep: async () => { controller.abort(); },
    });
    assert.equal(response, null);
    assert.equal(asked, 1);
  });
  await checkAsync('a definitive answer (404) is returned at once, not retried', async () => {
    let asked = 0;
    const response = await poll.readUntilAnswered(async () => { asked += 1; return reply(404); }, { sleep: async () => { throw new Error('no wait expected'); } });
    assert.equal(response.status, 404);
    assert.equal(asked, 1);
  });
  finish();
})();
