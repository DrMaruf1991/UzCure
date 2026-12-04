/* R10 GUARD: ONE identity/schema decoder for every read of a job.
   lib/job-contract readJobRecord refuses another job, another patient, a
   malformed identity/revision/body and a revision older than the reader holds;
   every GET /plans/jobs/{id} reader in src passes its body through it (the
   review screen's first read used to cast the JSON). */
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const { createLoader, runner, root } = require('./support/tsx-harness.cjs');
const { readJobRecord } = createLoader().load('src/lib/job-contract.ts');
const { check, finish } = runner('one job read decoder');

const job = { job_id: 'job0000000001', status: 'succeeded', progress_step: 'done', patient_id: 7, edit_count: 3, result: { phases: [] } };
check('accepts this job', () => assert.ok(readJobRecord(job, job.job_id, 7, { minRevision: 3, requireResult: true })));
check('refuses another job or patient', () => {
  assert.equal(readJobRecord(job, 'job0000000002'), null);
  assert.equal(readJobRecord(job, job.job_id, 8), null);
});
check('refuses a malformed identity, revision or body', () => {
  for (const bad of [{ patient_id: '7' }, { patient_id: 0 }, { edit_count: -1 }, { edit_count: 2.5 }, { edit_count: '3' }, { result: [] }, { result: 'plan' }, { review: [] }, { status: 'thinking' }, { progress_step: 3 }]) {
    assert.equal(readJobRecord({ ...job, ...bad }, job.job_id), null, JSON.stringify(bad));
  }
});
check('refuses a revision older than the reader holds, and a read-back without a plan', () => {
  assert.equal(readJobRecord(job, job.job_id, 7, { minRevision: 4 }), null);
  assert.equal(readJobRecord({ ...job, edit_count: undefined }, job.job_id, 7, { minRevision: 0 }), null);
  assert.equal(readJobRecord({ ...job, result: null }, job.job_id, 7, { requireResult: true }), null);
});
check('every job read in src goes through readJobRecord; none casts the body', () => {
  const offenders = [];
  const walk = (dir) => {
    for (const entry of fs.readdirSync(dir, { withFileTypes: true })) {
      const file = path.join(dir, entry.name);
      if (entry.isDirectory()) { walk(file); continue; }
      if (!/\.(ts|tsx)$/.test(entry.name)) continue;
      const text = fs.readFileSync(file, 'utf8');
      if (/await response\.json\(\)\)? as (Job|JobRecord)\b/.test(text)) offenders.push(`${path.relative(root, file)}: casts a job body`);
      /* A GET of exactly /plans/jobs/{id} (optionally ?presentation_language) must be decoded in the same file. */
      const calls = [...text.matchAll(/apiFetch\((?:`\/plans\/jobs\/\$\{encodeURIComponent\([^)]*\)\}(?:\$\{selectedPresentation\})?`|"\/plans\/jobs\/" \+ encodeURIComponent\([^)]*\))\s*,([^\n]*)/g)];
      /* A call with an explicit non-GET method (cancel = DELETE) is not a read. */
      const reads = calls.some((call) => !/method:\s*["'](?:DELETE|POST|PUT|PATCH)["']/.test(call[1]));
      if (reads && !text.includes('readJobRecord(')) offenders.push(`${path.relative(root, file)}: reads a job without readJobRecord`);
    }
  };
  walk(path.join(root, 'src'));
  assert.deepEqual(offenders, [], offenders.join('; '));
});
check('outcome must be a string and an expected patient must be present',()=>{
 assert.equal(readJobRecord({...job,outcome:['completed']},job.job_id),null);
 assert.equal(readJobRecord({...job,patient_id:undefined},job.job_id,7),null);
 assert.equal(readJobRecord({...job,patient_id:null},job.job_id,7),null);
 assert.ok(readJobRecord({...job,patient_id:undefined},job.job_id)); // Legacy unscoped read remains supported.
});
finish();
