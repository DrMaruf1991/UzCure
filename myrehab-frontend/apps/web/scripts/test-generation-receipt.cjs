/* UA-1 / AGENT-E E-10: the browser gave up on POST /plans/jobs at apiFetch's
   12 s default while admission committed the job later; the composer asked
   for the receipt once, at once, and on that miss said it did not know —
   for a job that existed. The request now waits for admission, and an
   unanswered one asks for its receipt on a bounded schedule until the job
   appears. Run: node scripts/test-generation-receipt.cjs */
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const { createLoader, root, runner } = require('./support/tsx-harness.cjs');

const receipt = createLoader().load('src/lib/generation-receipt.ts');
const { checkAsync, check, finish } = runner('a job that exists is opened, not reported unknown');
const composer = fs.readFileSync(path.join(root, 'src/components/doctor-plans-gate.tsx'), 'utf8');

check('the Generate request waits for admission, not the 12 s default', () => {
  assert.ok(receipt.GENERATION_ADMISSION_TIMEOUT_MS >= 45_000);
  const post = /apiFetch\('\/plans\/jobs', \{[\s\S]*?method: 'POST'[\s\S]*?\}, ([A-Z_]+)\)/.exec(composer);
  assert.ok(post, 'POST /plans/jobs names its timeout');
  assert.equal(post[1], 'GENERATION_ADMISSION_TIMEOUT_MS');
});
check('an unanswered Generate recovers its receipt on the bounded schedule', () => {
  assert.match(composer, /const ask = \(\) => recoverReceipt\(/);
  assert.match(composer, /awaitReceipt\(ask, \{\s*delays: RECEIPT_RECOVERY_DELAYS_MS\.slice\(1\)/);
  assert.ok(receipt.RECEIPT_RECOVERY_DELAYS_MS.length > 1);
  assert.ok(receipt.RECEIPT_RECOVERY_DELAYS_MS.reduce((a, b) => a + b, 0) >= 30_000);
});

(async () => {
  await checkAsync('a receipt that appears on the third read is returned (admission committed late)', async () => {
    const answers = [null, null, { job_id: 'job-late', status: 'queued' }];
    const slept = [];
    const found = await receipt.awaitReceipt(async () => answers.shift() ?? null, { sleep: async (ms) => { slept.push(ms); } });
    assert.deepEqual(found, { job_id: 'job-late', status: 'queued' });
    assert.deepEqual(slept, Array.from(receipt.RECEIPT_RECOVERY_DELAYS_MS.slice(1, 3)));
  });
  await checkAsync('no receipt after the whole schedule is null (unknown, never "nothing saved")', async () => {
    let asked = 0;
    const found = await receipt.awaitReceipt(async () => { asked += 1; return null; }, { sleep: async () => undefined });
    assert.equal(found, null);
    assert.equal(asked, receipt.RECEIPT_RECOVERY_DELAYS_MS.length);
  });
  await checkAsync('a doctor who moved on (patient changed, screen left) stops the reads', async () => {
    let asked = 0;
    let wanted = true;
    const found = await receipt.awaitReceipt(async () => { asked += 1; wanted = false; return null; }, { sleep: async () => undefined, stillWanted: () => wanted });
    assert.equal(found, null);
    assert.equal(asked, 1);
  });
  finish();
})();
