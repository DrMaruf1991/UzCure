/* R9 GUARD: the plan screen's self-check (lib/plan-condition) reports WHICH
   payload paths did not reach the screen, never WHAT they say. Its statement
   is written to DOM attributes (data-plan-condition, data-review-condition)
   and the console, where clinical prose must never appear. A unique synthetic
   clinical string is placed in every prose field of a plan that is not on the
   screen; it must not appear in the statement, and the workspace must log
   counts and paths only. */
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const { createLoader, runner, root } = require('./support/tsx-harness.cjs');
const loader = createLoader();
const { measurePlanCondition, createPlanConditionMeter, measureReviewCondition } = loader.load('src/lib/plan-condition.ts');
const { check, finish } = runner('plan condition statement carries no clinical text');

const SYNTHETIC = 'ZQX-SYNTHETIC-CLINICAL-7f3a warfarin 5 mg nightly after the left hip fracture';
const plan = {
  plan_metadata: { diagnosis_short: SYNTHETIC },
  phases: [{ phase_name: SYNTHETIC, goal: SYNTHETIC, exercises: [{ name: SYNTHETIC, instructions: SYNTHETIC, notes: SYNTHETIC }] }],
  medication_schedule: [{ medication: SYNTHETIC, notes: SYNTHETIC }],
  safety_alerts: [{ message: SYNTHETIC }],
  goals: [{ goal: SYNTHETIC }],
  findings: [{ code: 'X', detail: SYNTHETIC }],
};

check('a lost field is reported by path and field, without its text', () => {
  const condition = measurePlanCondition(plan, 'nothing of the plan is on this screen');
  assert.ok(condition.lost.length >= 6, `lost ${condition.lost.length}`);
  for (const loss of condition.lost) assert.deepEqual(Object.keys(loss).sort(), ['field', 'path']);
  assert.ok(!JSON.stringify(condition).includes('ZQX-SYNTHETIC'), 'the statement written to data-plan-condition carries clinical text');
});
check('the cached meter states the same, text-free', () => {
  const statement = JSON.stringify(createPlanConditionMeter(plan).measure('nothing on screen'));
  assert.ok(!statement.includes('ZQX-SYNTHETIC'));
});
check('the review statement carries ids and paths only', () => {
  const job = JSON.parse(fs.readFileSync(path.join(root, 'contracts/plan-review/1.2.0/fixtures/jobs/acute_review_invalidated.json')));
  const review = JSON.parse(JSON.stringify(job.review).replaceAll('"Review', `"${SYNTHETIC} Review`));
  const statement = JSON.stringify(measureReviewCondition(review, 'en', new Map()));
  assert.ok(!statement.includes('ZQX-SYNTHETIC'));
});
check('the workspace logs counts and paths, never the loss rows', () => {
  const source = fs.readFileSync(path.join(root, 'src/components/uz/plan-workspace.tsx'), 'utf8');
  const logs = [...source.matchAll(/console\.(?:warn|error|info|log|debug)\(([^;]*)\);/g)].map((m) => m[1]);
  for (const call of logs) assert.ok(!/condition\.lost\b(?!\.length|\.map\(\(loss\) => loss\.path\))/.test(call) && !/\.text\b/.test(call), `console call passes clinical rows: ${call}`);
});
finish();
