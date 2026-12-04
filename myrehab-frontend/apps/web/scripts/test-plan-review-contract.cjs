const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const { execFileSync } = require('node:child_process');
const { createLoader, runner, root } = require('./support/tsx-harness.cjs');
const { readPlanReview, readGenerationTiming } = createLoader().load('src/lib/plan-review-contract.ts');
const { check, finish } = runner('pinned server review contract');
const folder = path.join(root, 'contracts/plan-review/1.2.0');
const schema = JSON.parse(fs.readFileSync(path.join(folder, 'plan-review.schema.json')));
const fixtures = Object.fromEntries(fs.readdirSync(path.join(folder, 'fixtures/jobs')).map(name => [name, JSON.parse(fs.readFileSync(path.join(folder, 'fixtures/jobs', name)))]));
const fresh = () => structuredClone(fixtures['decisions_only.json']);
const unavailable = (job, reason = 'invalid') => {
  const actual = readPlanReview(job);
  assert.equal(actual.available, false);
  assert.equal(actual.reason, reason);
  assert.equal(Object.hasOwn(actual, 'review'), false, 'invalid payload must not escape as typed review');
};

check('package contains the complete pinned set of job fixtures (33 or more)', () => assert.ok(Object.keys(fixtures).length >= 33, String(Object.keys(fixtures).length)));
for (const [name, job] of Object.entries(fixtures)) {
  check(`${name}: every server value and ordered row passes through unchanged`, () => {
    const before = JSON.stringify(job);
    const parsed = readPlanReview(job);
    assert.equal(parsed.available, true);
    assert.equal(parsed.review, job.review);
    assert.equal(JSON.stringify(parsed.review), JSON.stringify(job.review));
    assert.equal(readGenerationTiming(job.timing), job.timing);
    assert.equal(JSON.stringify(job), before);
  });
}
check('missing, null and old-backend review remain unavailable', () => {
  for (const job of [null, undefined, {}, { review: null }, { result: {}, edit_count: 0 }]) unavailable(job, 'missing');
});
check('unknown version cannot be accepted as the nearest known version', () => {
  for (const version of ['plan-review/1.0.1', 'plan-review/2.0.0', '']) { const job = fresh(); job.review.contract_version = version; unavailable(job, 'unsupported_version'); }
});
check('revision must be present, a nonnegative integer and equal at all declared levels', () => {
  for (const revision of [undefined, null, '0', 0.5, -1, 1, NaN, Infinity]) { const job = fresh(); job.edit_count = revision; unavailable(job, 'revision_mismatch'); }
  for (const mutate of [job => job.review.revision++, job => job.review.readiness.revision++, job => job.review.decision_queue[0].revision++]) {
    const job = fresh(); mutate(job); unavailable(job, 'revision_mismatch');
  }
});
check('primitive and array payloads are not reviews', () => { for (const review of [false, true, 1, 'review', []]) unavailable({ edit_count: 0, review }); });
check('every required review/readiness/count/task/media field is required', () => {
  for (const [definition, get] of [
    ['PlanReview', j => j.review], ['Readiness', j => j.review.readiness], ['Counts', j => j.review.counts],
    ['DecisionItem', j => j.review.decision_queue[0]], ['ExerciseSemantics', j => j.review.exercises[0]],
    ['ExerciseMedia', j => j.review.exercises[0].media], ['DoseField', j => j.review.exercises[0].dose.sets],
    ['PlanField', j => j.review.plan_fields[0]],
  ]) for (const field of schema.$defs[definition].required) { const job = fresh(); delete get(job)[field]; unavailable(job); }
});
check('unknown fields at closed contract objects are refused rather than stripped', () => {
  for (const get of [j => j.review, j => j.review.readiness, j => j.review.counts, j => j.review.decision_queue[0], j => j.review.exercises[0].media, j => j.review.exercises[0].dose.sets, j => j.review.plan_fields[0], j => j.review.readiness.blockers[0].details]) {
    const job = fresh(); get(job).unrecognized = true; unavailable(job);
  }
});
check('unknown task/severity/action/media/dose/field enums fail closed', () => {
  for (const mutate of [j => j.review.decision_queue[0].kind = 'future_kind', j => j.review.decision_queue[0].severity = 'low',
    j => j.review.decision_queue[0].allowed_actions.push('auto_approve'), j => j.review.decision_queue[0].blocking_reason = 'UNKNOWN',
    j => j.review.exercises[0].media.state = 'available', j => j.review.exercises[0].dose.sets.state = 'verified',
    j => j.review.exercises[0].dose.sets.unit = 'kilogram', j => j.review.plan_fields[0].state = 'guessed']) {
    const job = fresh(); mutate(job); unavailable(job);
  }
});
check('schema scalar types are not coerced from strings or booleans', () => {
  for (const mutate of [j => j.review.readiness.approvable = 'true', j => j.review.readiness.ready_for_decision = 1,
    j => j.review.counts.total = '1', j => j.review.counts.total = 1.5, j => j.review.counts.by_kind.media = false,
    j => j.review.decision_queue[0].blocks_approval = 1, j => j.review.exercises[0].media.accepted_without_video = 'false',
    j => j.review.exercises[0].dose.sets.value = false]) { const job = fresh(); mutate(job); unavailable(job); }
});
check('unknown count dimension keys fail closed', () => {
  for (const dimension of ['by_kind', 'by_severity']) { const job = fresh(); job.review.counts[dimension].unknown = 1; unavailable(job); }
});
check('all 44 blocker reasons preserve their precise details and resolution shapes', () => {
  const base = fresh(); let checked = 0;
  for (const name of fs.readdirSync(path.join(folder, 'fixtures/refusals'))) {
    const body = JSON.parse(fs.readFileSync(path.join(folder, 'fixtures/refusals', name)));
    const definition = schema.$defs[`Blocker_${body.reason}`];
    if (!definition) continue;
    const job = structuredClone(base);
    const blocker = { reason: body.reason, details: body.details, resolution: 'approval_request' };
    job.review.readiness.blockers = [blocker];
    assert.equal(readPlanReview(job).available, true, body.reason);
    assert.equal(readPlanReview(job).review.readiness.blockers[0], blocker);
    checked++;
  }
  assert.equal(checked, Object.keys(schema.$defs).filter(key => key.startsWith('Blocker_')).length);
});
check('unknown blocker reason, wrong detail variant and unknown resolution fail closed', () => {
  for (const blocker of [
    { reason: 'UNKNOWN', details: {}, resolution: 'edit' },
    { reason: 'FINDING_DISPOSITION_MISSING', details: { paths: [] }, resolution: 'approval_request' },
    { reason: 'FINDING_DISPOSITION_MISSING', details: { finding_ids: [42] }, resolution: 'approval_request' },
    { reason: 'NO_EXERCISE', details: {}, resolution: 'auto_repair' },
  ]) { const job = fresh(); job.review.readiness.blockers = [blocker]; unavailable(job); }
});
check('server readiness, counts and severity are not recomputed or reconciled in the client', () => {
  const job = fresh(); job.review.readiness.approvable = true; job.review.readiness.ready_for_decision = false;
  job.review.counts.total = 777; job.review.counts.blocking = 555; job.review.decision_queue[0].severity = 'none';
  const parsed = readPlanReview(job); assert.equal(parsed.available, true);
  assert.equal(parsed.review.readiness.approvable, true); assert.equal(parsed.review.readiness.ready_for_decision, false);
  assert.equal(parsed.review.counts.total, 777); assert.equal(parsed.review.counts.blocking, 555);
  assert.equal(parsed.review.decision_queue[0].severity, 'none');
});
check('plan-review/1.2.0 dose cell: value is required, served unchanged and never guessed from result', () => {
  const job = fresh(); const cell = job.review.exercises[0].dose.sets;
  assert.equal(cell.state, 'stated'); assert.equal(typeof cell.value, 'number');
  assert.equal(readPlanReview(job).review.exercises[0].dose.sets.value, cell.value);
  const blank = fresh(); blank.review.exercises[0].dose.sets = { value: null, state: 'not_stated_ok', unit: 'count', reason: null };
  assert.equal(readPlanReview(blank).available, true);
  const absent = fresh(); delete absent.review.exercises[0].dose.sets.value; unavailable(absent);
  for (const state of ['inherited', 'unknown']) { const old = fresh(); old.review.exercises[0].dose.sets.state = state; unavailable(old); }
  const sourced = fresh(); sourced.review.exercises[0].dose.sets.source = 'plan'; unavailable(sourced);
});
check('plan-review/1.2.0 gate: every task names its gate and the counts carry by_gate; self_check is not a kind', () => {
  for (const job of Object.values(fixtures)) {
    const parsed = readPlanReview(job); assert.equal(parsed.available, true);
    for (const item of parsed.review.decision_queue) assert.ok(['safety_decision', 'editable_field', 'record'].includes(item.gate));
    const byGate = {}; for (const item of parsed.review.decision_queue) byGate[item.gate] = (byGate[item.gate] || 0) + 1;
    for (const [gate, n] of Object.entries(parsed.review.counts.by_gate)) assert.equal(n, byGate[gate] || 0, gate);
  }
  const noGate = fresh(); delete noGate.review.decision_queue[0].gate; unavailable(noGate);
  const badGate = fresh(); badGate.review.decision_queue[0].gate = 'blocking'; unavailable(badGate);
  const noByGate = fresh(); delete noByGate.review.counts.by_gate; unavailable(noByGate);
  const selfCheck = fresh(); selfCheck.review.decision_queue[0].kind = 'self_check'; unavailable(selfCheck);
});
check('plan-review/1.2.0 media: status is the lifecycle, state its legacy projection, quarantine_reason a code', () => {
  const job = structuredClone(fixtures['all_media_states.json']);
  assert.equal(readPlanReview(job).available, true);
  for (const row of job.review.exercises) { assert.ok(typeof row.media.status === 'string'); assert.ok(Object.hasOwn(row.media, 'quarantine_reason')); }
  const swapped = structuredClone(job); swapped.review.exercises[0].media.state = 'library_bound'; unavailable(swapped);
  const prose = structuredClone(job); prose.review.exercises[0].media.quarantine_reason = 'The URL is bad'; unavailable(prose);
});
check('arbitrary declared task details/current decisions retain their complete JSON', () => {
  const job = fresh(); job.review.decision_queue[0].details.extra = { list: [null, false, 0, 'source'] };
  job.review.decision_queue[0].current_decision = { opaque: { note: 'recorded' } };
  assert.equal(readPlanReview(job).available, true);
  assert.equal(readPlanReview(job).review.decision_queue[0].details, job.review.decision_queue[0].details);
});
check('non-JSON and circular values are rejected without executing or hanging', () => {
  for (const value of [undefined, () => true, NaN, Infinity, 1n]) { const job = fresh(); job.review.decision_queue[0].details.extra = value; unavailable(job); }
  const job = fresh(); job.review.decision_queue[0].details.loop = job.review; unavailable(job);
});
check('observational timing remains independent, including the expired fixture', () => {
  const job = structuredClone(fixtures['expired_timing.json']);
  assert.equal(readPlanReview(job).review.readiness.ready_for_decision, true);
  assert.equal(readGenerationTiming(job.timing).end_to_end_seconds, 300);
  job.timing.extra_observation = { status: 'recorded' };
  assert.equal(readGenerationTiming(job.timing), job.timing);
  job.timing.contract_version = 'generation-timing/2.0.0'; assert.equal(readGenerationTiming(job.timing), null);
});
check('generated types exactly match the pinned schema', () => execFileSync(process.execPath, [path.join(root, 'scripts/generate-plan-review-types.cjs'), '--check']));
check('runtime supports every assertion keyword used by reachable review/timing definitions', () => {
  const allowed = new Set(['$ref', 'type', 'const', 'enum', 'anyOf', 'oneOf', 'items', 'properties', 'required', 'additionalProperties', 'propertyNames', 'minimum', 'title', 'default', 'description', 'discriminator']);
  const visited = new Set();
  function walk(s) {
    for (const key of Object.keys(s)) assert.ok(allowed.has(key), `unimplemented schema keyword ${key}`);
    if (s.$ref) { const name = s.$ref.split('/').at(-1); if (!visited.has(name)) { visited.add(name); walk(schema.$defs[name]); } }
    Object.values(s.properties || {}).forEach(walk);
    for (const key of ['anyOf', 'oneOf']) (s[key] || []).forEach(walk);
    for (const key of ['items', 'propertyNames', 'additionalProperties']) if (typeof s[key] === 'object') walk(s[key]);
  }
  walk(schema.$defs.PlanReview); walk(schema.$defs.GenerationTiming);
});
finish();
{
  /* plan-review/1.2.0 (engine root V5): every exercise carries a server-stamped
     `occurrence_id`, echoed back unchanged on an edit. The edit sends the whole
     plan (POST /plans/jobs/{id}/edit, edited_result); its only projection strip
     is the server-computed applicability. */
  const { withoutApplicability } = createLoader().load('src/components/uz/plan-review/model.ts');
  const { check: echo, finish: done } = runner('an edit echoes every exercise occurrence_id unchanged');
  echo('withoutApplicability keeps occurrence_id on every exercise and drops only dose_applicability', () => {
    const plan = { phases: [{ exercises: [{ name: 'A', occurrence_id: 'ex-0123456789', dose_applicability: { sets: { state: 'stated' } } }, { name: 'B', occurrence_id: 'ex-abcdefabcd' }] }] };
    const sent = withoutApplicability(plan);
    assert.deepEqual(sent.phases[0].exercises.map((e) => e.occurrence_id), ['ex-0123456789', 'ex-abcdefabcd']);
    assert.equal(Object.hasOwn(sent.phases[0].exercises[0], 'dose_applicability'), false);
    assert.equal(plan.phases[0].exercises[0].dose_applicability.sets.state, 'stated', 'the screen copy is not mutated');
  });
  echo('no edit path writes or deletes occurrence_id', () => {
    const dir = path.join(root, 'src');
    const walk = (d) => fs.readdirSync(d, { withFileTypes: true }).flatMap((e) => e.isDirectory() ? walk(path.join(d, e.name)) : /\.tsx?$/.test(e.name) ? [path.join(d, e.name)] : []);
    const writers = walk(dir).filter((f) => /occurrence_id\s*=|delete\s+[\w.]*occurrence_id|occurrence_id:\s*(?:null|""|undefined)/.test(fs.readFileSync(f, 'utf8')));
    assert.deepEqual(writers, []);
  });
  done();
}
