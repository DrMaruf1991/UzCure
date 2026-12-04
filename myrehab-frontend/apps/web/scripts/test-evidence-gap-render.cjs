const assert=require('node:assert/strict');
const React=require('react');
const {renderToStaticMarkup}=require('react-dom/server');
const {createLoader,runner}=require('./support/tsx-harness.cjs');
const {PlanEvidenceGaps,evidenceGapRows}=createLoader().load('src/components/uz/plan-evidence-gaps.tsx');
const {check,finish}=runner('evidence gap rendering');
check('no gaps does not invent any',()=>assert.equal(renderToStaticMarkup(React.createElement(PlanEvidenceGaps,{result:{},review:null,lang:'en'})),''));
check('malformed gap never invents finding identity',()=>assert.deepEqual(JSON.parse(JSON.stringify(evidenceGapRows({evidence_gaps:[null,{}, {gap_id:'g',affected_items:[3,'item']}]}))),[{gap_id:'g',domain:'',source:'',reason:'',affected_items:['item'],finding_id:null}]));
for(const lang of ['en','ru','uz','uz_cyrl'])check(lang+' preserves pending/recorded decision without changing readiness',()=>{
const result={evidence_gaps:[{gap_id:'g',finding_id:'f',affected_items:['synthetic item']}],findings:[{finding_id:'f',detail:'synthetic detail',detail_language:'en'}]};
const props={result,lang,review:null};
assert.ok(renderToStaticMarkup(React.createElement(PlanEvidenceGaps,props)).includes('data-gap-decided="false"'));
props.review={decision_queue:[{finding_ids:['f'],current_decision:{dispositions:{f:'acknowledged'}}}]};
assert.ok(renderToStaticMarkup(React.createElement(PlanEvidenceGaps,props)).includes('data-gap-decided="true"'));
});
finish();
