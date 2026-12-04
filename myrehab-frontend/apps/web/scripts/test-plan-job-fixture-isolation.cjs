const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const { createHash } = require('node:crypto');
const { createLoader, runner } = require('./support/tsx-harness.cjs');
const { check, finish } = runner('plan job fixture ownership');
const { planJob, PLAN_RESULT } = createLoader().load('e2e/fixtures/rehab-generation.ts');

check('mutating one default job cannot alter existing or future jobs or the canonical fixture', () => {
  const original = structuredClone(PLAN_RESULT);
  const first = planJob();
  const second = planJob();
  first.result.__meta.presentation = { master_revision: 'a'.repeat(64) };
  first.result.phases[0].exercises[0].name = 'Changed synthetic exercise';
  first.result.plan_metadata.diagnosis_short = 'Changed synthetic diagnosis';
  // Normalize VM prototypes while comparing every nested fixture value.
  assert.deepEqual(structuredClone(second.result), original);
  assert.deepEqual(structuredClone(planJob().result), original);
  assert.deepEqual(structuredClone(PLAN_RESULT), original);
});

check('explicit caller-owned result overrides retain their intended contract', () => {
  const result = { synthetic: true };
  const job = planJob({ result, edit_count: 7 });
  assert.equal(job.result, result);
  assert.equal(job.edit_count, 7);
});

const exchangePath = path.join(__dirname, '../e2e/fixtures/atomic-activation/v1/exchange.json');
const captured = JSON.parse(fs.readFileSync(exchangePath, 'utf8'));
const loadExchange = body => createLoader({ './v1/exchange.json': body }).load('e2e/fixtures/atomic-activation/index.ts').atomicExchange();
const { readPlanReview } = createLoader().load('src/lib/plan-review-contract.ts');
const { readActivationReceipt } = createLoader().load('src/lib/job-contract.ts');

check('the real atomic exchange retains both whole jobs and server review values without transplant', () => {
  const exchange = loadExchange(captured);
  for (const [name, raw] of [['succeededJob', captured.succeeded_job], ['approvedJob', captured.approved_job]]) {
    assert.deepEqual(structuredClone(exchange[name]), raw);
    assert.equal(readPlanReview(exchange[name]).available, true);
    assert.equal(exchange[name].patient_id, 42);
  }
  assert.equal(exchange.succeededJob.review.readiness.approvable, true);
  assert.equal(captured.provenance.synthetic, true);
  assert.match(captured.provenance.backend_commit, /^[a-f0-9]{40}$/);
  assert.equal(captured.provenance.provider_calls, 0);
  assert.equal(createHash('sha256').update(fs.readFileSync(path.join(path.dirname(exchangePath), 'producer.py'))).digest('hex'),
    captured.provenance.source_sha256['tests/independence/test_export_bound_atomic_activation.py']);
});

check('each test receives its own complete exchange, including its nested result and review', () => {
  const first = loadExchange(captured);
  first.succeededJob.result.phases[0].exercises[0].name = 'Changed synthetic exercise';
  first.succeededJob.review.readiness.approvable = false;
  assert.deepEqual(structuredClone(loadExchange(captured).succeededJob), captured.succeeded_job);
});

for (const [name, mutate] of [
  ['missing review', body => { delete body.succeeded_job.review; }],
  ['wrong review revision', body => { body.succeeded_job.review.readiness.revision++; }],
  ['foreign patient', body => { body.succeeded_job.patient_id++; }],
  ['foreign reopened job', body => { body.approved_job.job_id += '-other'; }],
  ['wrong reopened revision', body => { body.approved_job.edit_count++; }],
  ['foreign receipt patient', body => { body.approve_response.body.patient_id++; }],
  ['foreign receipt job', body => { body.approve_response.body.job_id += '-other'; }],
  ['wrong delivered revision', body => { body.approve_response.body.activated_edit_count++; }],
]) check(`atomic acceptance input refuses ${name}`, () => {
  const copy = structuredClone(captured);
  mutate(copy);
  assert.throws(() => loadExchange(copy), /captured/);
});

