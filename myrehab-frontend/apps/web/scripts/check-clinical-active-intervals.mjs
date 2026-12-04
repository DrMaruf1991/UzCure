import assert from 'node:assert/strict';
import { clinicalPhaseTimings, readClinicalStages } from '../src/components/uz/clinical-progress-stages.ts';
const span=(start,end,state='done')=>({started_at:`2026-09-24T07:${start}Z`,completed_at:end?`2026-09-24T07:${end}Z`:null,state});
const row=(id,intervals,state='done')=>({id,state,started_at:intervals[0]?.started_at??null,completed_at:intervals.at(-1)?.completed_at??null,timing_complete:true,active_intervals:intervals});
const rows=[row('verify_complete_artifact',[span('04:00','06:00'),span('46:00','47:00')]),row('repair_rejected_artifact_paths',[span('05:00','05:30'),span('46:00','46:20')]),row('recheck_repaired_artifact_paths',[span('46:20','47:00')]),row('bind_demonstrations',[span('47:00','47:01')],'failed'),row('prepare_review',[],'pending')];
const verify=(input=rows,running=false)=>clinicalPhaseTimings(readClinicalStages(input),null,running).find(x=>x.phase==='verifying');
assert.equal(verify().seconds,181); // exclude40min idle; nested repairs count once
assert.equal(verify().state,'failed');
const incomplete=structuredClone(rows);incomplete[0].timing_complete=false;assert.equal(verify(incomplete).seconds,null);
const missing=structuredClone(rows);delete missing[1].active_intervals;assert.equal(verify(missing).seconds,null);
const active=structuredClone(rows);active[0].active_intervals[1]=span('46:00',null,'active');active[0].state='active';active[0].completed_at=null;active[3]=row('bind_demonstrations',[],'pending');
assert.equal(verify(active,true).seconds,120);assert.equal(verify(active,true).runningSince,'2026-09-24T07:46:00.000Z');
assert.equal(verify(active,false).seconds,null);
const malformed=structuredClone(active);delete malformed[0].active_intervals[1].completed_at;assert.equal(verify(malformed,true).seconds,null);
const backwards=structuredClone(rows);backwards[0].active_intervals[0]=span('06:00','04:00');assert.equal(verify(backwards).seconds,null);
console.log('9 durable active-interval retry and overlap assertions passed');
