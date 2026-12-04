const assert=require('node:assert/strict');const {createLoader,i18nOverride,dictionaries,runner}=require('./support/tsx-harness.cjs');const {check,finish}=runner('presentation refresh identity and policy hold');const state={lang:'en'};const loader=createLoader({'@/lib/i18n':i18nOverride(state)});const {readPresentationRefresh}=loader.load('src/components/uz/plan-presentation-refresh.tsx');const revision='a'.repeat(64);const row={operation_id:'op',job_id:'j',master_revision:revision,status:'queued',calls_recorded:0,max_calls:2,deadline_at:'2026-10-07T04:17:00Z',cost_usd:null,cost_is_partial:true};
check('accepts unknown pending cost without inventing zero',()=>assert.equal(readPresentationRefresh(row,'j',revision).cost_usd,null));
check('accepts a chunked refresh that spent its calls',()=>assert.ok(readPresentationRefresh({...row,status:'succeeded',calls_recorded:12,max_calls:12},'j',revision)));
for(const change of [{job_id:'other'},{master_revision:'b'.repeat(64)},{calls_recorded:13,max_calls:12},{max_calls:0},{cost_usd:-1},{deadline_at:'invalid'},{status:'approved'}])check('rejects invalid operation '+JSON.stringify(change),()=>assert.equal(readPresentationRefresh({...row,...change},'j',revision),null));
const fs=require('fs');const src=fs.readFileSync('src/components/uz/plan-generation-progress.tsx','utf8');check('configuration hold has a dedicated substate before transient service wait',()=>assert.ok(src.indexOf('kind: "configuration_hold"')<src.indexOf('kind: "waiting"')));
for(const lang of Object.keys(dictionaries))check(lang+' explicit policy and refresh copy',()=>{for(const key of ['prog.configurationPolicy.title','prog.configurationPolicy.body','planRefreshStart','planRefreshState_expired'])assert.ok(dictionaries[lang][key]);});const refreshSrc=fs.readFileSync('src/components/uz/plan-presentation-refresh.tsx','utf8');
check('the rewrite panel and the switch notice need a refresh that stopped NORMALIZATION_UNVERIFIED, and replace the Generate link only then',()=>{
 assert.match(refreshSrc,/const unverified = operation\?\.status === 'failed' && operation\.error_code === 'PRESENTATION_REFRESH_NORMALIZATION_UNVERIFIED'/);
 assert.match(refreshSrc,/const rewriting = unverified && !canAttest/);
 assert.match(refreshSrc,/const switching = unverified && !canAttest && !rewriting/);
 assert.match(refreshSrc,/stopped && !canAttest && !readyView && !rewriting && !switching/);
});
check('the switch notice is disabled like its neighbours and the language is validated; the panel is rendered by the page outside the status row',()=>{
 const ws=fs.readFileSync('src/components/uz/plan-workspace.tsx','utf8');
 assert.match(ws,/const editLanguageCode = normalizePlanLanguage\(editLanguage\)/);
 assert.match(ws,/disabled: presentationSwitchDisabled \|\| busy/);
 assert.match(refreshSrc,/<Button disabled=\{otherLanguage\.disabled\}/);
 assert.ok(!/<PlanUnconfirmedSentences/.test(refreshSrc),'the refresh row never renders the panel');
 assert.match(ws,/<\/div>\s*\) : documentLanguage \? \([\s\S]*?\) : null\}\s*\{\/\*[^]*?\*\/\}\s*\{presentation && rewriteSentences && rewritePanel \? <PlanUnconfirmedSentences/);
});
check('the workspace edits only in the language the sentences were saved in, and the not-ready screen gets no edit',()=>{
 const ws=fs.readFileSync('src/components/uz/plan-workspace.tsx','utf8');
 assert.match(ws,/presentation\.editable && presentation\.displayed_language === editLanguage/);
 assert.match(ws,/otherLanguage=\{otherLanguageEdit\}/);
 assert.ok(!/staleView=\{notReady\.viewState === 'STALE'\} rewrite=/.test(ws));
});
finish();
