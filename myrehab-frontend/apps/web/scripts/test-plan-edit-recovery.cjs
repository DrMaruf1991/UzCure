/* Read-only fixtures for persisted clinical drafts and confirmation identity. */
const assert = require('node:assert/strict');
const React = require('react');
const { renderToStaticMarkup } = require('react-dom/server');
const { createLoader, i18nOverride, runner } = require('./support/tsx-harness.cjs');
const { check, finish } = runner('plan editor recovery');
let stored;
const language = {lang:'en'};
const sessionStorage = { getItem: () => stored, setItem() {}, removeItem() {} };
const loader = createLoader({ '@/lib/i18n': i18nOverride(language), '@/components/uz/session': { useOptionalSession: () => ({ userId: 1, clinicSlug: 'test' }) } }, { sessionStorage, window: { location: { pathname: '/dashboard/composer', search: '?job_id=job-1' } } });
const { useSectionEditor } = loader.load('src/components/uz/plan-section-editor.tsx');
const { ConfirmDialog } = loader.load('src/components/uz/confirm-dialog.tsx');
const current = [{ medication: 'CURRENT MEDICINE', dose: 'CURRENT DOSE' }];
function Probe() {
 const editor = useSectionEditor({id:'meds', sectionName:'Medicines', items:current, revision:2, fields:[{key:'medication',label:'Medicine',kind:'text'},{key:'dose',label:'Dose',kind:'text'}], blank:()=>({}), itemName:x=>x.medication, renderItem:x=>React.createElement('span',null,x.medication),canEdit:true,busy:false,save:async()=>{throw Error('No request allowed')},emptyText:'None'});
 return React.createElement('div',null,editor.body);
}
check('an older revision cannot overwrite the current row; its unsent text remains recoverable', () => {
 stored=JSON.stringify({index:0,revision:1,sourceItems:JSON.stringify([{medication:'OLD MEDICINE',dose:'OLD DOSE'}]),values:{medication:'UNSENT MEDICINE',dose:'UNSENT DOSE'}});
 const html=renderToStaticMarkup(React.createElement(Probe));
 assert.match(html,/CURRENT MEDICINE/);
 assert.match(html,/UNSENT MEDICINE/);
 assert.match(html,/data-draft-stale/);
 assert.doesNotMatch(html,/<button[^>]*type="submit"[^>]*>/);
});
check('matching revision still cannot rebind a positional draft to a changed source row', () => {
 stored=JSON.stringify({index:0,revision:2,sourceItems:JSON.stringify([{medication:'OTHER MEDICINE',dose:'OTHER DOSE'}]),values:{medication:'UNSENT',dose:'UNSENT'}});
 assert.match(renderToStaticMarkup(React.createElement(Probe)),/data-draft-stale/);
});
check('matching revision and source restore the editable draft', () => {
 stored=JSON.stringify({index:0,revision:2,sourceItems:JSON.stringify(current),values:{medication:'UNSENT MEDICINE',dose:'UNSENT DOSE'}});
 const html=renderToStaticMarkup(React.createElement(Probe));
 assert.match(html,/UNSENT MEDICINE/);
 assert.doesNotMatch(html,/data-draft-stale/);
 assert.match(html,/type="submit"/);
});
check('each confirmation owns distinct accessible title and description ids', () => {
 const html=renderToStaticMarkup(React.createElement(React.Fragment,null,...[1,2,3].map(i=>React.createElement(ConfirmDialog,{key:i,open:false,title:`Title ${i}`,body:`Body ${i}`,confirmLabel:'Confirm',onConfirm(){},onCancel(){}}))));
 const ids=[...html.matchAll(/\sid="([^"]+)"/g)].map(m=>m[1]);
 assert.equal(ids.length,new Set(ids).size);
});
const {PLAN_EDIT_RECOVERY_COPY}=loader.load('src/lib/plan-edit-recovery-copy.ts');
for(const lang of ['en','ru','uz','uz-Cyrl']) check(`${lang}: stale draft recovery is worded in the interface language`,()=>{
 language.lang=lang;
 stored=JSON.stringify({index:0,revision:1,sourceItems:'[]',values:{medication:'UNSENT',dose:'UNSENT'}});
 const html=renderToStaticMarkup(React.createElement(Probe));
 assert.ok(html.includes(PLAN_EDIT_RECOVERY_COPY[lang].stale));
 assert.deepEqual(Object.keys(PLAN_EDIT_RECOVERY_COPY[lang]),Object.keys(PLAN_EDIT_RECOVERY_COPY.en));
 if(lang!=='en') for(const key of Object.keys(PLAN_EDIT_RECOVERY_COPY.en)) assert.notEqual(PLAN_EDIT_RECOVERY_COPY[lang][key],PLAN_EDIT_RECOVERY_COPY.en[key]);
});
finish();