check('legacy jobs retain missing review and cannot serve as approval acceptance inputs', () => {
  const legacy = createLoader().load('e2e/fixtures/job-records/index.ts').jobRecord('succeeded');
  assert.equal(readPlanReview(legacy).available, false);
  assert.equal(readPlanReview(legacy).reason, 'missing');
  const receipt = captured.approve_response.body;
  assert.equal(readActivationReceipt({ ...receipt, activated_edit_count: receipt.reviewed_edit_count + 1 }, receipt.job_id, 42), null);
});
const variantsPath = path.join(__dirname, '../e2e/fixtures/browser-variants/v1/exchange.json');
const variants = JSON.parse(fs.readFileSync(variantsPath, 'utf8'));
const loadVariants = body => createLoader({ './v1/exchange.json': body }).load('e2e/fixtures/browser-variants/index.ts');
// The historical exporter omitted its terminal newline. The authored repository
// copy appends exactly one LF; recover and bind the actual captured bytes.
function originalInputBytes(copy, expectedHash) {
  assert.ok(copy.at(-1) === 0x0a && copy.at(-2) !== 0x0a && copy.at(-2) !== 0x0d,
    'The captured input source copy must append exactly one LF');
  const original = copy.subarray(0, copy.length - 1);
  assert.equal(createHash('sha256').update(original).digest('hex'), expectedHash,
    'The reconstructed original input must retain its captured hash');
  assert.deepEqual(JSON.parse(copy.toString('utf8')), JSON.parse(original.toString('utf8')));
  return original;
}

check('current browser fixtures retain whole server jobs and real revision0 to1 edit', () => {
  const owner = loadVariants(variants);
  for (const name of ['default_job', 'russian_job', 'media_job']) {
    assert.deepEqual(structuredClone(owner.browserJob(name)), variants.variants[name].succeeded_job);
    assert.equal(readPlanReview(owner.browserJob(name)).available, true);
    assert.ok(variants.variants[name].original_schema_errors.length > 0);
  }
  const edit = owner.browserEditExchange();
  assert.equal(edit.job.edit_count, 0);
  assert.equal(edit.editedJob.edit_count, 1);
  assert.deepEqual(structuredClone(edit.editedJob), variants.variants.default_job.edited_job);
  const changed = owner.browserJob();
  changed.review.readiness.approvable = false;
  assert.deepEqual(structuredClone(owner.browserJob()), variants.variants.default_job.succeeded_job);
});

check('current browser provenance binds exact producer, raw inputs and declared completions', () => {
  assert.equal(createHash('sha256').update(fs.readFileSync(variantsPath)).digest('hex'),
    'eabd8eb8bba4a7032b006b2a76816c85cfa5f4edf14a04948dfd5dde4abffd10');
  for (const [file, hash] of [['producer.py', variants.provenance.source_sha256['tests/independence/test_export_legacy_owner_variants.py']],
    ['inputs.json', variants.provenance.input_sha256], ['completions.json', variants.provenance.completion_sha256]]) {
    const copy = fs.readFileSync(path.join(path.dirname(variantsPath), file));
    const source = file === 'inputs.json' ? originalInputBytes(copy, hash) : copy;
    assert.equal(createHash('sha256').update(source).digest('hex'), hash);
  }
  assert.equal(variants.provenance.provider_calls, 0);
  const negative = variants.variants.media_job.empty_safety_negative;
  assert.equal(negative.approve_response.status, 409);
  assert.equal(negative.approve_response.body.reason, 'REQUIRED_SECTION_BLANK');
  assert.equal(readPlanReview(negative.succeeded_job).available, true);
  assert.equal(negative.succeeded_job.review.readiness.approvable, false);
  assert.equal(variants.variants.russian_job.native_format_negative.exception_class, 'ValueError');
  assert.equal(variants.variants.russian_job.native_format_negative.reason, 'numeric prose drift');
});

