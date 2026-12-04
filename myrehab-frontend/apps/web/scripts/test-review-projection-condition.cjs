const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const { createLoader, runner, root } = require('./support/tsx-harness.cjs');
const loader = createLoader();
const { measureReviewCondition, measurePlanCondition, countUnrecognizedPlanFields } = loader.load('src/lib/plan-condition.ts');
const { reviewQueuePresentation } = loader.load('src/lib/plan-review-queue.ts');
const { check, finish } = runner('review projection and unrecognized plan content condition');
const job = JSON.parse(fs.readFileSync(path.join(root, 'contracts/plan-review/1.2.0/fixtures/jobs/acute_review_invalidated.json')));
function shown(review, lang) {
 return new Map(reviewQueuePresentation(review,lang).rows.map(row => [row.task.id,[row.title,row.context,row.severity,row.blocking,row.decision,row.invalidation].filter(Boolean).join('\n')]));
}
check('all localized task projections measured, including invalidation, in all four languages',()=>{
 for(const lang of ['en','ru','uz','uz-Cyrl']) {
  const result=measureReviewCondition(job.review,lang,shown(job.review,lang));
  assert.equal(result.scope,'localized_decision_queue');assert.equal(result.revision,2);
  // The real current contract has one acute task; ordinary safety prose is
  // no longer a second approval task. Its five projected fields all count
  // (UI-R1, be877815: the positional context line is not a record projection).
  assert.equal(result.checked,5);assert.equal(result.lost.length,0);
 }
});
check('missing invalidation has exact review path even though result prose measure cannot see it',()=>{
 const rows=reviewQueuePresentation(job.review,'en').rows;
 const text=shown(job.review,'en');text.set(rows[0].task.id,text.get(rows[0].task.id).replace(rows[0].invalidation,''));
 const losses=measureReviewCondition(job.review,'en',text).lost;
 assert.equal(losses.length,1);assert.equal(losses[0].path,'review.decision_queue.0.details.invalidated');
 assert.equal(measurePlanCondition({},'').lost.length,0);
});
check('text on a different task never conceals missing invalidation or decision',()=>{
 const text=shown(job.review,'en');const first=job.review.decision_queue[0].id;
 text.set('unrelated-task-id',text.get(first));text.delete(first);
 assert.equal(measureReviewCondition(job.review,'en',text).lost.filter(loss=>loss.task_id===first).length,5);
});
check('raw arbitrary details and operator values do not become expected visible content or leak',()=>{
 const review=structuredClone(job.review);review.decision_queue[0].details.operator_secret='DO NOT DISPLAY THIS VALUE';
 const result=measureReviewCondition(review,'en',shown(review,'en'));
 assert.equal(result.lost.length,0);assert.ok(!JSON.stringify(result).includes('DO NOT'));
});
check('unknown content cannot silently claim complete supported rendering',()=>{
 const result={future_specialty_section:{clinical_prose:'A new instruction that is not rendered'}};
 assert.equal(measurePlanCondition(result,'').lost.length,0);
 assert.equal(countUnrecognizedPlanFields(result),1);
});
check('unrecognized fields report only count, never key text, values, or engine metadata',()=>{
 assert.equal(countUnrecognizedPlanFields({'PRIVATE KEY CONTENT':{secret:'PRIVATE VALUE'},__meta:{secret:'SECRET'},_operator:'SECRET'}),1);
 assert.equal(countUnrecognizedPlanFields(job.result),0);
 assert.equal(countUnrecognizedPlanFields({actions:{},start_date_default:{},assessments:[],monitoring_parameters:[]}),0);
});
/* Astra C28 F4 (staging 809b2b22): the task row prints severity, decision and
   blocking only for a safety decision (plan-review-tasks TaskHead); an
   editable_field task is its title alone, so the measure projects its title
   (and an invalidation notice) and nothing the row deliberately omits. */
const c28 = JSON.parse(fs.readFileSync(path.join(root, 'e2e/fixtures/job-records/c28/en-draft-incomplete-853398da.json')));
check('an editable_field task is measured by what its row prints: title only, never severity, blocking or decision',()=>{
 const task=c28.review.decision_queue[0];
 assert.equal(task.gate,'editable_field');
 for(const lang of ['en','ru','uz','uz-Cyrl']) {
  const rows=reviewQueuePresentation(c28.review,lang).rows;
  const titleOnly=new Map(rows.map(row=>[row.task.id,row.title]));
  const result=measureReviewCondition(c28.review,lang,titleOnly);
  assert.equal(result.checked,1,lang);assert.equal(result.lost.length,0,lang);
  const nothing=measureReviewCondition(c28.review,lang,new Map());
  assert.equal(nothing.lost.map(loss=>loss.path).join(','),'review.decision_queue.0.kind',lang);
 }
});
check('a safety decision still measures all five projections',()=>{
 const result=measureReviewCondition(job.review,'en',new Map(reviewQueuePresentation(job.review,'en').rows.map(row=>[row.task.id,row.title])));
 assert.equal(result.checked,5);assert.equal(result.lost.length,4);
});
finish();