for (const [name, mutate] of [
  ['missing review', body => { delete body.variants.default_job.succeeded_job.review; }],
  ['foreign patient', body => { body.variants.default_job.succeeded_job.patient_id = 43; }],
  ['wrong review revision', body => { body.variants.russian_job.succeeded_job.review.revision++; }],
  ['stale edit readback', body => { body.variants.default_job.edited_job = body.variants.default_job.succeeded_job; }],
  ['foreign edit reply', body => { body.variants.default_job.edit_response.body.job_id = 'foreign-job'; }],
  ['foreign media receipt', body => { body.variants.media_job.approve_response.body.patient_id++; }],
  ['wrong activation revision', body => { body.variants.media_job.approve_response.body.activated_edit_count++; }],
  ['incomplete producer', body => { body.variant_errors = { media_job: 'failed' }; }],
]) check(`current browser fixture refuses ${name}`, () => {
  const copy = structuredClone(variants);
  mutate(copy);
  assert.throws(() => loadVariants(copy), /captured/);
});
const extras = JSON.parse(fs.readFileSync(path.join(path.dirname(variantsPath), 'extra-exchanges.json'), 'utf8'));
const loadExtras = body => createLoader({ './v1/extra-exchanges.json': body }).load('e2e/fixtures/browser-variants/index.ts');
check('additional cases bind their real producer and preserve each independent whole edit/readback', () => {
  assert.equal(createHash('sha256').update(fs.readFileSync(path.join(path.dirname(variantsPath), 'extra-exchanges.json'))).digest('hex'),
    '24989b239bc204678086a5572836ac8908108512ee2ae1eb831182612ae78d10');
  const owner = loadExtras(extras);
  assert.equal(extras.provenance.producer_sha256, variants.provenance.source_sha256['tests/independence/test_export_legacy_owner_variants.py']);
  assert.equal(extras.provenance.input_sha256, variants.provenance.input_sha256);
  assert.equal(extras.provenance.completion_sha256, variants.provenance.completion_sha256);
  for (const name of ['required_days_gap', 'move_first_exercise', 'whole_prescription']) {
    const captured = owner.browserExtraEdit(name);
    assert.deepEqual(structuredClone(captured.job), extras.variants[name].succeeded_job);
    assert.deepEqual(structuredClone(captured.editedJob), extras.variants[name].edited_job);
    assert.equal(captured.job.edit_count, 0);
    assert.equal(captured.editedJob.edit_count, 1);
  }
  assert.deepEqual(structuredClone(owner.browserDecisionExchange().job), extras.variants.decisions_only.succeeded_job);
});
check('unanswered media was actually activated without fabricating acceptance and optional rest stays optional', () => {
  assert.equal(Object.hasOwn(variants.variants.media_job.approve_request, 'media_accepted_without_video'), false);
  assert.equal(variants.variants.media_job.unanswered_media_closed_without_fabricated_acceptance, true);
  const dose = extras.variants.required_days_gap.succeeded_job.review.exercises.find(exercise => exercise.path === 'phases.0.exercises.2').dose;
  assert.equal(dose.days_per_week.state, 'missing');
  assert.equal(dose.rest_seconds.state, 'not_stated_ok');
  assert.equal(extras.variants.decisions_only.stop_negative.response.body.reason, 'FINDING_STOPPED');
});
for (const [name, mutate] of [
  ['foreign whole-edit patient', body => { body.variants.whole_prescription.succeeded_job.patient_id++; }],
  ['foreign moved job', body => { body.variants.move_first_exercise.edited_job.job_id = 'foreign'; }],
  ['missing dose review', body => { delete body.variants.required_days_gap.succeeded_job.review; }],
  ['stale dose revision', body => { body.variants.required_days_gap.edited_job.edit_count = 0; }],
  ['foreign decision receipt', body => { body.variants.decisions_only.approve_response.body.patient_id++; }],
  ['foreign decision replay', body => { body.variants.decisions_only.activation_response.body.plan_id++; }],
]) check(`additional browser fixture refuses ${name}`, () => {
  const copy = structuredClone(extras); mutate(copy);
  assert.throws(() => loadExtras(copy), /captured/);
});
const workspaceDir = path.join(__dirname, '../e2e/fixtures/workspace-variants');
const workspace = JSON.parse(fs.readFileSync(path.join(workspaceDir, 'exchange.json'), 'utf8'));
const loadWorkspace = body => createLoader({ './exchange.json': body }).load('e2e/fixtures/workspace-variants/index.ts');
check('workspace provenance binds the successful real PG capture and every overlay input byte', () => {
  assert.equal(createHash('sha256').update(fs.readFileSync(path.join(workspaceDir, 'exchange.json'))).digest('hex'),
    '278e6b542d2dd683c87b89dbf4eafb1b596ecedb7f9185304012f26ed7d94002');
  const proof = JSON.parse(fs.readFileSync(path.join(workspaceDir, 'capture-proof.json'), 'utf8'));
  const overlay = JSON.parse(fs.readFileSync(path.join(workspaceDir, 'overlay-manifest.json'), 'utf8'));
  assert.equal(proof.exit_code, 0);
  assert.deepEqual(proof.summary, { tests: 1, failures: 0, errors: 0, skipped: 0 });
  assert.equal(proof.overlay_sha256, overlay.archive_sha256);
  assert.equal(proof.cleanup.length, 2);
  assert.ok(proof.cleanup.every(container => container.removed && container.confirmed_absent));
  const files = { 'test_export_workspace_variants.py': 'producer.py', 'test_export_legacy_owner_variants.py': 'legacy-helper.py',
    'workspace-owner-inputs.json': 'inputs.json', 'workspace-demonstration.webm': 'demonstration.webm' };
  for (const row of overlay.files) {
    const local = files[path.basename(row.path)]; assert.ok(local);
    assert.equal(createHash('sha256').update(fs.readFileSync(path.join(workspaceDir, local))).digest('hex'), row.sha256);
  }
  for (const [file, hash] of [['producer.py', workspace.provenance.producer_sha256], ['inputs.json', workspace.provenance.input_sha256], ['demonstration.webm', workspace.provenance.video_sha256]])
    assert.equal(createHash('sha256').update(fs.readFileSync(path.join(workspaceDir, file))).digest('hex'), hash);
  const input = JSON.parse(fs.readFileSync(path.join(workspaceDir, 'inputs.json'), 'utf8'));
  const legacy = fs.readFileSync(path.join(workspaceDir, 'legacy-source.json'));
  assert.equal(createHash('sha256').update(legacy).digest('hex'), input.source_sha256);
  assert.deepEqual(JSON.parse(legacy), JSON.parse(fs.readFileSync(path.join(__dirname, '../e2e/fixtures/job-records/v1/succeeded.json'), 'utf8')));
  assert.equal(workspace.provenance.provider_calls, 0);
});
check('same-name occurrences preserve distinct doses and only the intended occurrence is edited', () => {
  const owner = loadWorkspace(workspace);
  const exchange = owner.workspaceEditExchange();
  assert.deepEqual(structuredClone(exchange.job), workspace.variants.workspace.job);
  assert.deepEqual(structuredClone(exchange.editedJob), workspace.variants.workspace.edited_job);
  const before = exchange.job.result.phases[0].exercises;
  const after = exchange.editedJob.result.phases[0].exercises;
  assert.equal(before[0].name, before[1].name);
  assert.deepEqual([before[0].sets, before[0].reps, before[1].sets, before[1].reps], [3, 8, 2, 5]);
  assert.deepEqual([after[0].sets, after[0].reps, after[1].sets, after[1].reps], [3, 8, 4, 5]);
  exchange.job.result.phases[0].exercises[0].sets = 999;
  assert.deepEqual(structuredClone(owner.workspaceJob()), workspace.variants.workspace.job);
});
for (const [name, mutate] of [
  ['foreign patient', body => { body.variants.workspace.job.patient_id++; }],
  ['missing review', body => { delete body.variants.locations.job.review; }],
  ['stale edited revision', body => { body.variants.workspace.edited_job.edit_count = 0; }],
  ['foreign confirmed job', body => { body.variants.media.confirmed_job.job_id = 'foreign'; }],
  ['foreign preview patient', body => { body.variants.media.preview.body.patient_id++; }],
  ['different confirmed asset', body => { body.variants.media.confirm.body.asset_id = 'foreign'; }],
  ['different inspection revision', body => { body.variants.media.inspect.body.edit_count++; }],
]) check(`workspace capture refuses ${name}`, () => {
  const body = structuredClone(workspace); mutate(body);
  assert.throws(() => loadWorkspace(body), /capture/);
});
const longCapture = JSON.parse(fs.readFileSync(path.join(workspaceDir, 'long-rejection.json'), 'utf8'));
const loadLong = body => createLoader({ './long-rejection.json': body }).load('e2e/fixtures/workspace-variants/long-rejection.ts').longRejectionExchange();
check('one-click long-plan closure binds the exact empty UI request and real server closure without activation', () => {
  assert.equal(createHash('sha256').update(fs.readFileSync(path.join(workspaceDir, 'long-rejection.json'))).digest('hex'),
    '7a9822d8fd9422143f485966013b49d5cddff4b4f4b1cfb562e42ab0a9549119');
  const exchange = loadLong(longCapture);
  assert.deepEqual(structuredClone(exchange.job), longCapture.succeeded_job);
  assert.deepEqual(structuredClone(exchange.rejectedJob), longCapture.rejected_job);
  assert.deepEqual(structuredClone(exchange.request), {});
  assert.equal(exchange.rejectedJob.status, 'rejected');
  assert.equal(longCapture.activation_response.status, 404);
  assert.equal(longCapture.provenance.persisted_plans, 0);
  assert.equal(longCapture.provenance.activation_receipts, 0);
});
for (const [name, mutate] of [
  ['missing whole review', body => { delete body.succeeded_job.review; }],
  ['foreign rejected patient', body => { body.rejected_job.patient_id++; }],
  ['changed rejected revision', body => { body.rejected_job.edit_count++; }],
]) check(`long-plan capture refuses ${name}`, () => {
  const body = structuredClone(longCapture); mutate(body);
  assert.throws(() => loadLong(body), /exchange/);
});
check('all three safety capture producers retain their exact cross-platform provenance bytes', () => {
  const directory = path.join(__dirname, '../e2e/fixtures/zero-phase-safety');
  for (const [exchangeFile, producerFile, source] of [
    ['atomic-exchange.json', 'atomic-producer.py', 'test_export_safety_atomic_activation.py'],
    ['empty-rejection-exchange.json', 'empty-rejection-producer.py', 'test_export_long_empty_rejection.py'],
    ['exchange.json', 'producer.py', 'test_export_zero_phase_safety_contract.py'],
  ]) {
    const captured = JSON.parse(fs.readFileSync(path.join(directory, 'v1', exchangeFile), 'utf8'));
    assert.equal(createHash('sha256').update(fs.readFileSync(path.join(directory, producerFile))).digest('hex'),
      captured.provenance.source_sha256[`tests/independence/${source}`]);
  }
});
for (const [name, mutate] of [
  ['missing appended LF', bytes => bytes.subarray(0, bytes.length - 1)],
  ['double appended LF', bytes => Buffer.concat([bytes, Buffer.from('\n')])],
  ['CRLF substitution', bytes => Buffer.concat([bytes.subarray(0, bytes.length - 1), Buffer.from('\r\n')])],
  ['changed payload', bytes => Buffer.from(bytes.toString('utf8').replace('"synthetic": true', '"synthetic": false'))],
]) check(`captured input transport refuses ${name}`, () => {
  const copy = fs.readFileSync(path.join(path.dirname(variantsPath), 'inputs.json'));
  assert.throws(() => originalInputBytes(mutate(copy), variants.provenance.input_sha256), /captured|original input/);
});
finish();
